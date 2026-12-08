import os

import pytest

from issue2pr.sandbox import CommandNotAllowed, LocalRunner, check_allowed, truncate
from issue2pr.tools import ToolError, Workspace


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("def f():\n    return 1\n\ndef g():\n    return 1\n")
    (tmp_path / "README.md").write_text("hello\n")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "junk.js").write_text("x")
    return Workspace(tmp_path, LocalRunner())


def test_list_files_skips_ignored_dirs(ws):
    out = ws.list_files()
    assert "pkg/mod.py" in out and "README.md" in out
    assert "node_modules" not in out
    assert ws.list_files("*.py") == "pkg/mod.py"


@pytest.mark.parametrize("bad", ["../etc/passwd", "/etc/passwd", "pkg/../../x", ".git/config"])
def test_paths_cannot_escape_repo(ws, bad):
    with pytest.raises(ToolError):
        ws.read_file(bad)


def test_dot_prefixed_paths_are_kept(ws):
    ws.write_file(".github/workflows/ci.yml", "on: push\n")
    assert (ws.root / ".github" / "workflows" / "ci.yml").exists()
    assert ws.read_file("./.github/workflows/ci.yml").endswith("on: push")


def test_read_file_numbers_lines_and_ranges(ws):
    out = ws.read_file("pkg/mod.py", start_line=4, end_line=5)
    assert "4 | def g():" in out and "def f" not in out


def test_edit_requires_unique_match(ws):
    with pytest.raises(ToolError, match="appears 2 times"):
        ws.edit_file("pkg/mod.py", "return 1", "return 2")
    with pytest.raises(ToolError, match="not found"):
        ws.edit_file("pkg/mod.py", "nope", "x")
    ws.edit_file("pkg/mod.py", "def g():\n    return 1", "def g():\n    return 2")
    assert "return 2" in (ws.root / "pkg/mod.py").read_text()
    assert ws.changed_files == {"pkg/mod.py"}


def test_search_code(ws):
    assert "pkg/mod.py:1: def f():" in ws.search_code(r"def f")
    with pytest.raises(ToolError):
        ws.search_code("(")


def test_unknown_tool_and_bad_args(ws):
    with pytest.raises(ToolError):
        ws.call("rm_rf", {})
    with pytest.raises(ToolError, match="bad arguments"):
        ws.call("read_file", {"filename": "x"})


@pytest.mark.parametrize("cmd", ["rm -rf /", "curl http://x", "pytest | tee x", "python a.py > out",
                                 "git push origin main", "git reset --hard", "pip install evil", "ls && rm x"])
def test_allowlist_blocks_dangerous_commands(cmd):
    with pytest.raises(CommandNotAllowed):
        check_allowed(cmd, LocalRunner().allowed)


def test_allowed_commands_run(ws):
    res = LocalRunner().run("python -c 'print(6*7)'", ws.root)
    assert res.ok and res.stdout.strip() == "42"


def test_blocked_command_returns_error_not_exception(ws):
    res = LocalRunner().run("rm -rf pkg", ws.root)
    assert res.returncode == 126 and "blocked" in res.stderr
    assert (ws.root / "pkg").exists()


def test_secrets_are_not_passed_to_repo_code(ws, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    res = LocalRunner().run("python -c 'import os; print(os.environ.get(\"ANTHROPIC_API_KEY\"))'", ws.root)
    assert res.stdout.strip() == "None"
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-secret"


def test_timeout(ws):
    res = LocalRunner().run("python -c 'import time; time.sleep(5)'", ws.root, timeout=1)
    assert res.timed_out and not res.ok


def test_truncate_keeps_head_and_tail():
    s = "a" * 100 + "b" * 100
    out = truncate(s, 50)
    assert out.startswith("a" * 25) and out.endswith("b" * 25) and "truncated" in out

"""End-to-end agent tests with a scripted (fake) LLM - no network, deterministic."""
import shutil
from pathlib import Path

import pytest

from issue2pr.agent import AgentConfig, CodingAgent, Issue
from issue2pr.bench import DEFAULT_TASKS_DIR, grade, load_tasks, prepare, run_task, summarize
from issue2pr.gitops import ensure_repo, slug
from issue2pr.llm import ScriptedLLM, text_reply, tool_use
from issue2pr.sandbox import LocalRunner
from issue2pr.tools import Workspace

TEST_CMD = "pytest -q -p no:cacheprovider"
SLUG_TASK = DEFAULT_TASKS_DIR / "001-slugify-digits"


@pytest.fixture
def slug_repo(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(SLUG_TASK / "repo", root)
    ensure_repo(root)
    return root


def fixing_script(review_json: str | None = '{"verdict": "approve", "comments": "LGTM"}'):
    steps = [
        tool_use("search_code", {"pattern": "def slugify"}, id="t1", text="Let me find slugify."),
        tool_use("read_file", {"path": "textkit/slug.py"}, id="t2"),
        tool_use("edit_file", {"path": "textkit/slug.py", "old_str": '[^a-z]+', "new_str": '[^a-z0-9]+'}, id="t3"),
        tool_use("write_file", {"path": "tests/test_regression_digits.py", "content":
                 "from textkit.slug import slugify\n\ndef test_digits():\n"
                 "    assert slugify('Top 10 Tips') == 'top-10-tips'\n"}, id="t4"),
        tool_use("run_command", {"command": TEST_CMD}, id="t5"),
        tool_use("finish", {"title": "Keep digits in slugify", "summary": "## Root cause\nregex dropped digits"}, id="t6"),
    ]
    if review_json is not None:
        steps.append(text_reply(review_json))
    return steps


def make_agent(root, script, **cfg):
    ws = Workspace(root, LocalRunner(), test_command=TEST_CMD)
    return CodingAgent(ScriptedLLM(script), ws, AgentConfig(**cfg), log=lambda _m: None)


def test_agent_resolves_issue_and_hidden_tests_pass(slug_repo):
    agent = make_agent(slug_repo, fixing_script())
    result = agent.solve(Issue("slugify drops digits", "keep numbers"))
    assert result.status == "resolved"
    assert result.tests_passed
    assert result.title == "Keep digits in slugify"
    assert result.changed_files == ["tests/test_regression_digits.py", "textkit/slug.py"]
    assert "[^a-z0-9]+" in result.diff and "test_regression_digits.py" in result.diff
    assert result.review == {"verdict": "approve", "comments": "LGTM"}
    assert result.usage.calls == 7
    # the hidden tests confirm the issue is really fixed
    task = load_tasks(DEFAULT_TASKS_DIR, ["001-slugify-digits"])[0]
    ok, _ = grade(task, slug_repo, LocalRunner())
    assert ok


def test_tool_errors_are_reported_back_to_model(slug_repo):
    script = [tool_use("read_file", {"path": "../../etc/passwd"}, id="bad")] + fixing_script()
    llm = ScriptedLLM(script)
    agent = CodingAgent(llm, Workspace(slug_repo, LocalRunner(), test_command=TEST_CMD), log=lambda _m: None)
    result = agent.solve(Issue("t", "b"))
    assert result.status == "resolved"
    first_result = llm.calls[1]["messages"][-1]["content"][0]
    assert first_result["is_error"] and "outside the repository" in first_result["content"]


def test_finish_is_rejected_while_tests_fail(slug_repo):
    script = [
        tool_use("edit_file", {"path": "textkit/slug.py", "old_str": "return text.strip(sep)",
                               "new_str": "return text.strip(sep) + 'BROKEN'"}, id="e1"),
        tool_use("finish", {"title": "x", "summary": "y"}, id="f1"),
        # model sees failing tests, repairs, and fixes properly
        tool_use("edit_file", {"path": "textkit/slug.py", "old_str": "return text.strip(sep) + 'BROKEN'",
                               "new_str": "return text.strip(sep)"}, id="e2"),
        *fixing_script()[2:],
    ]
    llm = ScriptedLLM(script)
    agent = CodingAgent(llm, Workspace(slug_repo, LocalRunner(), test_command=TEST_CMD), log=lambda _m: None)
    result = agent.solve(Issue("t", "b"))
    assert result.status == "resolved"
    bounce = llm.calls[2]["messages"][-1]["content"][0]
    assert bounce["is_error"] and "test suite fails" in bounce["content"]


def test_gives_up_after_repeated_failing_finishes(slug_repo):
    script = [tool_use("edit_file", {"path": "textkit/slug.py", "old_str": "return text.strip(sep)",
                                     "new_str": "return 'BROKEN'"}, id="e1")]
    script += [tool_use("finish", {"title": "x", "summary": "y"}, id=f"f{i}") for i in range(3)]
    result = make_agent(slug_repo, script).solve(Issue("t", "b"))
    assert result.status == "tests_failing" and not result.tests_passed


def test_finish_without_changes_is_rejected(slug_repo):
    script = [tool_use("finish", {"title": "x", "summary": "y"}, id=f"f{i}") for i in range(3)]
    result = make_agent(slug_repo, script).solve(Issue("t", "b"))
    assert result.status == "no_changes"


def test_self_review_can_request_changes(slug_repo):
    script = fixing_script(review_json='{"verdict": "request_changes", "comments": "add a docstring note"}')
    script += [
        tool_use("edit_file", {"path": "textkit/slug.py", "old_str": '"""Turn arbitrary text into a URL-friendly slug."""',
                               "new_str": '"""Turn arbitrary text into a URL-friendly slug (keeps digits)."""'}, id="d1"),
        tool_use("finish", {"title": "Keep digits in slugify", "summary": "done"}, id="f2"),
    ]
    result = make_agent(slug_repo, script).solve(Issue("t", "b"))
    assert result.status == "resolved"
    assert "keeps digits" in (slug_repo / "textkit/slug.py").read_text()


def test_step_limit(slug_repo):
    script = [tool_use("list_files", {}, id=f"l{i}") for i in range(3)]
    result = make_agent(slug_repo, script, max_steps=3).solve(Issue("t", "b"))
    assert result.status == "step_limit" and result.steps == 3


def test_model_that_stops_calling_tools_gives_up(slug_repo):
    script = [text_reply("I think it's fine.") for _ in range(3)]
    assert make_agent(slug_repo, script).solve(Issue("t", "b")).status == "gave_up"


def test_bench_run_task_with_scripted_llm():
    task = load_tasks(DEFAULT_TASKS_DIR, ["001-slugify-digits"])[0]
    run = run_task(task, 1, LocalRunner(), lambda: ScriptedLLM(fixing_script()), AgentConfig(), quiet=True)
    assert run.resolved and run.agent_status == "resolved"
    md = summarize([run], "scripted")
    assert "Resolved: 1/1 (100%)" in md


def test_unfixed_repo_fails_grading(tmp_path):
    task = load_tasks(DEFAULT_TASKS_DIR, ["001-slugify-digits"])[0]
    root = prepare(task, tmp_path)
    ok, out = grade(task, root, LocalRunner())
    assert not ok and "top-10-python-tips" in out


def test_slug():
    assert slug("Fix: CSV parser breaks on \"quoted\" commas!!") == "fix-csv-parser-breaks-on-quoted-commas"

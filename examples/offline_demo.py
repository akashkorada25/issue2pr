"""Watch the full agent loop run with no API key, using a scripted LLM.

    python examples/offline_demo.py

The scripted model fixes benchmark task 001 (slugify drops digits) exactly the
way a real model would: search -> read -> edit -> add regression test -> run
tests -> finish -> self-review. The hidden tests then grade the result.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from issue2pr.agent import AgentConfig  # noqa: E402
from issue2pr.bench import DEFAULT_TASKS_DIR, load_tasks, run_task  # noqa: E402
from issue2pr.llm import ScriptedLLM, text_reply, tool_use  # noqa: E402
from issue2pr.sandbox import LocalRunner  # noqa: E402

TEST_CMD = "pytest -q -p no:cacheprovider"
script = [
    tool_use("search_code", {"pattern": "def slugify"}, id="t1", text="Searching for slugify."),
    tool_use("read_file", {"path": "textkit/slug.py"}, id="t2", text="Reading the implementation."),
    tool_use("run_command", {"command": "python -c \"from textkit.slug import slugify; print(slugify('Top 10 Tips'))\""},
             id="t3", text="Reproducing the bug."),
    tool_use("edit_file", {"path": "textkit/slug.py", "old_str": "[^a-z]+", "new_str": "[^a-z0-9]+"}, id="t4",
             text="The character class excludes digits; widen it."),
    tool_use("write_file", {"path": "tests/test_regression_digits.py",
                            "content": "from textkit.slug import slugify\n\n\ndef test_digits():\n"
                                       "    assert slugify('Top 10 Tips') == 'top-10-tips'\n"}, id="t5",
             text="Adding a regression test."),
    tool_use("run_command", {"command": TEST_CMD}, id="t6", text="Running the suite."),
    tool_use("finish", {"title": "Keep digits in slugify()",
                        "summary": "## Root cause\nThe regex `[^a-z]+` treated digits as separators.\n\n"
                                   "## Fix\nUse `[^a-z0-9]+`.\n\n## Testing\nAdded a regression test; suite passes."},
             id="t7"),
    text_reply('{"verdict": "approve", "comments": "Minimal root-cause fix with a regression test."}'),
]

task = load_tasks(DEFAULT_TASKS_DIR, ["001-slugify-digits"])[0]
run = run_task(task, 1, LocalRunner(), lambda: ScriptedLLM(script), AgentConfig())
print("\nResolved (hidden tests pass):", run.resolved)
print("\nDiff produced by the agent:\n")
print(run.diff)

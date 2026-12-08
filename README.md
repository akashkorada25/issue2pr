# issue2pr

An autonomous coding agent that reads a GitHub issue, explores the codebase, writes a fix **and a regression test**, iterates until the test suite passes, reviews its own diff, and opens a draft pull request.

It ships with a **SWE-bench-style evaluation harness**: each benchmark task has hidden tests the agent never sees, so the score measures whether the issue was really fixed, not whether the agent edited the visible tests.

```
$ issue2pr solve akashkorada25/demo-repo 12
Issue #12: slugify() removes numbers from titles
baseline tests: pass
[1] search_code {"pattern": "def slugify"}
[2] read_file {"path": "textkit/slug.py"}
[3] run_command {"command": "python -c \"from textkit.slug import slugify; ...\""}
[4] edit_file {"path": "textkit/slug.py", ...}
[5] write_file {"path": "tests/test_regression_digits.py", ...}
[6] run_command {"command": "pytest -q"}
finish requested -> tests pass
self-review: approve
PR opened: https://github.com/akashkorada25/demo-repo/pull/13
```

## Architecture

```mermaid
flowchart LR
    GH[(GitHub issue)] -->|gh CLI| F[Fetch issue + clone repo]
    F --> B[Baseline test run]
    B --> L{{Agent loop<br/>Claude + tool use}}
    L -->|list / read / search| WS[Workspace<br/>path-sandboxed]
    L -->|edit / write| WS
    L -->|run_command| SB[Sandbox runner<br/>allow-list · timeout<br/>Docker: no network]
    SB --> L
    L -->|finish| T{Full test suite passes?}
    T -- no --> L
    T -- yes --> R[Self-review<br/>separate reviewer prompt]
    R -- request changes --> L
    R -- approve --> PR[Branch · commit · push<br/>draft PR via gh]
```

| Module | Responsibility |
|---|---|
| `issue2pr/agent.py` | The loop: tool dispatch, test gate on `finish`, self-review, step/attempt budgets, token accounting |
| `issue2pr/tools.py` | Tools the model can call (`list_files`, `read_file`, `search_code`, `edit_file`, `write_file`, `run_command`, `finish`) and their JSON schemas |
| `issue2pr/sandbox.py` | `LocalRunner` (allow-list, timeouts, secrets scrubbed from env) and `DockerRunner` (`--network none`, CPU/memory/pid limits, read-only root) |
| `issue2pr/llm.py` | Small Messages API client with retry/backoff, plus `ScriptedLLM` for deterministic tests |
| `issue2pr/gitops.py` | Injection-safe git / `gh` wrappers: fetch issue, clone, branch, commit, push, open PR |
| `issue2pr/bench.py` | Benchmark runner, task validator, grading with hidden tests, markdown + JSONL reports |

## Design decisions

- **Tool use instead of "write the whole file" JSON.** The model edits with exact-match `edit_file` (the snippet must be unique), so a big file can't be silently truncated or rewritten. Bad tool input comes back to the model as an `is_error` result so it can correct itself.
- **Tests gate the PR.** Calling `finish` re-runs the full suite. If it fails, the output goes back to the model and it keeps working, up to 3 attempts. A `finish` with no file changes is rejected.
- **Self-review with a separate prompt.** A reviewer prompt sees only the issue and the diff, and returns `approve` or `request_changes` with comments. The agent gets one round to address them.
- **Least privilege.** Paths can't escape the repo or touch `.git`. Commands are allow-listed, with no pipes, redirects or chaining. git is read-only for the model (`push` and `reset` are blocked), and pushing happens only in `gitops.py` after the gates pass. API keys and tokens are removed from the environment the repo's code runs in. PRs open as **drafts** by default.
- **Everything is logged.** Each run saves `result.json` (status, steps, tokens, review), the full `transcript.json` and `diff.patch` under `runs/`.

## Quick start

```bash
git clone https://github.com/akashkorada25/issue2pr && cd issue2pr
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
export ANTHROPIC_API_KEY=...          # model defaults to claude-sonnet-5-5; override with --model
gh auth login                         # only needed for `solve`

# 1. Try it without an API key: scripted model, real tools, real tests
python examples/offline_demo.py

# 2. Fix a GitHub issue and print the diff (no push)
issue2pr solve OWNER/REPO 12 --dry-run

# 3. Fix it and open a draft PR
issue2pr solve OWNER/REPO 12

# 4. Fix an issue in a local repo (works on a temp copy unless --in-place)
issue2pr local --repo ../my-project --issue-file issue.md
```

For repositories you don't trust, build the sandbox image and run every command in it:

```bash
docker build -t issue2pr-sandbox:latest docker/
issue2pr solve OWNER/REPO 12 --runner docker
```

## Benchmark

`bench/tasks/` has 8 tasks: 6 bugs and 2 feature requests, covering regexes, off-by-one errors, mutable defaults, LRU eviction order, RFC 4180 CSV quoting, statistics edge cases, exception design and parsing.

```
bench/tasks/004-lru-recency/
├── issue.md          # what the agent sees
├── repo/             # buggy project + visible tests
├── hidden_tests/     # copied in only at grading time
└── solution/         # reference fix (used to validate the task)
```

```bash
issue2pr bench --validate             # each task: visible tests pass, hidden tests fail before the fix and pass after it
issue2pr bench --oracle               # harness check with the reference fixes (8/8)
issue2pr bench                        # run the agent
issue2pr bench --repeats 3            # pass rate across 3 attempts per task
issue2pr bench --model <other-model>  # compare models on the same tasks
issue2pr bench --no-review            # ablation: does self-review help?
```

Each run writes `summary.md` (resolve rate, median steps, tokens, per-task and per-category tables), `runs.jsonl` (full per-attempt records including diffs) and `eval_records.jsonl` (flat `input / output / score / metadata` rows that load into an eval tool such as EvalForge).

### Results

Run on 2026-12-07, one attempt per task:

| Configuration | Resolved | Bugs | Features | Median LLM turns | Median tool calls | Total tokens (in / out) | Median time per task |
|---|---|---|---|---|---|---|---|
| `claude-sonnet-5-5`, self-review on | **8/8 (100%)** | 6/6 | 2/2 | 4 | 7 | 96,225 / 14,240 | 12.7 s |
| Reference solutions (`--oracle`) | 8/8 | 6/6 | 2/2 | n/a | n/a | n/a | n/a |

The whole 8-task run used about 110k tokens, roughly 14k per task. Every fix also passed the hidden tests the agent never saw.

## Tests

```bash
pytest -q     # 38 tests, fully offline: tools, sandbox, LLM client, agent loop, harness
```

The agent tests drive the real loop with a `ScriptedLLM`. They cover a successful fix graded by hidden tests, tool errors sent back to the model, `finish` bounced while tests fail, giving up after repeated failures, rejecting a finish with no changes, review-requested changes, step limits and a model that stops calling tools. CI runs the tests, the task validator and the oracle benchmark on Python 3.10 and 3.12.

## Roadmap

- [ ] Repeat runs (`--repeats 3`) and a `--no-review` ablation
- [ ] Add real-world tasks mined from closed issues and their PRs in small open-source Python repos
- [ ] Batch mode: label-triggered runs from a GitHub Action (`issue2pr` label → draft PR)
- [ ] Repo map (symbols and imports) in the first prompt to cut exploration steps
- [ ] Cost budget per run, prompt caching for the repeated system and tool blocks
- [ ] Support JS/TS repos (`npm test` in the sandbox image)

Inspired by the "Autonomous Coding Agent" project in [ai-weekend-builds](https://github.com/kju4q/ai-weekend-builds). This version rebuilds it around a tool-use loop, test gating, sandboxing and an evaluation harness.

## License

MIT

# gemini-subagent

English | [简体中文](README.zh-CN.md)

Use Gemini from the Antigravity CLI (`agy`) as a subagent inside Claude Code: tasks are dispatched asynchronously over MCP, hooks deliver finished results back to the session that started them, running tasks can be steered or interrupted, and a read-only code review tool is included.

Pure Python standard library, no third-party dependencies.

## How it works

```
Claude Code ──MCP──> server.py ──ACP (JSON-RPC)──> agy acp (long-lived child process)
Claude Code ──hook──> hook.py
```

## Requirements

- Windows, Python 3 (`python` on PATH)
- Antigravity CLI 1.5.28 or later, installed and signed in (`agy acp` is required; earlier versions resume previously interrupted sessions in the background when `agy acp` starts): `irm https://antigravity.google/cli/install.ps1 | iex`, then run `agy` once to sign in with a Google account
- Claude Code 2.1.212 or later

## Install

Clone anywhere; `<install-dir>` below stands for that path.

1. Register the MCP server (user scope):

```powershell
claude mcp add gemini-sub -s user -- python "<install-dir>\server.py"
```

2. Merge the hooks into `~/.claude/settings.json` (escape backslashes as `\\` in JSON). `UserPromptSubmit` / `PostToolUse` deliver the results of finished tasks; `Stop` reminds once when a task has not been waited for:

```json
{
  "hooks": {
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python \"<install-dir>\\hook.py\" UserPromptSubmit", "timeout": 10}]}],
    "PostToolUse":      [{"hooks": [{"type": "command", "command": "python \"<install-dir>\\hook.py\" PostToolUse", "timeout": 10}]}],
    "Stop":             [{"hooks": [{"type": "command", "command": "python \"<install-dir>\\hook.py\" Stop", "timeout": 10}]}]
  }
}
```

3. Optional: add `"mcp__gemini-sub"` to `permissions.allow`, otherwise every call asks for confirmation.

Restart your Claude Code session.

To try it without touching global config: `claude --plugin-dir "<install-dir>"`. Loaded this way the tools are named `mcp__plugin_gemini-sub_gemini-sub__gemini_*`.

## Tools

| Tool | Purpose |
|---|---|
| `gemini_spawn` | Dispatch a task and return an 8-character task id immediately. `wait_s` waits a while first, `session_id` continues an earlier task's session |
| `gemini_review` | Code review: `uncommitted` / `base_branch` / `commit` / `custom`. Reports defects only and does not modify files |
| `gemini_wait` | Wait for tasks to finish and return their results; a timeout or a cancelled wait does not stop the task |
| `gemini_status` | List tasks, or show progress and results for `ids` |
| `gemini_steer` | Send a follow-up instruction to a running task |
| `gemini_interrupt` | Interrupt a task, keeping its output and file changes so far |

- Models: `gemini-4-neon` (Gemini 4 Neon, default) and `gemini-4-carbon` (Gemini 4 Carbon, thinking level up to `high`). The thinking level defaults to `high`, and to `xhigh` for `gemini_review`. When the chosen model lacks the default level, its highest level is used; an explicitly requested level the model lacks is an error that lists the valid values.
- All tasks share one `agy acp` process that starts and exits with the Claude session, and run in parallel.
- Claude Code moves a `gemini_wait` call to the background after two minutes; Claude can end its turn, and the result wakes the session when the task finishes.

## Permissions

Gemini runs with the sandbox off and tool approvals granted automatically: it edits files and runs commands directly.

`gemini_review` is kept read-only by its prompt: approval requests from Gemini's edit tool are rejected automatically, and edits made through the edit tool are flagged in the result. Files changed through shell commands are not detected.

## Configuration

| Environment variable | Default |
|---|---|
| `GEMINI_SUB_BIN` | `agy`, located automatically |
| `GEMINI_SUB_MODEL` / `GEMINI_SUB_EFFORT` / `GEMINI_SUB_REVIEW_EFFORT` | `gemini-4-neon` / `high` / `xhigh` |
| `GEMINI_SUB_STATE_DIR` | `%LOCALAPPDATA%\gemini-sub` (logs and session state; server and hook must use the same value) |
| `GEMINI_SUB_APP_DATA_DIR` | `gemini-sub` (agy's data directory, relative to `~/.gemini`) |

## Data

- Task state: `%LOCALAPPDATA%\gemini-sub\session-<Claude process pid>.json`, deleted when the Claude session ends; the log is `server.log`.
- Gemini sessions: `~/.gemini/gemini-sub/`, a separate agy data directory that does not show up in `agy`'s own session list. Pass `session_id` to continue a session from another Claude session. This tool does not clean the directory up.

## Limitations

- There is no worktree parameter. When several tasks change the same repository in parallel, ask Gemini in the prompt to create its own worktree.
- agy loads the plugins and skills enabled in `~/.gemini/config`; the subagent's system prompt tells it not to hand the task to other agent systems.
- Relies on the behaviour of `agy acp`, which Antigravity CLI updates may change.

## Test

```powershell
python tests/test_hook.py
python tests/smoke.py
```

`test_hook.py` does not call agy. `smoke.py` calls agy for real, takes several minutes and uses quota; agy runs with `tests/.agy-smoke/` as its Gemini directory, writes the test sessions there, and does not load the plugins, skills or AGENTS.md from `~/.gemini`.

Uninstall: `claude mcp remove gemini-sub -s user`, then remove the three hooks from `~/.claude/settings.json`.

## License

[MIT](LICENSE)

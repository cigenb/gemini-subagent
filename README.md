# gemini-subagent

English | [简体中文](README.zh-CN.md)

Use Gemini from the Antigravity CLI (`agy`) as a subagent in Claude Code or Codex. Both clients can dispatch parallel tasks, request code reviews, steer running tasks and interrupt them.

Pure Python standard library, no third-party dependencies.

## How it works

```
Claude Code ──MCP──> server.py ──ACP (JSON-RPC)──> agy acp (long-lived child process)
Claude Code ──hook──> hook.py
Codex ──MCP──> server.py --client codex ──ACP──> agy acp
```

## Requirements

- Windows, Python 3 (`python` on PATH)
- Antigravity CLI 1.5.28 or later, installed and signed in (`agy acp` is required; earlier versions resume previously interrupted sessions in the background when `agy acp` starts): `irm https://antigravity.google/cli/install.ps1 | iex`, then run `agy` once to sign in with a Google account
- Claude Code 2.1.212 or later, or Codex with MCP support

## Install

Replace `<install-dir>` with the absolute path to the clone. You can configure either or both clients.

### Codex

Add this section to `~/.codex/config.toml` and start a new chat. Use the full path to `python.exe` if Codex cannot find Python on PATH.

```toml
[mcp_servers.gemini-sub]
command = "python"
args = ['<install-dir>\server.py', '--client', 'codex']
tool_timeout_sec = 180
```

Run `codex mcp get gemini-sub` to check the registration. The tool timeout leaves time for `agy` to start and open a session before waiting for a result.

### Claude Code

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
- Each MCP server starts its own `agy acp` process on the first task.
- Codex collects results explicitly. Call `gemini_wait` with the task ids until the tasks finish. Each wait, including `wait_s`, is capped at 60 seconds. Without ids, Codex waits for running tasks and returns uncollected results in the calling thread. No hook wakes an idle chat.
- Claude Code moves a `gemini_wait` call to the background after two minutes; Claude can end its turn, and the result wakes the session when the task finishes.

## Permissions

Gemini runs with the sandbox off and tool approvals granted automatically: it edits files and runs commands directly.

`gemini_review` is kept read-only by its prompt: approval requests from Gemini's edit tool are rejected automatically, and edits made through the edit tool are flagged in the result. Files changed through shell commands are not detected.

## Configuration

| Environment variable | Default |
|---|---|
| `GEMINI_SUB_BIN` | `agy`, located automatically |
| `GEMINI_SUB_MODEL` / `GEMINI_SUB_EFFORT` / `GEMINI_SUB_REVIEW_EFFORT` | `gemini-4-neon` / `high` / `xhigh` |
| `GEMINI_SUB_STATE_DIR` / `GEMINI_SUB_CODEX_STATE_DIR` | `%LOCALAPPDATA%\gemini-sub` for Claude Code, `%LOCALAPPDATA%\gemini-sub-codex` for Codex |
| `GEMINI_SUB_APP_DATA_DIR` / `GEMINI_SUB_CODEX_APP_DATA_DIR` | `gemini-sub` for Claude Code, `gemini-sub-codex` for Codex, relative to `~/.gemini` |

## Data

- Each client writes `server.log` in its state directory. Claude Code and its hooks must use the same directory for `session-<Claude pid>.json`. Codex keeps task results in memory for the lifetime of the MCP server.
- The two clients store Gemini sessions in separate agy data directories. These sessions stay off the interactive agy session list. The server does not delete saved sessions.
- Continue an open Gemini session in the original chat. To resume it from another chat in the same client, close the original MCP connection first, then pass `session_id` and the original `cwd`. Two processes writing the same session can overwrite its history, so the server keeps exclusive access even between tasks.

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

## Uninstall

- For Codex, run `codex mcp remove gemini-sub`.
- For Claude Code, run `claude mcp remove gemini-sub -s user` and remove the three hooks from `~/.claude/settings.json`.

## License

[MIT](LICENSE)

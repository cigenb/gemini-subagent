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

- Windows, Python 3.7 or later (`python` on PATH)
- Git on PATH for repository reviews and the smoke test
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

2. Merge the hooks into `~/.claude/settings.json` (escape backslashes as `\\` in JSON). All three events deliver pending results. When there are none, `Stop` reminds Claude once per running task unless it is detached or already has an active wait.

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
| `gemini_spawn` | Return an 8-character task id after dispatch. Use `wait_s` to wait for a result or `session_id` to continue an earlier session |
| `gemini_review` | Ask Gemini to report defects without editing files. [Read-only behavior is not enforced by a sandbox](#permissions) |
| `gemini_wait` | Wait for tasks to finish and return their results; a timeout or a cancelled wait does not stop the task |
| `gemini_status` | List tasks, or show progress and results for `ids` |
| `gemini_steer` | Send a follow-up instruction to a running task |
| `gemini_interrupt` | Interrupt a task, keeping its output and file changes so far |

Each MCP server starts its own `agy acp` process on first dispatch. Starting the process and opening the session take place before `wait_s` begins, even when `wait_s=0`.

### Review scope

| `scope` | `value` | What Gemini reviews |
|---|---|---|
| `uncommitted` (default) | Omit | Staged, unstaged and untracked files |
| `base_branch` | Required branch name | Changes from the merge base with that branch to HEAD |
| `commit` | Required commit id | The specified commit |
| `custom` | Required instructions | The files or questions in the instructions |

Only `custom` works outside a Git repository. Pass the absolute working directory as `cwd`.

### Models and thinking levels

Set `model` to `gemini-4-neon` (default) or `gemini-4-carbon` (up to `high`). Pass `effort` separately. It defaults to `high` for tasks and `xhigh` for reviews.
If a default or inherited level is unavailable, the server selects the highest supported level below it, if any. Carbon reviews therefore default to `high`. An unsupported explicit level returns an error with the available choices.

### Waiting and results

- **Codex** — Call `gemini_wait` with the task ids until the tasks finish. Each wait, including `wait_s`, is capped at 60 seconds. Without ids, Codex waits for running tasks and returns uncollected results in the calling thread. No hook wakes an idle chat.
- **Claude Code** — In the main interactive session, Claude Code moves a pending `gemini_wait` to the background after about two minutes. Claude can end its turn and the result wakes the session. Subagent calls and `claude -p` with default settings wait in the foreground.
- **Long results** — By default, completed task details show the last 6,000 characters and the first 20 changed files. Use `gemini_status(ids=["<task-id>"], full=true)` to retrieve the full output and file list. Omitting `ids` only lists tasks.

## Permissions

Tasks dispatched with `gemini_spawn` run without a sandbox. The server approves tool requests automatically, so Gemini can edit files and run commands directly.

The `gemini_review` prompt instructs Gemini to leave files unchanged. The server rejects edit approval requests and flags completed edits reported with file paths. Some edits need no approval. Shell commands can still write files, and the server cannot detect those changes.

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

Run from the repository root. The offline hook test writes acknowledgments in a temporary directory and cleans it up on exit. It does not call agy.

```powershell
python tests/test_hook.py
```

The smoke test calls agy, takes several minutes and uses quota. It initializes a Git repository and creates commits in a temporary workspace alongside the server state. After a successful run, the test performs a best-effort cleanup of the workspace. On Windows, read-only Git objects may remain.

```powershell
python tests/smoke.py
```

The smoke test keeps agy data, including test sessions, in `tests/.agy-smoke/`. It does not load plugins, skills or `AGENTS.md` from `~/.gemini`. If `TMPDIR` points inside this repository, set `GIT_CEILING_DIRECTORIES` to the same absolute path so the non-repository test cannot discover the parent repository.

## Uninstall

- For Codex, run `codex mcp remove gemini-sub`.
- For Claude Code, run `claude mcp remove gemini-sub -s user` and remove the three hooks from `~/.claude/settings.json`.

## License

[MIT](LICENSE)

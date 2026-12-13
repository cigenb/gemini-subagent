# gemini-subagent

[English](README.md) | 简体中文

在 Claude Code 或 Codex 里把 Antigravity CLI（`agy`）的 Gemini 当子代理。两个客户端都能通过 MCP 并行派发任务、审查代码、追加指令或中断任务。

仅依赖 Python 标准库，没有第三方依赖。

## 原理

```
Claude Code ──MCP──> server.py ──ACP (JSON-RPC)──> agy acp（常驻子进程）
Claude Code ──hook──> hook.py
Codex ──MCP──> server.py --client codex ──ACP──> agy acp
```

## 前置条件

- Windows，Python 3（`python` 在 PATH 里）
- 已安装并登录的 Antigravity CLI 1.5.28 或更高（需要 `agy acp`；更早版本的 `agy acp` 启动时会在后台自动续跑以前中断的会话）：`irm https://antigravity.google/cli/install.ps1 | iex`，然后运行一次 `agy` 登录 Google 账号
- Claude Code 2.1.212 或更高版本，或支持 MCP 的 Codex

## 安装

把 `<安装目录>` 换成仓库的绝对路径。两个客户端可单独配置，也可以同时使用。

### Codex

在 `~/.codex/config.toml` 中加入以下配置，然后新建对话。如果 Codex 在 PATH 里找不到 Python，把 `command` 换成 `python.exe` 的完整路径。

```toml
[mcp_servers.gemini-sub]
command = "python"
args = ['<安装目录>\server.py', '--client', 'codex']
tool_timeout_sec = 180
```

运行 `codex mcp get gemini-sub` 检查注册信息。工具超时需要给等待前的 `agy` 冷启动和创建会话留出时间。

### Claude Code

1. 注册 MCP 服务（用户级）：

```powershell
claude mcp add gemini-sub -s user -- python "<安装目录>\server.py"
```

2. 把 hook 合并进 `~/.claude/settings.json`（JSON 里反斜杠写成 `\\`）。`UserPromptSubmit` / `PostToolUse` 送回已结束任务的结果，`Stop` 在有任务未被等待时提醒一次：

```json
{
  "hooks": {
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python \"<安装目录>\\hook.py\" UserPromptSubmit", "timeout": 10}]}],
    "PostToolUse":      [{"hooks": [{"type": "command", "command": "python \"<安装目录>\\hook.py\" PostToolUse", "timeout": 10}]}],
    "Stop":             [{"hooks": [{"type": "command", "command": "python \"<安装目录>\\hook.py\" Stop", "timeout": 10}]}]
  }
}
```

3. 可选：在 `permissions.allow` 里加入 `"mcp__gemini-sub"`，否则每次调用都会询问。

重启 Claude Code 会话后生效。

不改全局配置先试用：`claude --plugin-dir "<安装目录>"`。这样加载时工具名是 `mcp__plugin_gemini-sub_gemini-sub__gemini_*`。

## 工具

| 工具 | 用途 |
|---|---|
| `gemini_spawn` | 派任务，立即返回 8 位任务 id；`wait_s` 先等待；`session_id` 在旧任务的会话上续问 |
| `gemini_review` | 代码审查：`uncommitted` / `base_branch` / `commit` / `custom`，只报缺陷、不改文件 |
| `gemini_wait` | 等任务结束并返回结果；超时或取消等待不会停止任务 |
| `gemini_status` | 列出任务，或用 `ids` 看进度和结果 |
| `gemini_steer` | 给运行中的任务追加指令 |
| `gemini_interrupt` | 中断任务，保留已有输出和文件改动 |

- 模型可选 `gemini-4-neon`（Gemini 4 Neon，默认）和 `gemini-4-carbon`（Gemini 4 Carbon，思考强度最高 `high`）。思考强度默认 `high`，`gemini_review` 默认 `xhigh`；默认强度在所选模型上没有时用它的最高一档，显式指定了模型没有的强度则报错并列出可选值。
- 每个 MCP 服务进程在首次派发任务时启动自己的 `agy acp` 进程。
- Codex 用 `gemini_wait` 取回结果。单次等待（含 `wait_s`）上限 60 秒，任务仍在运行就用原任务 id 继续等。不传 id 时会等待本对话的运行中任务，并取回尚未领取的结果。没有 hook 自动唤醒已结束回合的对话。
- Claude Code 把运行满两分钟的 `gemini_wait` 调用转入后台，Claude 可以结束回合，任务结束时结果唤醒会话。

## 权限

Gemini 运行时关闭沙箱，工具审批自动批准：会直接修改文件、执行命令。

`gemini_review` 的只读由提示词约束：Gemini 用编辑工具改文件的审批请求会被自动拒绝，经编辑工具发生的改动会在结果里警告；通过 shell 命令改的文件检测不到。

## 配置

| 环境变量 | 默认值 |
|---|---|
| `GEMINI_SUB_BIN` | 自动查找 `agy` |
| `GEMINI_SUB_MODEL` / `GEMINI_SUB_EFFORT` / `GEMINI_SUB_REVIEW_EFFORT` | `gemini-4-neon` / `high` / `xhigh` |
| `GEMINI_SUB_STATE_DIR` / `GEMINI_SUB_CODEX_STATE_DIR` | Claude Code 用 `%LOCALAPPDATA%\gemini-sub`，Codex 用 `%LOCALAPPDATA%\gemini-sub-codex` |
| `GEMINI_SUB_APP_DATA_DIR` / `GEMINI_SUB_CODEX_APP_DATA_DIR` | Claude Code 用 `gemini-sub`，Codex 用 `gemini-sub-codex`，均相对 `~/.gemini` |

## 数据

- 两个客户端在各自的状态目录写入 `server.log`。Claude Code 的服务和 hook 需使用同一目录读写 `session-<Claude 进程 pid>.json`。Codex 的任务结果保存在内存中，随 MCP 服务进程退出而清除。
- 两个客户端分别保存 Gemini 会话，均不出现在交互式 agy 的会话列表里。本工具不清理已保存的会话。
- 已打开的 Gemini 会话可在原对话里直接续问。要在同一客户端的其他对话里续问，先关闭原 MCP 连接，再传入 `session_id` 和原来的 `cwd`。两个进程写同一会话会覆盖历史，因此任务结束后原进程仍独占该会话。

## 限制

- 不提供 worktree 参数；多个任务并行改同一仓库时，在 prompt 里让 Gemini 自己建 worktree。
- agy 会加载 `~/.gemini/config` 里启用的插件和技能；子代理的系统提示要求它不把任务转派给其他 agent 系统。
- 依赖 `agy acp` 的行为，Antigravity CLI 升级后可能变化。

## 测试

```powershell
python tests/test_hook.py
python tests/smoke.py
```

`test_hook.py` 不调用 agy。`smoke.py` 真实调用 agy，耗时数分钟并消耗额度；agy 以 `tests/.agy-smoke/` 为 Gemini 目录运行，测试会话写在那里，不加载 `~/.gemini` 的插件、技能和 AGENTS.md。

## 卸载

- Codex 运行 `codex mcp remove gemini-sub`。
- Claude Code 运行 `claude mcp remove gemini-sub -s user`，再从 `~/.claude/settings.json` 里删掉三条 hook。

## 许可

[MIT](LICENSE)

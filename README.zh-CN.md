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

- Windows，Python 3.7 或更高版本（`python` 在 PATH 里）
- 仓库审查和冒烟测试需要 PATH 中有 Git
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

2. 把 hook 合并进 `~/.claude/settings.json`（JSON 里反斜杠写成 `\\`）。三个事件都会送回待领取的结果。没有待领取结果时，`Stop` 对运行中且未设 `detach`、无人等待的任务各提醒一次。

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
| `gemini_spawn` | 派发后返回 8 位任务 id。用 `wait_s` 先等结果，用 `session_id` 在原会话续问 |
| `gemini_review` | 要求 Gemini 只报告缺陷、不主动改文件。[没有沙箱强制只读](#权限) |
| `gemini_wait` | 等任务结束并返回结果；超时或取消等待不会停止任务 |
| `gemini_status` | 列出任务，或用 `ids` 看进度和结果 |
| `gemini_steer` | 给运行中的任务追加指令 |
| `gemini_interrupt` | 中断任务，保留已有输出和文件改动 |

每个 MCP 服务在首次派发时启动自己的 `agy acp` 进程。启动进程和打开会话都在 `wait_s` 开始计时之前完成，即使 `wait_s=0` 也要等这两步。

### 审查范围

| `scope` | `value` | 审查内容 |
|---|---|---|
| `uncommitted`（默认） | 省略 | 已暂存、未暂存及未跟踪的文件 |
| `base_branch` | 必填，分支名 | 从当前分支与指定分支的共同祖先到 HEAD 的改动 |
| `commit` | 必填，提交 id | 指定提交的改动 |
| `custom` | 必填，审查指令 | 指令中指定的文件或问题 |

只有 `custom` 可以在 Git 仓库外使用。用 `cwd` 指定工作目录的绝对路径。

### 模型与思考强度

`model` 可选 `gemini-4-neon`（默认）或 `gemini-4-carbon`（最高 `high`）。用 `effort` 单独指定思考强度，普通任务默认 `high`，审查默认 `xhigh`。
默认或继承的档位不可用时，若有更低的可用档位，服务会从中选择最高一档。因此 Carbon 审查默认用 `high`。显式指定不支持的档位会报错并列出可选值。

### 等待与结果

- **Codex** 用 `gemini_wait` 取回结果。单次等待（含 `wait_s`）上限 60 秒，任务仍在运行就用原任务 id 继续等。不传 ids 时会等待本对话的运行中任务，并取回尚未领取的结果。没有 hook 自动唤醒已结束回合的对话。
- **Claude Code** 在交互式主会话中，等待约两分钟的 `gemini_wait` 会转入后台。Claude 可以结束回合，结果返回时会唤醒会话。子代理发起的调用和默认设置下的 `claude -p` 在前台等待。
- **长结果** 默认只显示已结束任务的最后 6000 字和前 20 个改动文件。用 `gemini_status(ids=["<任务id>"], full=true)` 获取完整输出和文件列表。省略 `ids` 只会列出任务。

## 权限

`gemini_spawn` 派发的任务在沙箱外运行。服务自动批准工具请求，Gemini 可以直接修改文件、执行命令。

`gemini_review` 的提示词要求 Gemini 保持文件不变。服务会拒绝编辑审批请求，并对已完成且上报文件路径的编辑发出警告。部分编辑无需审批，shell 命令仍能写文件，服务检测不到这类改动。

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

在仓库根目录运行。离线 hook 测试在临时目录写入送达记录，退出时清理该目录，不调用 agy。

```powershell
python tests/test_hook.py
```

冒烟测试真实调用 agy，耗时数分钟并消耗额度。测试在临时工作目录里保存服务状态、初始化 Git 仓库并创建提交。测试成功结束后会尽力清理该工作目录。Windows 下可能残留只读的 Git 对象。

```powershell
python tests/smoke.py
```

冒烟测试将 agy 数据和测试会话保留在 `tests/.agy-smoke/`，不加载 `~/.gemini` 下的插件、技能和 `AGENTS.md`。若 `TMPDIR` 指向仓库内部，请把 `GIT_CEILING_DIRECTORIES` 设为同一绝对路径，避免非仓库测试向上找到项目仓库。

## 卸载

- Codex 运行 `codex mcp remove gemini-sub`。
- Claude Code 运行 `claude mcp remove gemini-sub -s user`，再从 `~/.claude/settings.json` 里删掉三条 hook。

## 许可

[MIT](LICENSE)

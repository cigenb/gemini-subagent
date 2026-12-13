# gemini-subagent

[English](README.md) | 简体中文

在 Claude Code 里把 Antigravity CLI（`agy`）的 Gemini 当子代理：通过 MCP 异步派发任务，结果由 hook 自动送回派出它的会话，运行中可追加指令或中断，另带一个只读的代码审查工具。

仅依赖 Python 标准库，没有第三方依赖。

## 原理

```
Claude Code ──MCP──> server.py ──ACP (JSON-RPC)──> agy acp（常驻子进程）
Claude Code ──hook──> hook.py
```

## 前置条件

- Windows，Python 3（`python` 在 PATH 里）
- 已安装并登录的 Antigravity CLI 1.5.28 或更高（需要 `agy acp`；更早版本的 `agy acp` 启动时会在后台自动续跑以前中断的会话）：`irm https://antigravity.google/cli/install.ps1 | iex`，然后运行一次 `agy` 登录 Google 账号
- Claude Code 2.1.212 或更高

## 安装

克隆到任意目录，下面用 `<安装目录>` 代替。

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
- 所有任务共用一个随 Claude 会话启动、退出的 `agy acp` 进程，可并行执行。
- Claude Code 把运行满两分钟的 `gemini_wait` 调用转入后台，Claude 可以结束回合，任务结束时结果唤醒会话。

## 权限

Gemini 运行时关闭沙箱，工具审批自动批准：会直接修改文件、执行命令。

`gemini_review` 的只读由提示词约束：Gemini 用编辑工具改文件的审批请求会被自动拒绝，经编辑工具发生的改动会在结果里警告；通过 shell 命令改的文件检测不到。

## 配置

| 环境变量 | 默认值 |
|---|---|
| `GEMINI_SUB_BIN` | 自动查找 `agy` |
| `GEMINI_SUB_MODEL` / `GEMINI_SUB_EFFORT` / `GEMINI_SUB_REVIEW_EFFORT` | `gemini-4-neon` / `high` / `xhigh` |
| `GEMINI_SUB_STATE_DIR` | `%LOCALAPPDATA%\gemini-sub`（日志和会话状态；server 和 hook 要用同一个值） |
| `GEMINI_SUB_APP_DATA_DIR` | `gemini-sub`（agy 的数据目录，相对 `~/.gemini`） |

## 数据

- 任务状态：`%LOCALAPPDATA%\gemini-sub\session-<Claude 进程 pid>.json`，Claude 会话结束时删除；日志 `server.log`。
- Gemini 会话：`~/.gemini/gemini-sub/`（agy 的独立数据目录，不出现在 `agy` 自己的会话列表里），可用 `session_id` 跨 Claude 会话续问。本工具不清理这个目录。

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

卸载：`claude mcp remove gemini-sub -s user`，再从 `~/.claude/settings.json` 里删掉三条 hook。

## 许可

[MIT](LICENSE)

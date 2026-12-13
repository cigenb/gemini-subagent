#!/usr/bin/env python3
"""
协议层冒烟测试：直接用 stdio 和 server.py 对话，覆盖派发 / 续问 / 参数校验 / steer / 中断 / hook / review /
退出清理 / 跨进程续问 / Codex 对话隔离。

用法：python tests/smoke.py
需要本机已安装并登录 agy。状态目录用临时目录；agy 以 tests/.agy-smoke 为 Gemini 目录运行，会话写在那里，
不加载 ~/.gemini 的插件、技能和 AGENTS.md，也不影响正在运行的 Claude 会话。
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server.py")
HOOK = os.path.join(ROOT, "hook.py")
GEMINI_DIR = os.path.join(ROOT, "tests", ".agy-smoke")


class Client:
    def __init__(self, state_dir: str, extra_env=None, *, codex=False):
        env = dict(os.environ, GEMINI_SUB_STATE_DIR=state_dir, GEMINI_SUB_GEMINI_DIR=GEMINI_DIR,
                   **(extra_env or {}))
        cmd = [sys.executable, SERVER]
        if codex:
            env["GEMINI_SUB_CODEX_STATE_DIR"] = os.path.join(state_dir, "codex")
            cmd.extend(["--client", "codex"])
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        self.resp = {}
        self.n = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()
        self.init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "smoke", "version": "0"}})["result"]

    def _reader(self):
        for line in self.p.stdout:
            m = json.loads(line.decode("utf-8"))
            if "id" in m:
                self.resp[m["id"]] = m

    def send(self, method, params):
        with self.lock:
            self.n += 1
            i = self.n
            self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}, ensure_ascii=False) + "\n").encode())
            self.p.stdin.flush()
        return i

    def get(self, i, timeout=600):
        t = time.time()
        while i not in self.resp:
            if time.time() - t > timeout:
                raise TimeoutError(f"request {i}")
            time.sleep(0.05)
        return self.resp[i]

    @property
    def session_file(self):
        return f"session-{os.getpid()}.json"  # server 的父进程就是本测试进程

    def notify(self, method, params):
        with self.lock:
            self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n").encode())
            self.p.stdin.flush()

    def rpc(self, method, params):
        return self.get(self.send(method, params))

    def call_async(self, name, *, thread_id=None, **args):
        params = {"name": name, "arguments": args}
        if thread_id:
            params["_meta"] = {"threadId": thread_id}
        return self.send("tools/call", params)

    def result(self, i):
        r = self.get(i)["result"]
        return r["content"][0]["text"], bool(r.get("isError"))

    def call(self, name, **args):
        return self.result(self.call_async(name, **args))

    def close(self):
        self.p.stdin.close()
        self.p.wait(30)
        return self.p.returncode


def run_hook(state_dir, event):
    """以本测试进程的子进程运行 hook：它沿祖先链找到的就是本进程拉起的 server 的状态文件。"""
    r = subprocess.run([sys.executable, HOOK, event], input=b"{}", capture_output=True,
                       env=dict(os.environ, GEMINI_SUB_STATE_DIR=state_dir))
    check(r.returncode == 0, f"hook {event} 正常退出", r.stderr.decode("utf-8", "replace"))
    return json.loads(r.stdout.decode("utf-8")) if r.stdout.strip() else None


def check(cond, msg, detail=""):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        if detail:
            print("       " + detail[:1500].replace("\n", "\n       "))
        raise SystemExit(1)


def session_of(text):
    return re.search(r"session ([0-9a-f-]{36})", text).group(1)


def task_of(text):
    return re.search(r"\[([0-9a-f]{8})\]", text).group(1)


def head(text):
    return text.splitlines()[0]


def agy_children(server_pid):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process -Filter 'ParentProcessId={server_pid}' | "
                          "ForEach-Object { $_.ProcessId }"], capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def check_wait_dedupe(c, state, cwd):
    """等待期间先结束、已被 hook 送达的任务，等待返回时只给状态行，不再重复全文。"""
    a, _ = c.call("gemini_spawn", prompt="Reply with exactly: Q1", cwd=cwd, effort="low")
    b, _ = c.call("gemini_spawn", prompt="Run the terminal command `ping -n 20 127.0.0.1`, wait for it to finish, "
                                       "then reply with exactly: Q2", cwd=cwd, effort="low")
    id1, id2 = task_of(a), task_of(b)
    wid = c.call_async("gemini_wait", ids=[id1, id2], timeout=300)
    tasks = {}
    for _ in range(600):
        with open(os.path.join(state, c.session_file), encoding="utf-8") as fh:
            tasks = json.load(fh)["tasks"]
        if tasks[id1]["status"] != "running":
            break
        time.sleep(0.5)
    check(tasks[id1]["status"] == "completed" and tasks[id2]["status"] == "running", "Q1 先结束时 Q2 仍在运行",
          json.dumps(tasks)[:500])
    got = run_hook(state, "PostToolUse")
    ctx = got["hookSpecificOutput"]["additionalContext"] if got else ""
    check(f"[{id1}]" in ctx and f"[{id2}]" not in ctx, "hook 先送达 Q1", ctx)
    out, err = c.result(wid)
    check(not err and "already delivered" in out and out.count("--- result ---") == 1 and "Q2" in out,
          "等待返回时 Q1 只给状态行，Q2 给全文", out)


def check_codex(state, repo):
    claude = Client(state)
    c = Client(state, codex=True)
    peer = Client(state, codex=True)
    try:
        tools = c.rpc("tools/list", {})["result"]["tools"]
        check("Claude" not in json.dumps([tools, c.init]) and "detach" not in json.dumps(tools),
              "Codex 的工具说明不依赖 Claude hook")
        check("Claude Code" in claude.init["instructions"], "默认仍是 Claude 模式")
        path = os.path.join(state, "codex", f"session-{os.getpid()}-{c.p.pid}.json")
        check(os.path.isfile(path) and os.path.isfile(os.path.join(state, claude.session_file)),
              "同一父进程下，Claude 和 Codex 各有独立的状态文件")
        text, err = c.call("gemini_spawn", thread_id="one", cwd=repo, prompt="Reply with exactly: READY", effort="low")
        check(not err, "Codex 派发任务", text)
        task_id = task_of(text)
        check(c.call("gemini_status", thread_id="two") == ("no tasks", False)
              and c.call("gemini_wait", thread_id="two", timeout=1) == ("no tasks to wait for", False),
              "同一连接的其他对话不会列出或等待该任务")
        for tool, args in (("gemini_status", {"ids": [task_id]}), ("gemini_wait", {"ids": [task_id]}),
                           ("gemini_steer", {"id": task_id, "prompt": "x"}), ("gemini_interrupt", {"id": task_id})):
            msg, err = c.call(tool, thread_id="two", **args)
            check(err and "no task" in msg, f"跨对话访问被拒绝：{tool}", msg)
        check(run_hook(state, "Stop") is None, "Codex 任务不触发 Claude 的 Stop 提醒")
        for _ in range(120):
            status, err = c.call("gemini_status", thread_id="one")
            if err or "running" not in status:
                break
            time.sleep(0.5)
        check(not err and "completed" in status, "原对话可查看已完成任务", status)
        text, err = c.call("gemini_wait", thread_id="one")
        check(not err and " completed " in head(text) and "READY" in text.split("--- result ---")[-1],
              "Codex 不传 ids 也能取回等待前完成的任务", text)
        check(c.call("gemini_wait", thread_id="one") == ("no tasks to wait for", False),
              "无参数等待不重复送达")
        sid = session_of(text)
        followup = dict(thread_id="two", session_id=sid, cwd=repo, effort="low", wait_s=60,
                        prompt="Repeat the exact word from my first request. Reply with just that word.")
        msg, err = peer.call("gemini_spawn", **followup)
        check(err and "already open" in msg, "任务完成后仍阻止另一进程写同一个会话", msg)
        check(c.close() == 0, "原连接退出")
        msg, err = peer.call("gemini_spawn", **followup)
        check(not err and " completed " in head(msg) and session_of(msg) == sid
              and "READY" in msg.split("--- result ---")[-1], "原连接退出后可继续会话并保留历史", msg)
    finally:
        if c.p.poll() is None:
            c.close()
        peer.close()
        claude.close()


def main():
    work = tempfile.mkdtemp(prefix="gemini-sub-smoke-")
    state = os.path.join(work, "state")
    repo = os.path.join(work, "repo")
    os.makedirs(repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init"], cwd=repo, check=True)
    print("workdir:", work)

    print("[1] 找不到 agy 时报错")
    c = Client(state, {"GEMINI_SUB_BIN": os.path.join(work, "no-such-agy.exe")})
    text, err = c.call("gemini_spawn", prompt="x", cwd=repo)
    check(err and "gemini_spawn failed" in text, "agy 不存在时 spawn 报错", text)
    c.close()

    print("[2] 并行首调 / 续问 / 并发续问 / 参数校验")
    c = Client(state)
    i1 = c.call_async("gemini_spawn", prompt="Reply with exactly: A", cwd=repo, effort="low", wait_s=300)
    i2 = c.call_async("gemini_spawn", prompt="Reply with exactly: B", cwd=repo, effort="low", wait_s=300)
    a, ea = c.result(i1)
    b, eb = c.result(i2)
    check(not ea and not eb and " completed " in head(a) and " completed " in head(b), "两个任务并行首调都完成", a + "\n" + b)
    check("gemini-4-neon/low" in head(a), "header 带模型与思考强度", head(a))
    sid = session_of(a)
    r1 = c.call_async("gemini_spawn", prompt="Reply with exactly: C", session_id=sid, wait_s=300)
    r2 = c.call_async("gemini_spawn", prompt="Reply with exactly: D", session_id=sid, wait_s=300)
    o1, e1 = c.result(r1)
    o2, e2 = c.result(r2)
    check(sum([e1, e2]) == 1, "并发续问同一会话：一个成功一个被拒", o1 + "\n" + o2)
    ok_txt = o2 if e1 else o1
    check(session_of(ok_txt) == sid and "gemini-4-neon/low" in head(ok_txt), "续问跑在同一会话上且沿用思考强度", ok_txt)
    m, em = c.call("gemini_spawn", prompt="Reply with exactly: M", session_id=sid, effort="medium", wait_s=300)
    check(not em and " completed " in head(m) and "gemini-4-neon/medium" in head(m), "续问时改思考强度生效且完成", m)
    f, ef = c.call("gemini_spawn", prompt="Reply with exactly: E", session_id=sid, effort="ultra")
    check(ef and "valid values" in f, "非法思考强度 -> 调用报错并列出可选值", f)
    g, eg = c.call("gemini_spawn", prompt="Reply with exactly: G", session_id=sid, cwd=os.path.join(work, "gone"), wait_s=300)
    check(not eg and " completed " in head(g) and "gemini-4-neon/medium" in head(g),
          "参数校验失败后会话仍可续问，续问本进程的会话时忽略 cwd", g)
    agy_before = agy_children(c.p.pid)
    f, ef = c.call("gemini_spawn", prompt="Reply with exactly: E", cwd=repo, model="no-such-model")
    check(ef and "gemini-4-neon, gemini-4-carbon" in f, "非法模型 -> 调用报错并列出可选模型", f)
    f, ef = c.call("gemini_spawn", prompt="Reply with exactly: E", cwd=repo, model="gemini-4-carbon-low")
    check(ef and "model=gemini-4-carbon and effort=low" in f, "组合模型 id -> 提示分开传模型和思考强度", f)
    check(agy_children(c.p.pid) == agy_before, "模型参数报错不重启 agy")
    k, ek = c.call("gemini_spawn", prompt="Reply with exactly: K", session_id=sid, model="gemini-4-carbon", wait_s=300)
    check(not ek and " completed " in head(k) and "gemini-4-carbon/medium" in head(k),
          "续问时换 Carbon，沿用的思考强度它有就照用", k)
    f, ef = c.call("gemini_spawn", prompt="Reply with exactly: E", cwd=repo, model="gemini-4-carbon", effort="xhigh")
    check(ef and "valid values" in f, "显式指定模型没有的思考强度 -> 报错", f)

    print("[3] steer / 中断 / 状态列表")
    st_txt, _ = c.call("gemini_spawn", prompt="Run the terminal command `ping -n 15 127.0.0.1`, wait for it to finish, "
                                            "then report the average round trip time in one line.", cwd=repo, effort="low")
    st_id = task_of(st_txt)
    time.sleep(8)
    s_txt, es = c.call("gemini_steer", id=st_id, prompt="Additional instruction: end your final reply with the word BANANA.")
    check(not es, "steer 已送达", s_txt)
    w, _ = c.call("gemini_wait", ids=[st_id], timeout=300)
    check(" completed " in head(w) and "BANANA" in w, "steer 后任务在新指令完成时才结束，且遵循新指令", w)
    _, es2 = c.call("gemini_steer", id=st_id, prompt="x")
    check(es2, "已结束的任务不能 steer")
    run_txt, _ = c.call("gemini_spawn", prompt="Run the terminal command `ping -n 120 127.0.0.1` and wait for it to finish.",
                        cwd=repo, effort="low")
    rid = task_of(run_txt)
    time.sleep(10)
    it, ei = c.call("gemini_interrupt", id=rid)
    check(not ei and head(it).startswith(f"[{rid}]") and " interrupted " in head(it), "interrupt 后任务 interrupted", it)
    lst, _ = c.call("gemini_status")
    check(lst.count("\n") >= 5, "gemini_status 不传 ids 输出列表", lst)

    print("[3b] 取消等待：结果不算已送达，仍交给 hook")
    x_txt, _ = c.call("gemini_spawn", prompt="Reply with exactly: X", cwd=repo, effort="low")
    xid = task_of(x_txt)
    wid = c.call_async("gemini_wait", ids=[xid], timeout=300)
    for _ in range(50):
        with open(os.path.join(state, c.session_file), encoding="utf-8") as fh:
            entry = json.load(fh)["tasks"][xid]
        if entry["waited"] or entry["status"] != "running":
            break
        time.sleep(0.1)
    check(entry["waited"] and entry["status"] == "running", "取消前等待已在途、任务仍在运行", json.dumps(entry))
    c.notify("notifications/cancelled", {"requestId": wid, "reason": "test"})
    entry = {}
    for _ in range(600):
        with open(os.path.join(state, c.session_file), encoding="utf-8") as fh:
            entry = json.load(fh)["tasks"][xid]
        if entry["status"] != "running":
            break
        time.sleep(0.5)
    time.sleep(3)  # 被取消的 _wait 最多 2 秒内退出
    check(entry["status"] == "completed" and not entry["reported"], "任务完成后 reported 仍为 false", json.dumps(entry))
    check(wid not in c.resp, "被取消的请求没有应答")
    _, eb = c.call("gemini_status", ids=[xid, "nosuchid"])
    check(eb, "ids 混入不存在的 id 时 gemini_status 报错")
    got = run_hook(state, "PostToolUse")
    check(bool(got) and xid in got["hookSpecificOutput"]["additionalContext"], "报错的调用不算交付，结果改由 hook 送达")
    check(run_hook(state, "PostToolUse") is None, "hook 不重复送达")

    print("[3b2] 等待期间已由 hook 送达的结果，等待返回时不重复全文")
    check_wait_dedupe(c, state, repo)

    print("[3c] Stop hook：有 wait 在等的任务跳过提醒，没人等的只提醒一次")
    s_txt, _ = c.call("gemini_spawn", prompt="Run the terminal command `ping -n 120 127.0.0.1`, wait for it to finish, "
                                           "then reply OK.", cwd=repo, effort="low")
    long_id = task_of(s_txt)

    def waited():
        with open(os.path.join(state, c.session_file), encoding="utf-8") as fh:
            return json.load(fh)["tasks"][long_id]["waited"]

    wid = c.call_async("gemini_wait", ids=[long_id])
    for _ in range(50):
        if waited():
            break
        time.sleep(0.1)
    check(waited() and run_hook(state, "Stop") is None, "wait 在途时 Stop 放行")
    c.notify("notifications/cancelled", {"requestId": wid, "reason": "test"})
    for _ in range(50):
        if not waited():
            break
        time.sleep(0.1)
    blocked = run_hook(state, "Stop")
    check(not waited() and bool(blocked) and long_id in blocked["hookSpecificOutput"]["additionalContext"], "wait 取消后 Stop 提醒去等")
    check(run_hook(state, "Stop") is None, "同一任务不再提醒第二次")
    c.call("gemini_interrupt", id=long_id)
    check(run_hook(state, "PostToolUse") is None, "interrupt 已返回结果，hook 不重复送达")

    print("[4] review")
    with open(os.path.join(repo, "calc.py"), "w", encoding="utf-8") as fh:
        fh.write("def add(a, b):\n    return a - b\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "calc"], cwd=repo, check=True)
    rv, er = c.call("gemini_review", scope="commit", value="HEAD", cwd=repo, wait_s=600)
    check(not er and " completed " in head(rv) and "/xhigh" in head(rv) and "review" in head(rv), "gemini_review 默认 xhigh 完成", rv)
    check("calc.py" in rv, "审查结果指出 calc.py", rv)
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout.strip()
    check(not dirty, "审查没有改动仓库", dirty)
    rc, erc = c.call("gemini_review", scope="custom", cwd=repo, model="gemini-4-carbon", wait_s=600,
                     value="Check whether the add function in calc.py is correct. Report in one line.")
    check(not erc and " completed " in head(rc) and "gemini-4-carbon/high" in head(rc),
          "Carbon 没有 xhigh：review 默认强度降到 high", rc)
    _, en = c.call("gemini_review", scope="commit", value="HEAD", cwd=work)
    check(en, "非 git 目录的 review 报错")

    print("[5] 退出清理")
    server_pid = c.p.pid
    kids = agy_children(server_pid)
    check(len(kids) == 1, "server 只拉起一个 agy 进程", str(kids))
    code = c.close()
    check(code == 0, "server 正常退出")
    left = [f for f in os.listdir(state) if f.startswith("session-")]
    check(not left, "状态文件已清理", str(left))
    alive = subprocess.run(["tasklist", "/FI", f"PID eq {kids[0]}", "/NH", "/FO", "CSV"], capture_output=True,
                           encoding="mbcs", errors="replace").stdout
    check(f'"{kids[0]}"' not in alive, "agy 进程已退出", alive)

    print("[6] 冷启动时取消派发 / 新进程里续问旧会话（session/resume）")
    c = Client(state)
    server_log = os.path.join(state, "server.log")
    log_start = os.path.getsize(server_log)

    def new_log():
        with open(server_log, encoding="utf-8") as fh:
            fh.seek(log_start)
            return fh.read()

    cid = c.call_async("gemini_spawn", prompt="Create a file named cancelled.txt in the current directory.", cwd=repo)
    # 等 agy 拉起后再取消，落在冷启动开第一个会话的几秒里，走"开完会话、发 prompt 前"的检查
    for _ in range(100):
        if "启动 agy" in new_log():
            break
        time.sleep(0.1)
    time.sleep(1)
    c.notify("notifications/cancelled", {"requestId": cid, "reason": "test"})
    for _ in range(120):
        if "dispatch cancelled" in new_log():
            break
        time.sleep(0.5)
    with open(os.path.join(state, c.session_file), encoding="utf-8") as fh:
        tasks = json.load(fh)["tasks"]
    check("dispatch cancelled" in new_log() and not tasks and cid not in c.resp,
          "开会话期间取消的派发：没有登记任务、没有应答", new_log()[-500:] + json.dumps(tasks)[:500])
    check(not os.path.exists(os.path.join(repo, "cancelled.txt")), "取消的派发没有执行")
    r, er = c.call("gemini_spawn", prompt="What letter did I ask you to reply with in my first message? Reply with just that letter.",
                   session_id=sid, cwd=repo, effort="low", wait_s=300)
    check(not er and " completed " in head(r) and session_of(r) == sid, "resume 后续问完成", r)
    check(re.search(r"(^|\W)A(\W|$)", r.split("--- result ---", 1)[-1]) is not None, "resume 后保留上下文", r)
    _, eb = c.call("gemini_spawn", prompt="x", session_id="00000000-0000-0000-0000-000000000000", cwd=repo)
    check(eb, "续问不存在的会话报错")
    check(c.close() == 0, "server 正常退出")

    print("[7] Codex 对话隔离 / 无 hook 取回结果")
    check_codex(state, repo)
    shutil.rmtree(work, ignore_errors=True)
    print("ALL OK")


if __name__ == "__main__":
    main()

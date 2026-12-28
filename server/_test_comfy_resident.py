# -*- coding: utf-8 -*-
"""验证「ComfyUI 常驻 + /free 卸模型」能不能替代「每次起停进程」。

问题（2026-12-02 用户反馈）：切换一次就起停一遍 ComfyUI，浏览器里堆了一堆
ComfyUI 页面/实例；日志也显示今天 46 次发起 / 34 次完成（12 次重复）。

如果 ComfyUI 的 /free（unload_models + free_memory）能把显存腾出来，
就可以：ComfyUI 常驻不杀 → 切文本时卸模型 → llama 照样能加载 →
切回出图时 llama 停掉，ComfyUI 按需重载模型（不用重启进程）。

测法：
  1. 起 ComfyUI，测空载显存
  2. 出一张小图（把模型加载进显存），测显存
  3. POST /free，测显存是否回落
  4. 在 ComfyUI 进程还活着的情况下启动 llama-server，看能否加载成功
  5. 收尾：停 llama，确认还能出图（模型会重载）
"""
import json
import subprocess
import time
import urllib.request

COMFY = "http://127.0.0.1:8192"
LLM_PORT = 18102
CFG = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))
TOK = CFG["auth"]["token"]
API = "http://127.0.0.1:8210"
COMFY_CMD = r"<WB_ROOT>\start_comfy.cmd"
LLM_CMD = r"<WB_ROOT>\start_llm_gpu.cmd"


def sh(cmd, timeout=60):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (r.stdout or "") + (r.stderr or "")


def vram():
    out = sh(["nvidia-smi", "--query-gpu=memory.used,memory.free",
              "--format=csv,noheader,nounits"]).strip()
    try:
        u, f = out.split(",")
        return int(u), int(f)
    except Exception:
        return -1, -1


def http(url, method="GET", body=None, timeout=60, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception:
            return raw


def wait_url(url, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=4)
            return True
        except Exception:
            time.sleep(3)
    return False


def start_comfy():
    subprocess.run(["cmd", "/c", "start", "/b", "cmd", "/c", COMFY_CMD],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=30)
    return wait_url(COMFY + "/system_stats", 300)


def free_comfy():
    t0 = time.time()
    try:
        r = http(COMFY + "/free", "POST",
                 {"unload_models": True, "free_memory": True}, timeout=120)
        return True, time.time() - t0, str(r)[:80]
    except Exception as e:
        return False, time.time() - t0, repr(e)[:120]


def gen_image(w=384, h=384, steps=6):
    r = http(API + "/api/image", "POST",
             {"prompt": "a small cup", "width": w, "height": h, "steps": steps},
             timeout=900, headers={"X-WB-Token": TOK})
    jid = r["job"]["id"]
    for _ in range(120):
        time.sleep(3)
        s = http(API + "/api/job/" + jid, headers={"X-WB-Token": TOK})["job"]
        if s["state"] in ("done", "error"):
            return s["state"], s.get("progress")
    return "timeout", None


def main():
    fails = []

    def check(name, cond, detail=""):
        print("  %s %-44s %s" % ("PASS" if cond else "FAIL", name, detail))
        if not cond:
            fails.append(name)

    print("=" * 78)
    print("0) 清场：停 llama 和 comfy")
    print("=" * 78)
    subprocess.run(["taskkill", "/F", "/IM", "llama-server.exe"], capture_output=True)
    for pid in _comfy_pids():
        sh(["taskkill", "/F", "/PID", str(pid)])
    time.sleep(3)
    u, f = vram()
    print("  基线显存 used=%d free=%d" % (u, f))

    print()
    print("=" * 78)
    print("1) 起 ComfyUI，看空载占多少")
    print("=" * 78)
    if not start_comfy():
        print("  ✗ ComfyUI 起不来")
        return 2
    time.sleep(3)
    u0, f0 = vram()
    print("  ComfyUI 空载: used=%d free=%d" % (u0, f0))

    print()
    print("=" * 78)
    print("2) 出一张图（模型进显存）")
    print("=" * 78)
    st, prog = gen_image()
    u1, f1 = vram()
    print("  出图结果=%s | 出图后显存 used=%d free=%d" % (st, u1, f1))
    check("2 出图成功", st == "done", st)

    print()
    print("=" * 78)
    print("3) POST /free 卸模型，看显存是否回落")
    print("=" * 78)
    ok, dt, msg = free_comfy()
    check("3 /free 调用成功", ok, "%.1fs %s" % (dt, msg))
    time.sleep(4)
    u2, f2 = vram()
    print("  /free 后: used=%d free=%d（卸前 used=%d）" % (u2, f2, u1))
    freed = u1 - u2
    print("  释放了 %d MiB" % freed)
    check("3b 显存确实回落（≥2000MiB）", freed >= 2000, "释放 %d MiB" % freed)
    check("3c 回落接近空载水平（差值<1200MiB）", (u2 - u0) < 1200,
          "u2=%d u0=%d" % (u2, u0))

    print()
    print("=" * 78)
    print("4) ★ ComfyUI 进程还活着，启动 llama-server 看能否加载")
    print("=" * 78)
    comfy_alive = _comfy_pids()
    print("  ComfyUI pid: %s（应仍在）" % comfy_alive)
    check("4a ComfyUI 进程存活", len(comfy_alive) > 0, str(comfy_alive))

    subprocess.run(["cmd", "/c", "start", "/b", "cmd", "/c", LLM_CMD],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=30)
    ok_llm = wait_url("http://127.0.0.1:%d/health" % LLM_PORT, 420)
    u3, f3 = vram()
    print("  llama 就绪=%s | 显存 used=%d free=%d" % (ok_llm, u3, f3))
    check("4b ComfyUI 常驻时 llama 仍能加载", ok_llm, "free=%d" % f3)
    check("4c 两个进程同时存在", len(_comfy_pids()) > 0 and _llama_pids() > 0,
          "comfy=%d llama=%d" % (len(_comfy_pids()), _llama_pids()))

    print()
    print("=" * 78)
    print("5) 停 llama 后再出图（ComfyUI 按需重载模型）")
    print("=" * 78)
    subprocess.run(["taskkill", "/F", "/IM", "llama-server.exe"], capture_output=True)
    time.sleep(4)
    t0 = time.time()
    st2, _ = gen_image()
    print("  第二次出图=%s 用时 %.0fs（含模型重载）" % (st2, time.time() - t0))
    check("5 常驻进程能重载模型出图", st2 == "done", st2)

    print()
    print("=" * 78)
    if fails:
        print("❌ 失败 %d 项: %s" % (len(fails), ", ".join(fails)))
        return 1
    print("✅ 验证通过：ComfyUI 可以常驻，用 /free 卸模型给 llama 让路")
    print("   收益：切换不再起停进程；镜像/浏览器页面不会越堆越多")
    return 0


def _comfy_pids():
    out = sh(["powershell", "-NoProfile", "-c",
              "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
              "Where-Object { $_.CommandLine -like '*ComfyUI*main.py*' }).ProcessId"])
    return [x.strip() for x in out.splitlines() if x.strip().isdigit()]


def _llama_pids():
    out = sh(["powershell", "-NoProfile", "-c",
              "@(Get-Process llama-server -ErrorAction SilentlyContinue).Count"])
    try:
        return int(out.strip() or 0)
    except Exception:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

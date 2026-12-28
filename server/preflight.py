# -*- coding: utf-8 -*-
"""测试前置：确保文本模型在场（红队/回归都会先跑这个）。

为什么需要（2026-12-02 红队实测踩到）：
  手机端切到**出图模式**时，桥接会**主动停掉 llama-server**（腾 8GB 显存给 ComfyUI）。
  所以任何活体测试都可能撞上「模型不在场」——
  第一版红队就是这样：4 条活体断言全挂，根因是 22:36:53 手机切了出图模式，
  **不是代码问题**。不区分这两种失败，就会把环境故障当成代码缺陷（假失败）。

★ 只等，不抢（2026-12-02 用户明确要求「另一个会话在改，别打架」）：
  **绝不**调 POST /api/mode 去切模式 —— 那会把另一个会话正在跑的出图打断。
  这里只**轮询等待**：出图模式空闲 180s 后桥接自己会切回文本（自动回切已启用）。
  等不到就报「环境未就绪」，由调用方决定是跳过还是等。

用法：
    ok, info = preflight.ensure_text_model(wait_sec=300)
    info: alive_before / waited_sec / ready
"""
import json
import time
import urllib.request

WB = "http://127.0.0.1:8210"
LLM_HEALTH = "http://127.0.0.1:18102/health"
COMFY_QUEUE = "http://127.0.0.1:8192/queue"


def _token():
    """令牌单一事实源 = config.json；读不到就让请求直接失败（不要回退到写死的旧值）。"""
    cfg = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))
    return cfg["auth"]["token"]


def llm_alive(timeout=5):
    """文本模型在不在。"""
    try:
        with urllib.request.urlopen(LLM_HEALTH, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def comfy_busy(timeout=5):
    """ComfyUI 是不是正在出图（只是用来给人看解释，不做任何干预）。"""
    try:
        with urllib.request.urlopen(COMFY_QUEUE, timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
            return bool(d.get("queue_running"))
    except Exception:
        return False


def ensure_text_model(wait_sec=300, verbose=True):
    """**只等不抢**：等文本模型自己回来。返回 (ok, info)。

    ok=False 表示「环境未就绪」—— 调用方应把它当成 SKIP，而不是断言失败。
    """
    info = {"alive_before": llm_alive(), "waited_sec": 0, "ready": False,
            "comfy_busy": False, "mode": None}
    if info["alive_before"]:
        info["ready"] = True
        return True, info
    if verbose:
        print("[preflight] 文本模型不在场（多半是切到出图模式腾显存去了）")
    info["comfy_busy"] = comfy_busy()
    if verbose:
        print("[preflight] 出图模式%s；**只等待，不切模式**（不打断别的会话）"
              % ("正在出图" if info["comfy_busy"] else "空闲"))
    t0 = time.time()
    while time.time() - t0 < wait_sec:
        if llm_alive():
            info["waited_sec"] = round(time.time() - t0, 1)
            info["ready"] = True
            if verbose:
                print("[preflight] 文本模型已就绪（等了 %.1fs）" % info["waited_sec"])
            return True, info
        time.sleep(5)
    info["waited_sec"] = round(time.time() - t0, 1)
    if verbose:
        print("[preflight] 等了 %.0fs 模型仍未回来 → 环境未就绪（跳过活体断言）"
              % info["waited_sec"])
    return False, info


if __name__ == "__main__":
    ok, info = ensure_text_model(wait_sec=300)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    raise SystemExit(0 if ok else 2)

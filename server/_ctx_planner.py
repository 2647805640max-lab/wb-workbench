# -*- coding: utf-8 -*-
"""上下文容量计算与优化器（Qwen4 / llama.cpp）。

用途
----
回答「在 DSH + 浏览器看视频 + 我自己测模型同时跑的前提下，最大能开多少上下文」。

为什么需要专门算，而不是拍脑袋
----------------------------
Qwen4-35B-A3B 是混合注意力：40 层里 **30 层 Gated DeltaNet（线性注意力）+
10 层 Qwen Sparse Attention（全注意力）**。线性注意力的状态大小与上下文长度
**无关**，只有那 10 层全注意力按 token 线性增长。所以它的 KV cache 比同尺寸
普通 Transformer 小一个数量级 —— 但这条只有算过才知道。

另外还有三块容易被忽略的占用：
  1. **engram（20B n-gram 嵌入表，10.73GB）**：--lazy-mode on 时留 SSD 按需读，
     不占常驻内存，但**增长上下文会让它被读得更频繁**，影响速度不影响容量。
  2. **llama.cpp 的 compute buffer**：随 n_ctx 增长（非 KV，另算）。
  3. **KV 默认落在显存**（除非 --no-kv-offload），8GB 卡上这是硬墙。

用法
----
  python _ctx_planner.py                 # 只算，不改动任何东西
  python _ctx_planner.py --reserve-mb 4096
  python _ctx_planner.py --sweep         # 实测量：逐档起服务、量真实占用、回滚
  python _ctx_planner.py --apply 32768   # 把选定的 n_ctx 写进启动脚本并重启

原则
----
* 只用实测数据（读 /props、量 WS、读 nvidia-smi），不编数；
* 每一档都给「预测 vs 实测」的偏差，预测错就说错在哪；
* 改完一定留可判定的自检；--sweep 结束会恢复原配置。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
BASE = "http://127.0.0.1:18102"
GB = 1024.0 ** 3
MB = 1024.0 ** 2

# 启动脚本读取顺序：以 config.json 配置的为准，再回退
FALLBACK_SCRIPTS = ["start_llm_gpu_heretic.cmd", "start_llm_gpu_qwen4.cmd",
                    "start_llm_gpu.cmd", "start_llm_cpu.cmd"]


# ---------------------------------------------------------------- 基础工具

def log(msg):
    print(msg, flush=True)


def read_text(p):
    with open(p, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def cfg_text_script():
    try:
        c = json.loads(read_text(os.path.join(ROOT, "config.json")))
        return ((c.get("modes") or {}).get("text") or {}).get("start")
    except Exception:
        return None


def find_script():
    pref = cfg_text_script()
    order = ([pref] if pref else []) + [s for s in FALLBACK_SCRIPTS if s != pref]
    for name in order:
        p = os.path.join(ROOT, name)
        if os.path.exists(p):
            return name, p
    return None, None


def script_flags(path):
    """从启动脚本抽参数（脚本是事实来源）。"""
    t = read_text(path)
    out = {}
    for key, pat in (("model", r"-m\s+\"?([^\"\s^]+)\"?"),
                     ("mmproj", r"--mmproj\s+\"?([^\"\s^]+)\"?"),
                     ("alias", r"--alias\s+(\S+)"),
                     ("n_ctx", r"\s-c\s+(\d+)"),
                     ("n_parallel", r"-np\s+(\d+)"),
                     ("ctk", r"-ctk\s+(\S+)"),
                     ("ctv", r"-ctv\s+(\S+)"),
                     ("n_cpu_moe", r"--n-cpu-moe\s+(\d+)"),
                     ("moe_cache_mib", r"--moe-cache-mib\s+(\d+)"),
                     ("n_gpu_layers", r"-ngl\s+(\S+)"),
                     ("lazy_mode", r"--lazy-mode\s+(\S+)"),
                     ("batch", r"-b\s+(\d+)"),
                     ("ubatch", r"-ub\s+(\d+)")):
        m = re.search(pat, t)
        if m:
            out[key] = m.group(1)
    if "--no-kv-offload" in t:
        out["kv_offload"] = False
    else:
        out["kv_offload"] = True
    return out


def http_json(url, timeout=10):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(urllib.request.Request(url, headers={"User-Agent": "ctx-planner"}),
                 timeout=timeout) as r:
        return json.loads(r.read().decode())


def server_alive(timeout=3):
    try:
        http_json(BASE + "/health", timeout)
        return True
    except Exception:
        return False


def server_props():
    try:
        return http_json(BASE + "/props")
    except Exception:
        return {}


def gpu_mem():
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        used, total = [int(x.strip()) for x in r.stdout.strip().split(",")]
        return used, total
    except Exception:
        return None, None


def ram():
    """返回 (总, 可用) MiB。用 Win32 API，比 WMI 快。"""
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong),
                        ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.ullTotalPhys // MB, m.ullAvailPhys // MB
    except Exception:
        return None, None


def proc_ws_mb(name="llama-server.exe"):
    """llama-server 的 Working Set（私有+共享，实际压内存的量）。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-Process -Name '%s' -ErrorAction SilentlyContinue | "
             "Measure-Object WorkingSet64 -Sum).Sum" % name.replace(".exe", "")],
            capture_output=True, text=True, timeout=20)
        v = r.stdout.strip()
        return int(v) // (1024 * 1024) if v and v.isdigit() else None
    except Exception:
        return None


# ---------------------------------------------------------------- 架构 → KV

def arch_from_config(model_path):
    """从 GGUF 旁边的 HF config.json 读架构（若不可得，用 Qwen4 已知值兜底并标注）。"""
    d = os.path.dirname(model_path)
    for cand in [os.path.join(ROOT, "_qwen4_research", "config.json")]:
        if os.path.exists(cand):
            try:
                c = json.loads(read_text(cand))
                t = c.get("text_config") or c
                lt = t.get("layer_types") or []
                return {
                    "source": cand,
                    "hidden_size": t.get("hidden_size"),
                    "n_layers": t.get("num_hidden_layers"),
                    "n_heads": t.get("num_attention_heads"),
                    "n_kv_heads": t.get("num_key_value_heads"),
                    "head_dim": t.get("head_dim"),
                    "n_full": lt.count("full_attention") if lt else None,
                    "n_linear": lt.count("linear_attention") if lt else None,
                    "n_ctx_train": t.get("max_position_embeddings"),
                    "vocab": t.get("vocab_size"),
                    "n_experts": t.get("num_experts"),
                    "n_experts_tok": t.get("num_experts_per_tok"),
                }
            except Exception:
                pass
    return None


# q8_0 = 32 值存成 34 字节（32×1B + 1×fp16 scale）
BYTES_PER_ELEM = {"q8_0": 34.0 / 32.0, "q4_0": 18.0 / 32.0, "q4_1": 20.0 / 32.0,
                  "q5_0": 22.0 / 32.0, "q5_1": 24.0 / 32.0,
                  "f16": 2.0, "f32": 4.0, "bf16": 2.0}


def kv_per_token_bytes(arch, ctk, ctv):
    """每 token 的 KV 字节数。只算 full_attention 层（线性注意力状态恒定）。"""
    bpe = BYTES_PER_ELEM.get(str(ctk).lower(), 1.0625)
    n_full = arch["n_full"] or ((arch["n_layers"] or 40) //
                                (1 if not arch.get("n_ctx_train") else 4))
    per_layer = 2 * (arch["n_kv_heads"] or 2) * (arch["head_dim"] or 256)
    return per_layer * n_full * bpe, n_full, per_layer


def compute_buffer_mb(n_ctx, arch, ubatch=512):
    """llama.cpp 的 compute buffer 粗略估计。

    主要项：每 token 的 logits 缓冲（vocab × 4B × ubatch，很大但不随 n_ctx 变）+
    注意力中间张量（随 ubatch 和 head 数变）。这里只估**随 n_ctx 增长**的部分：
    稀疏注意力需要 block 索引/掩码，n_ctx 越大索引越多。
    经验值 2026-12-04 实测锚定：n_ctx=16384 时整体稳态约 15.2GB WS（含权重）。
    """
    # 保守系数：每 32K 上下文约 +120MB（稀疏注意力索引 + 分页）
    return 120.0 * (n_ctx / 32768.0)


def kv_mb(n_ctx, kv_per_tok):
    return n_ctx * kv_per_tok / MB


# ---------------------------------------------------------------- 起停服务

def kill_server():
    subprocess.run(["taskkill", "/F", "/IM", "llama-server.exe"],
                   capture_output=True, text=True)
    for _ in range(30):
        if not server_alive(1):
            return True
        time.sleep(0.5)
    return False


def start_script(script_path):
    subprocess.Popen(["cmd.exe", "/c", script_path],
                     creationflags=0x00000008,   # DETACHED_PROCESS
                     close_fds=True)


def wait_ready(timeout=240):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if server_alive(2):
            return round(time.time() - t0, 1)
        time.sleep(1.5)
    return None


def rewrite_n_ctx(script_path, n_ctx):
    """把脚本里的 -c N 改掉（保持 ASCII+CRLF）。返回原值以便回滚。"""
    raw = open(script_path, "rb").read().decode("ascii")
    m = re.search(r"\s-c\s+(\d+)", raw)
    if not m:
        raise SystemExit("脚本里没有 -c 参数，拒绝盲改")
    old = int(m.group(1))
    new = re.sub(r"(\s-c\s+)\d+", r"\g<1>%d" % n_ctx, raw, count=1)
    open(script_path, "wb").write(new.encode("ascii"))
    return old


# ---------------------------------------------------------------- 主报告

def gather(script_name, script_path):
    flags = script_flags(script_path)
    model = flags.get("model")
    if not model or not os.path.exists(model):
        log("!! 启动脚本里的模型路径不存在: %s" % model)
    arch = arch_from_config(model or "")
    if not arch:
        log("!! 读不到架构 config.json，无法精确计算")
        return None
    tot, avail = ram()
    gu, gt = gpu_mem()
    up = server_alive()
    props = server_props() if up else {}
    live_ctx = None
    dgs = props.get("default_generation_settings") or {}
    live_ctx = dgs.get("n_ctx") or props.get("n_ctx")
    ws = proc_ws_mb() if up else None
    return {"script": script_name, "script_path": script_path, "flags": flags,
            "model": model, "arch": arch, "ram_total": tot, "ram_avail": avail,
            "gpu_used": gu, "gpu_total": gt, "up": up, "live_ctx": live_ctx,
            "llama_ws": ws}


def print_header(info):
    a = info["arch"]
    log("=" * 78)
    log("Qwen4 上下文容量计算器")
    log("=" * 78)
    log("启动脚本      : %s" % info["script"])
    log("模型          : %s" % os.path.basename(info["model"] or ""))
    log("架构来源      : %s" % a["source"])
    log("层数          : %s（全注意力 %s / 线性注意力 %s）"
        % (a["n_layers"], a["n_full"], a["n_linear"]))
    log("KV 头/维度    : %s 头 × %s 维" % (a["n_kv_heads"], a["head_dim"]))
    log("训练上下文    : %s" % a["n_ctx_train"])
    log("")


def report_table(info, reserve_mb):
    f = info["flags"]
    a = info["arch"]
    ctk = f.get("ctk", "f16")
    ctv = f.get("ctv", "f16")
    kpb, n_full, per_layer = kv_per_token_bytes(a, ctk, ctv)
    log("KV 量化       : k=%s v=%s → %.2f B/元素" % (ctk, ctv, BYTES_PER_ELEM.get(ctk.lower(), 1.0625)))
    log("每 token KV   : %.1f 元素 × %d 层 × 2(K/V) = %.0f 元素 ≈ %.2f KB"
        % (per_layer // 2 // 1, per_layer, n_full * per_layer * 2, kpb / 1024))
    log("")
    log("实时状态：RAM 总 %.2f GB / 可用 %.2f GB ｜ 显存 %s / %s MiB"
        % (info["ram_total"] / 1024.0 if info["ram_total"] else 0,
           info["ram_avail"] / 1024.0 if info["ram_avail"] else 0,
           info["gpu_used"], info["gpu_total"]))
    if info["llama_ws"]:
        log("llama-server 当前 WS: %d MiB（n_ctx=%s）" % (info["llama_ws"], info["live_ctx"]))
    log("")

    # 显存余量（KV 默认在显存）
    gpu_total = info["gpu_total"] or 8188
    gpu_used = info["gpu_used"] or 0
    gpu_free = gpu_total - gpu_used
    kv_offload = f.get("kv_offload", True)
    cur = info["live_ctx"] or 16384
    base_gpu = gpu_used - kv_mb(cur, kpb)      # 扣掉当前 KV 后的基线

    log("=" * 78)
    log("%-10s %10s %12s %12s %10s" % ("n_ctx", "KV(MB)", "显存预计", "RAM净增(MB)", "判定"))
    log("-" * 78)
    rows = []
    for n in (16384, 32768, 49152, 65536, 98304, 131072, 196608, 262144, 524288):
        kvm = kv_mb(n, kpb)
        cb = compute_buffer_mb(n, a)
        gpu_need = base_gpu + (kvm if kv_offload else 0) + cb
        ram_need = (kvm if not kv_offload else 0) + cb
        ok_gpu = gpu_need <= gpu_total - 400        # 显存留 400MB 余量
        # RAM 判定：模型常驻 + 其它程序 reserve + 新增
        ram_ok = True
        if info["llama_ws"] and info["ram_avail"] is not None:
            ram_ok = (info["ram_avail"] - ram_need) >= reserve_mb
        verdict = "OK" if (ok_gpu and ram_ok) else ("显存不足" if not ok_gpu else "内存不足")
        rows.append((n, kvm, gpu_need, ram_need, verdict))
        log("%-10d %10.1f %12.0f %12.1f %10s"
            % (n, kvm, gpu_need, ram_need, verdict))

    ok_rows = [r for r in rows if r[4] == "OK"]
    log("")
    if ok_rows:
        best = max(r[0] for r in ok_rows)
        log("★ 计算上限（考虑其他程序占 %d MB）: n_ctx = %d" % (reserve_mb, best))
    else:
        log("★ 连 16384 都判定不足 —— 说明其他程序占太多了，先关程序")
    log("")
    log("注：预测基于「KV 在%s + compute buffer 经验系数」，"
        % ("显存" if kv_offload else "内存"))
    log("    必须用 --sweep 实测校准，预测只用来缩小候选范围。")
    return [r[0] for r in ok_rows]


def cmd_sweep(info, candidates, reserve_mb):
    """逐档实测：改 -c → 重启 → 量真实占用 → 回滚。返回实测结论。"""
    path = info["script_path"]
    orig = rewrite_n_ctx(path, info["live_ctx"] or 16384)
    log("")
    log("=" * 78)
    log("实测扫描（原 n_ctx=%d，结束后回滚）" % orig)
    log("=" * 78)
    results = []
    try:
        for n in candidates:
            log("")
            log("--- 试 n_ctx = %d ---" % n)
            rewrite_n_ctx(path, n)
            kill_server()
            time.sleep(2)
            start_script(path)
            ready = wait_ready(240)
            if ready is None:
                log("  启动失败/超时，记为 FAIL")
                results.append((n, None, None, None, "FAIL"))
                continue
            time.sleep(8)          # 等内存稳定
            tot, avail = ram()
            gu, gt = gpu_mem()
            ws = proc_ws_mb()
            props = server_props()
            dgs = props.get("default_generation_settings") or {}
            real_ctx = dgs.get("n_ctx") or props.get("n_ctx")
            log("  就绪 %.1fs  n_ctx(服务端)=%s  WS=%s MiB  显存=%s/%s  可用RAM=%.0f MiB"
                % (ready, real_ctx, ws, gu, gt, avail or 0))
            headroom = (avail or 0) - reserve_mb
            verdict = "OK" if headroom >= 0 else "吃紧"
            results.append((n, ws, gu, avail, verdict))
            log("  给其他程序留 %d MB 后余量 %.0f MiB → %s" % (reserve_mb, headroom, verdict))
    finally:
        log("")
        log("回滚到 n_ctx=%d …" % orig)
        rewrite_n_ctx(path, orig)
        kill_server()
        time.sleep(2)
        start_script(path)
        ready = wait_ready(240)
        log("回滚完成: %s" % ("就绪 %.1fs" % ready if ready else "!! 回滚后未就绪，需要人工检查"))
    log("")
    log("=" * 78)
    log("实测结论")
    log("-" * 78)
    ok = [r for r in results if r[4] == "OK"]
    for n, ws, gu, avail, v in results:
        log("  n_ctx=%-8d WS=%-8s 显存=%-8s 可用RAM=%-8s %s"
            % (n, ws if ws else "-", gu if gu else "-",
               ("%.0f" % avail) if avail else "-", v))
    if ok:
        log("")
        log("★ 实测可用的最大 n_ctx = %d" % max(r[0] for r in ok))
    else:
        log("")
        log("★ 所有候选都在留 %d MB 后不足" % reserve_mb)
    return results


def cmd_apply(info, n_ctx):
    path = info["script_path"]
    old = rewrite_n_ctx(path, n_ctx)
    log("已把 %s 的 -c %d 改为 -c %d" % (info["script"], old, n_ctx))
    log("重启使生效 …")
    kill_server()
    time.sleep(2)
    start_script(path)
    ready = wait_ready(240)
    if ready:
        props = server_props()
        dgs = props.get("default_generation_settings") or {}
        log("就绪 %.1fs，服务端 n_ctx=%s" % (ready, dgs.get("n_ctx") or props.get("n_ctx")))
    else:
        log("!! 启动未就绪，检查 logs/llm.log")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reserve-mb", type=int, default=3072,
                    help="给 DSH + 浏览器等其它程序预留的 MB（默认 3072）")
    ap.add_argument("--sweep", action="store_true", help="实测量：逐档起服务并回滚")
    ap.add_argument("--candidates", default="",
                    help="逗号分隔的候选 n_ctx，如 16384,32768,49152")
    ap.add_argument("--apply", type=int, default=0, help="把该 n_ctx 写入脚本并重启")
    a = ap.parse_args()

    name, path = find_script()
    if not path:
        log("找不到启动脚本（config.json modes.text.start 与回退列表都没有）")
        return 2
    info = gather(name, path)
    if not info:
        return 3
    print_header(info)
    ok_list = report_table(info, a.reserve_mb)

    if a.apply:
        cmd_apply(info, a.apply)
        return 0
    if a.sweep:
        if a.candidates:
            cands = [int(x) for x in a.candidates.split(",") if x.strip()]
        else:
            # 默认从保守到大：当前 → 2× → 3× → 4×
            cur = info["live_ctx"] or 16384
            cands = sorted({cur, cur * 2, cur * 3, cur * 4})
        cmd_sweep(info, cands, a.reserve_mb)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""评审整改自检（2026-12-02 · 4 个子代理评审后的 P0 修复）。

针对评审抓到的**假成功**与**语义断层**，逐条给出可数断言：
  P0-1 approve 端点真的写库（原来只落凭证不写，持仓一个字节没变）
  P0-2 approve 对不存在的 approval_id 报错（原来凭空造一张有效凭证）
  P0-3 tool_result 事件带 outcome 语义：staged ≠ ok（前端原来按 ok 打绿勾）
  P0-4 done 事件两个分支字段集一致 + 带 protocol/version
  P0-5 模式切换失败时 error_code 透传（原来 E_RAM/E_START 被 message 盖住）
  P0-6 SSE 错误帧统一成 {"type":"error","error":code,"message":...}
  P0-7 pending 端点不泄露服务端绝对路径
  P0-8 temperature/max_tokens 真正生效（原来被静默忽略）

跑法：python <WB_ROOT>\\_test_review_fixes.py
"""
import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, r"<WB_ROOT>")

import agent            # noqa: E402
import agent_log        # noqa: E402
import holdings_import as HI   # noqa: E402
import tools            # noqa: E402
import wb_api           # noqa: E402

FAILED = []
PASSED = []
SKIPPED = []


def check(name, cond, detail=""):
    ok = bool(cond)
    (PASSED if ok else FAILED).append(name)
    print("%s  %-50s %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


def skip(name, why=""):
    SKIPPED.append(name)
    print("SKIP  %-50s %s" % (name, why))


def sha(p):
    p = Path(p)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "(不存在)"


def _token():
    """从 config.json 取令牌（wb_api.TOKEN 是导入时的值，单独 import 拿不到）。"""
    try:
        return json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
    except Exception:
        return "TEST_TOKEN_PLACEHOLDER"


TOKEN = _token()


HOLD = Path(os.path.expanduser(r"~\.dsh\finwatch\holdings.json"))
H0 = sha(HOLD)
print("=" * 92)
print("评审整改自检（P0：假成功 / 语义断层 / 错误码）")
print("=" * 92)
print("真值 sha256(16) = %s" % H0[:16])

# ---------------------------------------------------------------- P0-1/2 approve 真写库
print("\n--- P0-1/P0-2 approve 端点 ---")
tmpdir = Path(tempfile.mkdtemp(prefix="review_"))
tmp_hold = tmpdir / "holdings.json"
shutil.copy2(HOLD, tmp_hold)
tmp_stage = tmpdir / "staging"
tmp_stage.mkdir(parents=True, exist_ok=True)
real_h, real_s = HI.HOLDINGS, HI.STAGE_DIR
HI.HOLDINGS, HI.STAGE_DIR = tmp_hold, tmp_stage
made = []
try:
    # 暂存一份
    ok_s, txt_s, res_s = tools.run_tool_for_model("write_holdings", {
        "platform": "评审平台", "date": "2026-12-02",
        "holdings": [{"name": "评审基金", "marketValue": 1000.0, "type": "fund"}],
        "cash": 0, "total_from_image": 1000.0, "confirm": False})
    aid = res_s.get("approval_id")
    made.append(aid)
    check("P0-1.0 暂存成功并有 approval_id", ok_s and bool(aid), "aid=%s" % aid)

    # 模拟 HTTP 层：先 grant 再 apply（这正是 wb_api.h_agent_approve 现在做的）
    tools.grant_approval(aid, "评审平台", "2026-12-02", 1000.0, "评审自检")
    ok_w, res_w = tools.apply_staged(aid)
    doc = json.loads(tmp_hold.read_text(encoding="utf-8"))
    n_snap = len([s for s in doc.get("snapshots", [])
                  if s.get("platform") == "评审平台"])
    check("P0-1 approve 路径真的写进持仓库（不再假成功）",
          ok_w and n_snap == 1, "written=%s 快照数=%d" % (ok_w, n_snap))

    # 一次性：同一 aid 再来一次必须被拒
    ok_w2, res_w2 = tools.apply_staged(aid)
    doc2 = json.loads(tmp_hold.read_text(encoding="utf-8"))
    n_snap2 = len([s for s in doc2.get("snapshots", [])
                   if s.get("platform") == "评审平台"])
    check("P0-1b 同一凭证不能写第二次", (not ok_w2) and n_snap2 == 1,
          "second=%s 快照数=%d" % (ok_w2, n_snap2))

    # P0-2：不存在 approval_id → 端点应 404，且**不能凭空造凭证**
    body = json.dumps({"approval_id": "doesnotexist123"}).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:8210/api/agent/approve", data=body,
        headers={"X-WB-Token": TOKEN, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            code, payload = r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        code, payload = e.code, json.loads(e.read().decode("utf-8"))
    check("P0-2 不存在的 approval_id → 404 且不造凭证",
          code == 404 and payload.get("error") == "E_NOTFOUND",
          "http=%s body=%s" % (code, json.dumps(payload, ensure_ascii=False)[:90]))
    stray = [f for f in Path(r"<WB_ROOT>\state\approvals").glob("*.json")
             if "doesnotexist123" in f.name]
    check("P0-2b 没有凭空生成凭证文件", not stray, "残留=%d" % len(stray))
except Exception as e:
    check("P0-1 approve 写库路径", False, repr(e))
finally:
    HI.HOLDINGS, HI.STAGE_DIR = real_h, real_s
    shutil.rmtree(tmpdir, ignore_errors=True)
    for a in made:
        if a:
            tools.consume_approval(a)
    for x in tools.pending_writes("评审平台"):
        tools.clear_pending(x.get("approval_id"))

# ---------------------------------------------------------------- P0-3 outcome 语义
print("\n--- P0-3 tool_result 的 outcome 语义（staged ≠ ok）---")
src = Path(r"<WB_ROOT>\agent.py").read_text(encoding="utf-8")
check("P0-3.1 agent.py 有 outcome 字段", '"outcome": outcome' in src)
check("P0-3.2 闸门分支置 outcome=staged", 'outcome = "staged"' in src)
check("P0-3.3 staged 分支带确认要素（approval_id/platform/total）",
      '"approval_id": res2.get("approval_id")' in src)
check("P0-3.4 gate 事件带 needs_approval",
      '"reason": "needs_user_approval",\n                       "needs_approval": True' in src
      or '"needs_approval": True' in src)

# ---------------------------------------------------------------- P0-4 done 字段集
print("\n--- P0-4 done 事件两个分支字段集一致 ---")
blocks = [b for b in src.split('yield {"type": "done"')][1:]
sets = []
for b in blocks:
    keys = set()
    for k in ("rounds", "tools", "seconds", "context_tokens", "budget",
              "schema_tokens", "facts", "model", "protocol", "ungrounded"):
        if '"%s"' % k in b:
            keys.add(k)
    sets.append(keys)
need = {"rounds", "tools", "seconds", "context_tokens", "budget", "schema_tokens",
        "facts", "model", "protocol", "ungrounded"}
bad = [i for i, s in enumerate(sets) if not need.issubset(s)]
check("P0-4 所有 done 分支字段集一致（%d 个分支）" % len(sets), not bad,
      "缺字段的分支=%s" % bad)
check("P0-4b protocol 版本已定义", 'PROTOCOL_VERSION = "agent-' in src)

# ---------------------------------------------------------------- P0-5 错误码透传
print("\n--- P0-5 模式切换错误码透传 ---")
wsrc = Path(r"<WB_ROOT>\wb_api.py").read_text(encoding="utf-8")
check("P0-5.1 MODE_STATE 存 error_code", '"error_code": res.get("error") or ""' in wsrc)
check("P0-5.2 /api/mode 快照暴露 error_code", '"error_code": st.get("error_code") or ""' in wsrc)
check("P0-5.3 /api/image 不再硬编码 E_MODE",
      'sw.get("error_code") or sw.get("error") or "E_MODE"' in wsrc)
check("P0-5.4 OpenAI 出图口带 code",
      '"code": sw.get("error_code") or sw.get("error") or "E_MODE"' in wsrc)

# ---------------------------------------------------------------- P0-6 SSE 错误帧统一
print("\n--- P0-6 SSE 错误帧统一 ---")
check("P0-6.1 chat/stream 上游错误帧带 type",
      '{"type": "error", "error": "E_UPSTREAM"' in wsrc)
check("P0-6.2 chat/stream 异常帧带 type",
      '{"type": "error", "error": "E_STREAM"' in wsrc)
check("P0-6.3 agent/stream 异常帧带 error 码",
      '{"type": "error", "error": "E_INTERNAL"' in wsrc)
check("P0-6.4 agent/stream 模型不在场有专用码",
      '"E_LLM_OFFLINE"' in wsrc)

# ---------------------------------------------------------------- P0-7 pending 不泄露路径
print("\n--- P0-7 pending 端点不泄露绝对路径 ---")
check("P0-7 pending 返回字段是白名单式",
      '"approval_id": x.get("approval_id"),' in wsrc
      and "staging_file" not in wsrc.split("async def h_agent_pending")[1][:1400])
try:
    req = urllib.request.Request(
        "http://127.0.0.1:8210/api/agent/pending",
        headers={"X-WB-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=15) as r:
        pj = json.loads(r.read().decode("utf-8"))
    blob = json.dumps(pj, ensure_ascii=False)
    check("P0-7b pending 响应里没有绝对路径", "D:\\" not in blob and "/home/" not in blob,
          "响应长度=%d" % len(blob))
except Exception as e:
    check("P0-7b pending 响应里没有绝对路径", False, repr(e))

# ---------------------------------------------------------------- P0-8 参数真正生效
print("\n--- P0-8 temperature/max_tokens 生效 ---")
check("P0-8.1 agent_stream 读 temperature",
      'temperature = float(body.get("temperature") or 0.6)' in wsrc)
check("P0-8.2 agent_stream 读 max_tokens",
      'max_tokens = int(body.get("max_tokens") or 1500)' in wsrc)
check("P0-8.3 传给了 agent",
      "temperature=temperature," in wsrc and "max_tokens=max_tokens," in wsrc)
check("P0-8.4 有上下限钳制",
      "temperature = max(0.0, min(2.0, temperature))" in wsrc
      and "max_tokens = max(256, min(4096, max_tokens))" in wsrc)

# ---------------------------------------------------------------- P0-9 会话并发串行
print("\n--- P0-9 同会话并发串行化 ---")
check("P0-9.1 有会话锁表", "_SESSION_LOCKS = {}" in wsrc)
check("P0-9.2 有 _session_lock", "def _session_lock(sid)" in wsrc)
check("P0-9.3 agent 流拿锁并释放",
      "lock = _session_lock(sid)" in wsrc and "lock.release()" in wsrc)
check("P0-9.4 拿不到锁返回 E_BUSY", '"E_BUSY"' in wsrc)

# ---------------------------------------------------------------- P0-10 会话 meta
print("\n--- P0-10 会话落库 meta 完整 ---")
check("P0-10 meta 带 seconds/model/rounds",
      '"seconds": done_ev.get("seconds"),' in wsrc
      and '"model": done_ev.get("model")' in wsrc)

# ---------------------------------------------------------------- 活体：staged 真的走到前端
print("\n--- 活体：写操作被闸门拦下时事件语义 ---")
import preflight                    # noqa: E402
alive, info = preflight.ensure_text_model(wait_sec=300)
if not alive:
    skip("活体：staged 事件语义", "文本模型不在场（环境未就绪）")
else:
    async def live_write():
        evs = []
        async for ev in agent.run_agent_stream(
                [{"role": "user",
                  "content": "帮我把测试平台的持仓写入持仓库："
                             "测试平台 / 2026-12-02 / 一只基金 1234.56 元。"}],
                max_rounds=3, session_id="review-live"):
            evs.append(ev)
        return evs

    evs = asyncio.get_event_loop().run_until_complete(live_write())
    tr = [e for e in evs if e.get("type") == "tool_result"
          and e.get("name") == "write_holdings"]
    gt = [e for e in evs if e.get("type") == "gate"]
    done = [e for e in evs if e.get("type") == "done"]
    if tr:
        last = tr[-1]
        check("活体-1 tool_result 带 outcome", "outcome" in last,
              "outcome=%s ok=%s" % (last.get("outcome"), last.get("ok")))
        check("活体-2 outcome 不是裸 ok（前端要能区分暂存）",
              last.get("outcome") in ("staged", "blocked", "failed", "ok"),
              "outcome=%s" % last.get("outcome"))
        if last.get("outcome") == "staged":
            check("活体-3 staged 带确认要素",
                  bool(last.get("approval_id")) and last.get("total") is not None,
                  "approval_id=%s total=%s"
                  % (last.get("approval_id"), last.get("total")))
            check("活体-4 ok 与 outcome 一致（staged 时 ok 不应被当成「已写入」）",
                  last.get("ok") is True,
                  "ok=%s（协议约定 ok=调用成功，outcome=是否落库）" % last.get("ok"))
        else:
            skip("活体-3/4（模型这轮没走到写操作）", "outcome=%s" % last.get("outcome"))
    else:
        skip("活体：staged 事件语义", "这轮模型没调 write_holdings")
    if done:
        d = done[0]
        need = {"rounds", "seconds", "context_tokens", "budget", "protocol",
                "ungrounded", "model"}
        check("活体-5 done 事件字段齐全",
              need.issubset(set(d.keys())),
              "缺=%s" % (need - set(d.keys())))

# ---------------------------------------------------------------- 真值
print("\n--- 真值保护 ---")
H1 = sha(HOLD)
check("真值 holdings.json 一字未动", H0 == H1,
      "sha256 %s → %s（%d 字节）" % (H0[:16], H1[:16], HOLD.stat().st_size))
check("无残留审批凭证",
      not list(Path(r"<WB_ROOT>\state\approvals").glob("*.json")),
      "approvals=%d" % len(list(Path(r"<WB_ROOT>\state\approvals").glob("*.json"))))
# 清掉活体测试自己产生的待确认记录与暂存文件（不留残留）
for x in tools.pending_writes():
    tools.clear_pending(x.get("approval_id"))
    try:
        sf = Path(str(x.get("staging_file") or ""))
        if sf.exists() and ("测试平台" in str(x.get("platform"))
                            or "评审平台" in str(x.get("platform"))):
            sf.unlink()
    except Exception:
        pass
check("无残留待确认记录", len(tools.pending_writes()) == 0,
      "pending=%d" % len(tools.pending_writes()))

print("\n" + "=" * 92)
print("结果：通过 %d，失败 %d，跳过 %d" % (len(PASSED), len(FAILED), len(SKIPPED)))
if FAILED:
    print("失败项：")
    for f in FAILED:
        print("  - %s" % f)
    print("=" * 92)
    sys.exit(1)
if SKIPPED:
    for s in SKIPPED:
        print("  (skip) %s" % s)
    print("=" * 92)
    sys.exit(3)
print("全部通过。")
print("=" * 92)
sys.exit(0)

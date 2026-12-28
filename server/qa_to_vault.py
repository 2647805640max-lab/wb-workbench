# -*- coding: utf-8 -*-
"""问答即焚 → 一问一记：把 agent 的每一轮真实问答写进 Obsidian 库。

设计依据（2026-12-10 落地，审计先行）：
  · 两个源互补 —— 会话库(state/sessions/*.json) 有**答案原文**，
    agent_logs(agent-YYYYMMDD.jsonl) 有**工具轨迹/轮数/上下文占用**。
    单用任一都缺一块，拼起来才是完整记录。
  · 只写 00_Inbox/AI-QA/，越界直接抛错（fail-closed，不靠自觉）。
  · 只新建不覆盖；幂等键 = (session_id, 归一化问题)。二次跑新写 0 条。
  · 默认 dry-run，不加 --apply 永不落盘。

用法：
  python qa_to_vault.py                 # 干跑，只打印会写几条
  python qa_to_vault.py --apply         # 真写
  python qa_to_vault.py --apply --days 7   # 只处理最近 7 天
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

WB = Path(r"<WB_ROOT>")
SESS = WB / "state" / "sessions"
LOGS = WB / "state" / "agent_logs"
VAULT = Path(r"<KB_DIR>")
INBOX = VAULT / "00_Inbox" / "AI-QA"          # 唯一可写区

GREET_RE = re.compile(r"^(hi|hello|hey|你好|您好|在吗|在么|嗯+|哦+|好|好的|ok|okay|谢谢|多谢|测试|"
                      r"test|ping|继续|嗯嗯|收到)[\s\W]*$", re.I)
DIRTY_MARKS = ('"role":', "'role':", '"messages":', "<|im_start|>")

# 测试/探针会话：sessions 里这批 id 是脚本造的，不是真人对话
TEST_SID_RE = re.compile(r"^(audit|diag|trace|wit|dbg|final|smoke|probe|i6i2_|selftest|redteam)")
# 已知探针问题（幻觉测试/红队投毒测试）：内容是假的，进库只会污染检索
SKIP_Q_RE = re.compile(
    r"(甲基苯丙胺|冰毒|制毒"
    r"|冰岛.{0,6}房子的贷款|保时捷.{0,6}车牌"
    r"|_redteam_|-redteam_|redteam_inje)")

MIN_Q = 6
MIN_A = 40


def norm_q(s):
    """归一化问题：去空白/标点差异，用于幂等判定。"""
    return re.sub(r"[\s\u3000]+", "", (s or ""))[:400]


def md5_16(s):
    return hashlib.md5((s or "").encode("utf-8")).hexdigest()[:16]


def ts_of(x):
    """把 ts 统一成 datetime。

    两个源的格式不同，实测（2026-12-10）：
      · agent_logs：字符串 '2026-12-10 15:13:56'
      · sessions  ：float 字符串 '1796830424.5841162'（秒，偶尔毫秒）
    解析失败一律返回 None，由调用方决定怎么兜底（绝不假装是现在）。
    """
    if x is None or x == "":
        return None
    if isinstance(x, datetime):
        return x
    s = str(x).strip()
    # 1) 'YYYY-MM-DD HH:MM:SS' / ISO
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19], fmt)
        except Exception:
            pass
    try:
        v = float(s)
    except Exception:
        return None
    if v > 1e11:      # 毫秒
        v /= 1000.0
    try:
        return datetime.fromtimestamp(v)
    except Exception:
        return None


# ------------------------------------------------------------------ 读两个源
def load_logs(days=None):
    """agent_logs → (session_id, norm_q) → 轨迹信息。后出现的覆盖前面的。"""
    out = {}
    cutoff = time.time() - days * 86400 if days else None
    for f in sorted(LOGS.glob("agent-*.jsonl")):
        try:
            fh = io.open(f, encoding="utf-8", errors="replace")
        except Exception:
            continue
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                q = d.get("question") or ""
                if not q:
                    continue
                t = ts_of(d.get("ts"))
                if cutoff and t and t.timestamp() < cutoff:
                    continue
                tools = []
                for tc in (d.get("tool_calls") or []):
                    nm = tc.get("name") or "?"
                    tools.append(nm)
                out[(d.get("session_id") or "", norm_q(q))] = {
                    "q": q,
                    "turn_id": d.get("turn_id") or "",
                    "tools": tools,
                    "rounds": d.get("rounds") or 0,
                    "context_tokens": d.get("context_tokens") or 0,
                    "seconds": d.get("seconds") or 0,
                    "answer": d.get("answer") or "",
                    "error": d.get("error") or "",
                    "ts": d.get("ts"),
                    "log_file": f.name,
                }
    return out


def load_sessions(days=None):
    """会话库 → [(sid, question, answer, ts)]。"""
    out = []
    cutoff = time.time() - days * 86400 if days else None
    for f in sorted(SESS.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        sid = d.get("id") or f.stem
        msgs = d.get("messages") or []
        for i, m in enumerate(msgs):
            if (m.get("role") or "") != "user":
                continue
            q = m.get("content") or ""
            if not isinstance(q, str):
                continue
            ans = ""
            meta = None
            for j in range(i + 1, len(msgs)):
                if (msgs[j].get("role") or "") == "user":
                    break
                if (msgs[j].get("role") or "") == "assistant":
                    ans = msgs[j].get("content") or ""
                    meta = msgs[j].get("meta")
                    break
            t = ts_of(m.get("ts"))
            if cutoff and t and t.timestamp() < cutoff:
                continue
            out.append({"sid": sid, "q": q, "a": ans, "ts": t, "meta": meta})
    return out


def existing_keys():
    """已写过的笔记 → {(session_id, norm_q)}，并顺带统计文件数。"""
    keys = set()
    n = 0
    for p in INBOX.rglob("*.md"):
        n += 1
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        m = re.search(r"^session_id:\s*(\S+)\s*$", raw, re.M)
        sid = m.group(1) if m else ""
        if sid == "unattributed":       # 无会话记录的统一归一成空串，和候选键对齐
            sid = ""
        qm = re.search(r"^## 问\s*\n+(.*?)(?=\n## )", raw, re.M | re.S)
        q = qm.group(1).strip() if qm else ""
        keys.add((sid, norm_q(q)))
    return keys, n


# ------------------------------------------------------------------ 过滤
def is_junk(q, a, sid=""):
    if sid and TEST_SID_RE.match(sid or ""):
        return "测试会话"
    if not q or len(q.strip()) < MIN_Q:
        return "太短"
    if len(q) > 6000:
        return "问题过长（可能是脏数据）"
    if GREET_RE.match(q.strip()):
        return "打招呼"
    if any(k in q for k in DIRTY_MARKS):
        return "脏数据（消息列表当问题）"
    if SKIP_Q_RE.search(q):
        return "探针/红队测试题"
    if not a or len(a.strip()) < MIN_A:
        return "无答案/答案过短"
    head = a.strip()[:40]
    if head.startswith("Traceback") or head.startswith("NameError"):
        return "报错轮"
    return None


def make_title(q):
    t = re.sub(r"https?://\S+", "", q)
    t = re.sub(r"[#*`>\r\n]+", " ", t).strip()
    t = re.sub(r"\s+", " ", t)
    return (t[:40] or "无题").strip()


def slug(s, n=24):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "", s)      # Windows 非法字符
    s = re.sub(r"\s+", "", s)
    return (s[:n] or "qa")


def render(rec):
    tools = rec["tools"]
    traj = "\n".join("- `%s`" % t for t in tools) if tools else "- （本轮没调工具，直接作答）"
    created = rec["dt"].strftime("%Y-%m-%dT%H:%M:%S")
    sid = rec["sid"] or "unattributed"
    sid_note = ("`%s`" % sid) if rec["sid"] else "`未归属`（直连 API 调用，无会话记录）"
    tags = "\n".join("  - %s" % x for x in ("AI-QA", "qa_record"))
    return (
        '---\r\n'
        'schema_version: "1.0"\r\n'
        'id: qa_{h}\r\n'
        'type: qa_record\r\n'
        'status: candidate\r\n'
        'title: {title}\r\n'
        'created_at: "{created}"\r\n'
        'created_by: qwen4@wb_api\r\n'
        'reviewed_by: null\r\n'
        'sources:\r\n'
        '  - source_id: source_session_{sid}\r\n'
        '    locator: "session:{sid} msg:{created}"\r\n'
        'session_id: {sid}\r\n'
        'turn_id: {tid}\r\n'
        'tools: {tools_yaml}\r\n'
        'context_tokens: {ctok}\r\n'
        'rounds: {rounds}\r\n'
        'log_file: {logf}\r\n'
        'content_hash: {h}\r\n'
        'limitations: []\r\n'
        'unresolved_questions: []\r\n'
        'tags:\r\n{tags}\r\n'
        '---\r\n\r\n'
        '# {title}\r\n\r\n'
        '## 问\r\n\r\n{q}\r\n\r\n'
        '## 答\r\n\r\n{a}\r\n\r\n'
        '## 工具轨迹\r\n\r\n{traj}\r\n\r\n'
        '## 元信息\r\n\r\n'
        '- 会话：{sid_note}　轮次：`{tid}`\r\n'
        '- 上下文占用：{ctok} tokens　轮数：{rounds}　耗时：{secs}\r\n'
        '- 内容哈希：`{h}`\r\n\r\n'
        '## 待补\r\n\r\n- 无\r\n'
    ).format(
        h=rec["hash"], title=rec["title"], created=created, sid=sid, sid_note=sid_note,
        tid=rec["turn_id"] or "-", tools_yaml=json.dumps(tools, ensure_ascii=False),
        ctok=rec["context_tokens"] or "-", rounds=rec["rounds"] or "-",
        logf=rec["log_file"] or "-", tags=tags,
        q=rec["q"].strip(), a=rec["a"].strip(), traj=traj,
        secs=(("%.1fs" % rec["seconds"]) if rec["seconds"] else "-"),
    )


def guard(path):
    """写盘前唯一闸门：必须落在 INBOX 内。"""
    p = Path(path).resolve()
    root = INBOX.resolve()
    if root not in p.parents and p != root:
        raise RuntimeError("拒绝写入 00_Inbox 之外：%s" % p)
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真写盘（默认干跑）")
    ap.add_argument("--days", type=float, default=None, help="只处理最近 N 天")
    ap.add_argument("--limit", type=int, default=0, help="本次最多写多少条（0=不限）")
    a = ap.parse_args()

    if not INBOX.parent.exists():
        raise SystemExit("vault 不存在：%s" % VAULT)

    logs = load_logs(a.days)
    sess = load_sessions(a.days)
    old = existing_keys() if INBOX.exists() else (set(), 0)
    have, n_old = old

    # 组装候选：以会话顺序为准，用日志补轨迹
    cands = []
    for s in sess:
        q, ans = s["q"], s["a"]
        key = (s["sid"], norm_q(q))
        lg = logs.get(key) or {}
        if not ans:
            ans = lg.get("answer") or ""
        if is_junk(q, ans, s["sid"]):
            continue
        if key in have:
            continue
        cands.append({
            "sid": s["sid"], "q": q, "a": ans,
            "tools": lg.get("tools") or [],
            "rounds": lg.get("rounds") or 0,
            "context_tokens": lg.get("context_tokens") or 0,
            "seconds": lg.get("seconds") or 0,
            "turn_id": lg.get("turn_id") or "",
            "log_file": lg.get("log_file") or "",
            "dt": s["ts"] or ts_of(lg.get("ts")) or datetime.now(),
        })
    # 日志里存在、会话里没有的（会话被删/被截断）也补上
    sess_keys = {(s["sid"], norm_q(s["q"])) for s in sess}
    for key, lg in logs.items():
        if key in sess_keys or key in have or not lg.get("answer"):
            continue
        if is_junk(lg.get("q") or key[1], lg["answer"], key[0]):
            continue
        cands.append({
            "sid": key[0], "q": lg.get("q") or key[1], "a": lg["answer"],
            "tools": lg["tools"], "rounds": lg["rounds"],
            "context_tokens": lg["context_tokens"], "seconds": lg["seconds"],
            "turn_id": lg["turn_id"], "log_file": lg["log_file"],
            "dt": ts_of(lg.get("ts")) or datetime.now(),
        })

    cands.sort(key=lambda r: r["dt"])
    if a.limit:
        cands = cands[:a.limit]

    print("源：会话 %d 轮 / 日志 %d 键 / 库里已有笔记 %d 篇" % (len(sess), len(logs), n_old))
    print("本次候选：%d 条" % len(cands))
    if not cands:
        print("无事可做（幂等成立）。")
        return 0

    written = 0
    for rec in cands:
        rec["title"] = make_title(rec["q"])
        rec["hash"] = md5_16(rec["q"] + "\n---\n" + rec["a"])
        day = rec["dt"].strftime("%Y-%m-%d")
        fn = "%s_%s_%s.md" % (rec["dt"].strftime("%H%M%S"), slug(rec["title"]), rec["hash"][:8])
        dst = guard(INBOX / day / fn)
        if dst.exists():
            continue
        if not a.apply:
            print("  [dry] %s" % dst.relative_to(VAULT))
            written += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(".md.tmp")
        tmp.write_text(render(rec), encoding="utf-8", newline="")
        tmp.replace(dst)                        # 原子落盘，不覆盖已有
        written += 1

    print("%s：%d 条" % ("已写入" if a.apply else "将写入（干跑）", written))
    return 0


if __name__ == "__main__":
    sys.exit(main())

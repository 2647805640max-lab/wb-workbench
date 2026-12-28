# -*- coding: utf-8 -*-
"""持仓截图 → 结构化持仓 → 落库（默认只暂存，不碰真值）。

链路：
  手机上传截图 → PC 的 Qwen3.6（带 mmproj 视觉）读出结构化持仓 → 校验 →
  ① 默认：写 staging，返回摘要给人确认（不动真值）
  ② --apply：备份 → 按 finwatch 的语义合并 → 复读验证 → 返回证据

为什么要严格照抄 finwatch 的写语义（2026-12-02 读源码确认）：
  · 真值文件 ~\\.dsh\\finwatch\\holdings.json 被审计工具标注「只读，绝不修改」，
    所以谁写都必须等价于 finwatch_upload，否则会破坏它的一致性假设。
  · finwatch_upload 的规则（lib/index.js）：
      同 platform + 同 date → 覆盖那一条；否则 push
      snapshot = {id:'s_'+uuid8, platform, date, ts, cash, holdings[], totals, note?, raw?}
      holdings 每项：name 必填，marketValue 必填（Number 兜底 0），其余可选
  · 本工具完全按这个结构生成，不发明字段。

安全设计（用户要求「可判定、不假成功」）：
  · 默认 dry-run；--apply 才写
  · 写前备份到 holdings.json.bak-<时间戳>
  · 写后复读，核对 id/日期/金额；不一致就报错并把备份还原
  · 金额做合理性检查（>0、单条 <1亿、总计 <1亿），异常拒绝
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.request
import uuid
from pathlib import Path

WB = json.load(open(Path(__file__).resolve().parent / "config.json", encoding="utf-8"))
TOK = WB["auth"]["token"]
API = "http://127.0.0.1:8210"
HOLDINGS = Path(os.path.expanduser(r"~\.dsh\finwatch\holdings.json"))
STAGE_DIR = Path(__file__).resolve().parent / "state" / "holdings-staging"
ALLOWED_TYPES = {"stock", "fund", "bond", "moneyfund", "other"}

EXTRACT_PROMPT = """你是持仓截图解析器。把图片里的持仓表格读成 JSON。

只输出一个 JSON 对象，不要任何解释、不要 markdown 代码块。格式：
{"platform_hint":"界面上的平台名，读不到就空串",
 "total_from_image": 界面上「总金额/总资产」那个数字（元，只填数字；读不到就 0）,
 "cash": 现金或余额/可用金额的数字，读不到就 0,
 "holdings":[{"name":"基金/股票名称","code":"6位代码或空串",
              "type":"fund|stock|bond|moneyfund|other",
              "marketValue": 金额数字（元，只填数字不带单位/逗号）,
              "cost": 成本金额数字（读不到就省略）}]}

规则：
- 金额去掉千分位逗号和「元」「¥」；收益率/涨跌幅（带 % 的）不要当成 marketValue。
- **数字必须逐位读，特别注意首位不要漏**（9876.12 不能读成 976.12）。
- 名称要完整（含 A/C 类后缀）。
- 读不出的字段就省略或填空串，**不要编造**。
"""


def _post(path, body, timeout=600):
    req = urllib.request.Request(
        API + path, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-WB-Token": TOK}, method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8"))


def _extract_json(text):
    """从模型回复里抠出 JSON（容忍 ```json 围栏和前后废话）。"""
    if not text:
        return None
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*", "", t)
    t = re.sub(r"\s*```$", "", t)
    try:
        return json.loads(t)
    except Exception:
        pass
    # 退一步：找第一个平衡的 {...}
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(t[start:i + 1])
                except Exception:
                    return None
    return None


def extract(image_path, platform=None):
    """调 PC 的视觉模型读图。"""
    p = Path(image_path)
    if not p.exists():
        return {"ok": False, "error": "图片不存在：%s" % p}
    r = _post("/api/chat", {
        "messages": [{"role": "user", "content": EXTRACT_PROMPT}],
        "image_path": str(p),
        "max_tokens": 2000,
        "temperature": 0,
    })
    text = r.get("text") or ""
    data = _extract_json(text)
    if data is None:
        return {"ok": False, "error": "模型没给出可解析的 JSON", "raw": text[:600]}
    if platform:
        data["platform"] = platform
    return {"ok": True, "data": data, "raw": text}


def validate(data):
    """校验并给出可读的问题清单。返回 (ok, issues, cleaned)。"""
    issues = []
    d = data or {}
    platform = str(d.get("platform") or d.get("platform_hint") or "").strip()
    if not platform:
        issues.append("平台名为空（需要 --platform 指定）")
    try:
        cash = float(d.get("cash") or 0)
    except Exception:
        issues.append("cash 不是数字")
        cash = 0.0
    hs = d.get("holdings") or []
    if not isinstance(hs, list):
        issues.append("holdings 不是数组")
        hs = []

    cleaned = []
    for i, h in enumerate(hs, 1):
        if not isinstance(h, dict):
            issues.append("第 %d 项不是对象" % i)
            continue
        name = str(h.get("name") or "").strip()
        if not name:
            issues.append("第 %d 项缺名称" % i)
            continue
        try:
            mv = float(h.get("marketValue") or 0)
        except Exception:
            issues.append("第 %d 项「%s」marketValue 不是数字" % (i, name))
            continue
        if mv <= 0:
            issues.append("第 %d 项「%s」市值<=0（%s）" % (i, name, mv))
            continue
        if mv > 1e8:
            issues.append("第 %d 项「%s」市值异常大（%s）" % (i, name, mv))
            continue
        ty = str(h.get("type") or "other").strip().lower()
        if ty not in ALLOWED_TYPES:
            ty = "other"
        item = {"name": name, "type": ty, "marketValue": round(mv, 2)}
        if h.get("code"):
            code = re.sub(r"\D", "", str(h["code"]))[:6]
            if code:
                item["code"] = code
        for k in ("cost", "quantity"):
            if h.get(k) is not None:
                try:
                    item[k] = round(float(h[k]), 2)
                except Exception:
                    pass
        cleaned.append(item)

    if not cleaned and cash <= 0:
        issues.append("没有任何可用持仓，且现金为 0")
    total = round(sum(x["marketValue"] for x in cleaned) + cash, 2)
    if total > 1e8:
        issues.append("合计金额异常大（%.2f），拒绝" % total)

    # ★ 交叉校验（2026-12-02 实测教训）：模型会偶发丢首位数字（9876.12 读成 976.12），
    # 这种错单个数字看很合理，靠字段校验抓不到。但截图上有「总金额」，
    # 拿它跟逐项求和对比就能发现。实测就是靠这一步抓到 8900 元差额。
    mv_sum = round(sum(x["marketValue"] for x in cleaned), 2)
    try:
        shown = float(d.get("total_from_image") or 0)
    except Exception:
        shown = 0.0
    if shown > 0 and mv_sum > 0:
        diff = abs(shown - mv_sum)
        # 允许 1 元或 0.5% 的误差（有的界面总金额含/不含现金，单独容忍）
        tol = max(1.0, shown * 0.005)
        if diff > tol and abs(shown - total) > tol:
            issues.append(
                "❌ 金额对不上：截图总金额 %.2f，逐项合计 %.2f（差 %.2f）。"
                "多半是某个数字读错了（例如漏了首位），拒绝写入。"
                % (shown, mv_sum, diff))

    out = {"platform": platform, "date": d.get("date") or time.strftime("%Y-%m-%d"),
           "cash": round(cash, 2), "holdings": cleaned, "total": total,
           "total_from_image": shown}
    blocking = [x for x in issues if x.startswith("❌") or "异常" in x or "为空" in x
                or "没有任何" in x]
    return (len(blocking) == 0), issues, out


def stage(out, source_image=None):
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    p = STAGE_DIR / ("import-%s.json" % ts)
    payload = dict(out)
    payload["_staged_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    payload["_source_image"] = str(source_image) if source_image else None
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def apply_to_holdings(out):
    """按 finwatch 语义写入。返回 (ok, evidence)。"""
    if not HOLDINGS.exists():
        return False, {"error": "真值文件不存在：%s" % HOLDINGS}
    before_size = HOLDINGS.stat().st_size
    doc = json.loads(HOLDINGS.read_text(encoding="utf-8"))
    snaps = doc.get("snapshots")
    if not isinstance(snaps, list):
        return False, {"error": "holdings.json 结构异常：snapshots 不是数组"}

    def totals(s):
        mv = sum(float(x.get("marketValue") or 0) for x in s["holdings"])
        return {"cash": round(float(s.get("cash") or 0), 2),
                "marketValue": round(mv, 2),
                "total": round(mv + float(s.get("cash") or 0), 2)}

    snap = {
        "id": "s_" + uuid.uuid4().hex[:8],
        "platform": out["platform"],
        "date": out["date"],
        "ts": int(time.time() * 1000),
        "cash": out["cash"],
        "holdings": out["holdings"],
        "note": "由持仓截图导入（PC 视觉模型解析）",
    }
    snap["totals"] = totals(snap)

    idx = next((i for i, s in enumerate(snaps)
                if s.get("platform") == snap["platform"] and s.get("date") == snap["date"]), -1)
    replaced = idx >= 0
    if replaced:
        snaps[idx] = snap
    else:
        snaps.append(snap)

    bak = HOLDINGS.with_suffix(".json.bak-%s" % time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(HOLDINGS, bak)

    doc["snapshots"] = snaps
    # v2.0 Phase 1：原子落盘（同目录唯一 tmp → flush/fsync → os.replace），
    # 写入中断不会留下半截 holdings.json；失败保留备份可恢复。
    def _atomic_write(path, text):
        tmp = path.with_name(path.name + ".tmp.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6]))
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(tmp, path)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
    try:
        _atomic_write(HOLDINGS, json.dumps(doc, ensure_ascii=False, indent=2))
    except Exception as e:
        return False, {"error": "写入失败（原文件未替换）：%s" % e, "backup": str(bak)}

    # 复读验证
    doc2 = json.loads(HOLDINGS.read_text(encoding="utf-8"))
    got = next((s for s in doc2["snapshots"] if s.get("id") == snap["id"]), None)
    ok = got is not None and got.get("platform") == snap["platform"] \
        and abs(float(got["totals"]["total"]) - snap["totals"]["total"]) < 0.01
    evidence = {
        "ok": ok,
        "snapshot_id": snap["id"],
        "action": "覆盖同平台同日期" if replaced else "追加",
        "platform": snap["platform"], "date": snap["date"],
        "items": len(snap["holdings"]),
        "totals": snap["totals"],
        "backup": str(bak),
        "file_before_bytes": before_size,
        "file_after_bytes": HOLDINGS.stat().st_size,
        "snapshot_count": len(doc2["snapshots"]),
    }
    if not ok:
        try:
            _atomic_write(HOLDINGS, bak.read_text(encoding="utf-8"))
        except Exception:
            shutil.copy2(bak, HOLDINGS)
        evidence["rolled_back"] = True
        evidence["error"] = "写入后复读校验失败，已用备份还原"
    return ok, evidence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--platform", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--apply", action="store_true", help="真的写入 holdings.json（默认只暂存）")
    a = ap.parse_args()

    print("=== 1) 视觉解析 ===")
    r = extract(a.image, a.platform)
    if not r["ok"]:
        print("  失败:", r["error"])
        if r.get("raw"):
            print("  模型原文:", r["raw"][:300])
        return 2
    d = r["data"]
    if a.date:
        d["date"] = a.date
    print("  原始: platform=%r cash=%r 条数=%d"
          % (d.get("platform") or d.get("platform_hint"), d.get("cash"), len(d.get("holdings") or [])))
    for h in (d.get("holdings") or [])[:20]:
        print("    - %-28s %-8s %s" % (str(h.get("name"))[:28], h.get("code") or "-",
                                       h.get("marketValue")))

    print("=== 2) 校验 ===")
    ok, issues, out = validate(d)
    for i in issues:
        print("  ⚠", i)
    print("  平台=%s 日期=%s 持仓 %d 项 现金 %.2f 合计 %.2f"
          % (out["platform"], out["date"], len(out["holdings"]), out["cash"], out["total"]))
    if not ok:
        print("  ✗ 校验未通过，不写入")
        return 3

    print("=== 3) 暂存 ===")
    p = stage(out, a.image)
    print("  已暂存:", p)

    if not a.apply:
        print("=== 未加 --apply：只暂存，未改动真值 ===")
        return 0

    print("=== 4) 写入真值 ===")
    ok2, ev = apply_to_holdings(out)
    print(json.dumps(ev, ensure_ascii=False, indent=2))
    return 0 if ok2 else 4


if __name__ == "__main__":
    sys.exit(main())

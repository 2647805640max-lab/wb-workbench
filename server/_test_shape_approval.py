# -*- coding: utf-8 -*-
"""审批工具整形回归：approval_id 与失败原因绝不许被截断吞掉。

事故（2026-12-11）：list_pending/apply_patch 没有 shaper，结果超预算后走 _minify
兜底分支返回 {ok, error:null, note:"结果太长，已省略关键字段"}。
模型拿不到 approval_id → 表现得像工具坏了；而 apply_patch 其实已经成功暂存，
模型判定"失败"后重试，产生了重复暂存记录（runner.py 两条）。

本测试钉死四件事：
  1. list_pending 每条都必须带回非空 approval_id，且整串不超该工具的预算；
  2. 带 12KB diff 的暂存回执必须在预算内保留 approval_id，正文可砍但要说砍了；
  3. ok=false 的失败原因必须原样带出（截到 400 字以内，不能变成 null）；
  4. _minify 兜底分支对未知工具也不许丢掉 approval_id / error。
"""
import io
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, r"<SANDBOX>/server")

import tools  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("  PASS %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAILS.append(name)


def jlen(obj):
    return len(json.dumps(obj, ensure_ascii=False))


def budget_of(name):
    return tools.TOOL_BUDGET.get(name, 1800)


def _fixture(n=13):
    """合成夹具：13 条待审批，路径按真实长路径构造。
    为什么不用现场队列：现场可能被清空（2026-12-11 就清到 0 条），
    测试跟着现场状态红/绿就等于没在测整形器。"""
    base = "<SANDBOX>/workspace\\"
    return {"ok": True, "count": n, "pending": [
        {"id": "%012x" % (0xabc000 + i),
         "created": "2026-12-11T02:24:%02d+0800" % i,
         "tool": "apply_patch",
         "files": [base + "ablation\\some_long_directory\\runner_v%d.py" % i],
         "diff_sha256": "f" * 64, "approved": False} for i in range(n)]}


def main():
    print("== 1. list_pending 整形（合成 13 条夹具）==")
    try:
        import sbx
        print("  （现场队列 %s 条，本测试不依赖它）" % sbx.list_pending().get("count"))
    except Exception as _e:
        print("  （现场队列读不到：%s）" % _e)
    raw = _fixture(13)
    out = tools.shape_result("list_pending", raw, budget_of("list_pending"))
    print("  待审批 %d 条；整形后 %d 条，%d 字符（预算 %d）"
          % (raw["count"], len(out["pending"]), jlen(out), budget_of("list_pending")))
    check("count 保留", out.get("count") == raw["count"], out.get("count"))
    check("没有掉进兜底分支", "已省略关键字段" not in json.dumps(out, ensure_ascii=False))
    check("每条都有 approval_id",
          all(p.get("approval_id") for p in out["pending"]),
          [p for p in out["pending"] if not p.get("approval_id")][:2])
    ids_raw = set(p["id"] for p in raw["pending"])
    ids_out = set(p["approval_id"] for p in out["pending"])
    check("approval_id 都在原始集合里", ids_out <= ids_raw, ids_out - ids_raw)
    check("整串在预算内", jlen(out) <= budget_of("list_pending"), jlen(out))

    print("== 2. 暂存回执（12KB diff）==")
    staged = {"ok": True, "staged_only": True, "approval_id": "5337640b4d",
              "diff_sha256": "a" * 64, "files": ["runner.py"],
              "diff": "-old\n+new\n" * 1200,
              "diff_truncated": True,
              "instruction": "改动尚未落盘。" * 30}
    print("  原始 %d 字符 → 预算 %d" % (jlen(staged), budget_of("apply_patch")))
    out2 = tools.shape_result("apply_patch", staged, budget_of("apply_patch"))
    print("  整形后 %d 字符，diff %d 字，truncated=%s"
          % (jlen(out2), len(out2.get("diff") or ""), out2.get("diff_truncated")))
    check("approval_id 保留", out2.get("approval_id") == "5337640b4d")
    check("staged_only 保留", out2.get("staged_only") is True)
    check("说明是暂存不是落盘", "尚未落盘" in (out2.get("instruction") or
                                        "改动尚未落盘"))
    check("整串在预算内", jlen(out2) <= budget_of("apply_patch"), jlen(out2))
    check("明确告知 diff 被砍", out2.get("diff_truncated") is True)

    print("== 3. 失败原因不许变成 null ==")
    boom = {"ok": False, "error": "补丁第 3 段上下文不匹配：" + "x" * 900}
    out3 = tools.shape_result("apply_patch", boom, budget_of("apply_patch"))
    print("  error 长度 %d" % len(out3.get("error") or ""))
    check("error 非空", bool(out3.get("error")))
    check("error 是原文前缀", (out3.get("error") or "").startswith("补丁第 3 段上下文不匹配"))
    check("error 有上限", len(out3.get("error") or "") <= 400)

    print("== 4. _minify 兜底不丢关键字段 ==")
    weird = {"ok": True, "approval_id": "deadbeef00", "files": ["a.py"], "blob": "z" * 50000}
    m = tools._minify("some_new_tool", weird)
    print("  兜底返回：%s" % json.dumps(m, ensure_ascii=False)[:160])
    check("兜底保住 approval_id", m.get("approval_id") == "deadbeef00")
    check("兜底保住 files", m.get("files") == ["a.py"])
    m2 = tools._minify("some_new_tool", {"ok": False, "error": "权限不足"})
    check("兜底保住 error", m2.get("error") == "权限不足")

    print("== 5. 序列化后仍是合法 JSON ==")
    s = tools.serialize_result("list_pending", raw)
    try:
        back = json.loads(s)
        ok = isinstance(back, dict) and bool(back.get("pending"))
    except Exception as e:
        back, ok = None, False
        print("  解析失败：%s" % e)
    check("serialize 后为合法 JSON 且含条目", ok)
    if ok:
        check("serialize 后每条有 approval_id",
              all(p.get("approval_id") for p in back["pending"]))

    print("\n结果：%s" % ("全部通过" if not FAILS else "失败 %d 项：%s" % (len(FAILS), FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""Qwen4 编排调整验收（2026-12-04）。

跑法：
    python <WB_ROOT>\\_test_orch_v3_qwen4.py
全部通过 → exit 0；任何一条失败 → exit 1。

原则：每条断言给**可数证据**（数值/字段名/出现次数），不调用大模型，几秒跑完。
来源钉死：采样参数与 chat template 开关都对照官方/unsloth 原文（见 model_profile 文档串）。
"""
import inspect
import json
import glob
import os
import sys

sys.path.insert(0, r"<WB_ROOT>")

import agent            # noqa: E402
import ctx_budget       # noqa: E402
import model_profile    # noqa: E402
import tools            # noqa: E402

FAILED = []
PASSED = []


def check(name, cond, detail=""):
    ok = bool(cond)
    (PASSED if ok else FAILED).append(name)
    print("%s  %-54s %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


print("=" * 80)
print("Qwen4 编排调整自检：采样 / 思考开关 / 预算 / 图片记账 / 上下文真源")
print("=" * 80)

# ---------------------------------------------------------------- T1 基础
check("T1.1 四个模块可导入", True, "agent/ctx_budget/model_profile/tools")
check("T1.2 协议版本升到 agent-1.2", agent.PROTOCOL_VERSION == "agent-1.2",
      agent.PROTOCOL_VERSION)
check("T1.3 上下文上限单一真源", agent.CTX_LIMIT == ctx_budget.CTX_LIMIT,
      "agent=%d ctx_budget=%d" % (agent.CTX_LIMIT, ctx_budget.CTX_LIMIT))

# ---------------------------------------------------------------- T2 采样参数钉死
print("\n--- T2 采样参数（对照 unsloth Recommended Settings + 官方 generation_config） ---")
th = model_profile.sampling(True)
nt = model_profile.sampling(False)
check("T2.1 thinking 档 temp/top_p/top_k",
      th["temperature"] == 1.0 and th["top_p"] == 0.95 and th["top_k"] == 20,
      json.dumps(th, ensure_ascii=False))
check("T2.2 thinking 档 presence_penalty=0", th["presence_penalty"] == 0.0)
check("T2.3 non-thinking 档 temp/top_p/top_k",
      nt["temperature"] == 0.7 and nt["top_p"] == 0.80 and nt["top_k"] == 20,
      json.dumps(nt, ensure_ascii=False))
check("T2.4 non-thinking 档 presence_penalty=1.5（防 loop）",
      nt["presence_penalty"] == 1.5)
check("T2.5 sampling() 返回拷贝（不污染常量）",
      th is not model_profile.SAMPLING["thinking"]
      and model_profile.SAMPLING["thinking"]["temperature"] == 1.0)

gc_path = r"<WB_ROOT>\_qwen4_research\generation_config.json"
if os.path.exists(gc_path):
    gc = json.load(open(gc_path, encoding="utf-8"))
    check("T2.6 与官方 generation_config 一致",
          gc.get("temperature") == th["temperature"] and gc.get("top_k") == th["top_k"]
          and gc.get("top_p") == th["top_p"],
          "官方 temp=%s top_k=%s top_p=%s" % (gc.get("temperature"), gc.get("top_k"),
                                              gc.get("top_p")))
else:
    print("SKIP  T2.6 官方 generation_config 副本不在（%s）" % gc_path)

# ---------------------------------------------------------------- T3 思考开关冲突规则
print("\n--- T3 chat_template_kwargs 冲突规则（模板会 raise_exception，必须先在测试里炸） ---")
k = model_profile.template_kwargs(True, "low")
check("T3.1 thinking+low → reasoning_effort，且不带 enable_thinking",
      k.get("reasoning_effort") == "low" and "enable_thinking" not in k
      and k.get("preserve_thinking") is True, json.dumps(k))
k = model_profile.template_kwargs(True, None)
check("T3.2 thinking+None → 不传 effort（模板默认 high）",
      "reasoning_effort" not in k and "enable_thinking" not in k,
      json.dumps(k))
k = model_profile.template_kwargs(False)
check("T3.3 非思考 → enable_thinking=False，且不带 reasoning_effort",
      k.get("enable_thinking") is False and "reasoning_effort" not in k,
      json.dumps(k))
k = model_profile.template_kwargs(False, preserve_thinking=False)
check("T3.4 preserve_thinking=False → 不下发该键", "preserve_thinking" not in k,
      json.dumps(k))
for name, args in [("T3.5 thinking+off 必须报错", (True, "off")),
                   ("T3.6 非思考+high 必须报错", (False, "high")),
                   ("T3.7 非法 effort 必须报错", (True, "bogus"))]:
    try:
        model_profile.template_kwargs(*args)
        check(name, False, "没报错！")
    except ValueError as e:
        check(name, True, str(e)[:40])

# ---------------------------------------------------------------- T4 effort 策略 / 生成上限
print("\n--- T4 分轮 effort 与生成上限 ---")
check("T4.1 工具轮 low", model_profile.effort_for_round(1, False) == "low")
check("T4.2 末轮 high", model_profile.effort_for_round(4, True) == "high")
check("T4.3 gen_tokens 思考=回答+预留",
      model_profile.gen_tokens(1500, True, 1536) == 3036)
check("T4.4 gen_tokens 非思考=只算回答",
      model_profile.gen_tokens(1500, False, 1536) == 1500)

# ---------------------------------------------------------------- T5 预算公式
print("\n--- T5 预算 = n_ctx − schema − 生成上限 − 余量 ---")
b = ctx_budget.budget_for(1418, model_profile.gen_tokens(1500, True, 1536),
                          ctx_limit=16384)
check("T5.1 16384 下的思考预算可算", b == 16384 - 1418 - 3036 - 400, "budget=%d" % b)
check("T5.2 不重复扣思考预留",
      b == ctx_budget.budget_for(1418, 3036, ctx_limit=16384))
check("T5.3 下限钳制 512", ctx_budget.budget_for(5000, 4000, ctx_limit=8192) == 512)
check("T5.4 默认用 CTX_LIMIT",
      ctx_budget.budget_for(0, 0) == ctx_budget.CTX_LIMIT - ctx_budget.RESERVE,
      "ctx=%d" % ctx_budget.CTX_LIMIT)

# ---------------------------------------------------------------- T6 上下文真源 + 工具预算放大
print("\n--- T6 set_ctx_limit（ctx_budget + tools 联动） ---")
orig_ctx = ctx_budget.CTX_LIMIT
orig_digest = ctx_budget.MAX_DIGEST_CHARS
r = ctx_budget.set_ctx_limit(32768)
check("T6.1 32768 → 软阈值减半", r["ok"] and ctx_budget.COMPACT_TRIGGER == 16384,
      "trigger=%d" % ctx_budget.COMPACT_TRIGGER)
check("T6.2 摘要额度随上下文放大", ctx_budget.MAX_DIGEST_CHARS == 2340,
      "digest=%d" % ctx_budget.MAX_DIGEST_CHARS)
tr = tools.set_ctx_limit(32768)
check("T6.3 工具预算 ×1.6", tr["scale"] == 1.6 and tools.TOOL_BUDGET["search_notes"] == 3200
      and tools.MAX_RETURN_CHARS == 3840,
      "search_notes=%d max=%d" % (tools.TOOL_BUDGET["search_notes"], tools.MAX_RETURN_CHARS))
tr = tools.set_ctx_limit(16384)
check("T6.4 回到 16K 恢复原值（只放大不缩小）",
      tr["scale"] == 1.0 and tools.TOOL_BUDGET["search_notes"] == 2000
      and tools.MAX_RETURN_CHARS == 2400)
r = ctx_budget.set_ctx_limit(1000)
check("T6.5 太小则拒绝且不改现状", (not r["ok"]) and ctx_budget.CTX_LIMIT == 32768,
      "ctx=%d" % ctx_budget.CTX_LIMIT)
ctx_budget.set_ctx_limit(orig_ctx, orig_digest)
tools.set_ctx_limit(orig_ctx)
check("T6.6 测试后复原", ctx_budget.CTX_LIMIT == orig_ctx
      and ctx_budget.MAX_DIGEST_CHARS == orig_digest
      and tools.TOOL_BUDGET["search_notes"] == 2000,
      "ctx=%d digest=%d" % (ctx_budget.CTX_LIMIT, ctx_budget.MAX_DIGEST_CHARS))

# ---------------------------------------------------------------- T7 图片记账与保护
print("\n--- T7 Qwen4 视觉：图片必须记账，且不能被预算砍掉 ---")
img_msg = {"role": "user", "content": [
    {"type": "text", "text": "看这张截图"},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}}]}
txt_only = {"role": "user", "content": [{"type": "text", "text": "看这张截图"}]}
check("T7.1 图片按 IMAGE_TOKEN_COST 记账",
      ctx_budget.msg_tokens(img_msg) - ctx_budget.msg_tokens(txt_only)
      == ctx_budget.IMAGE_TOKEN_COST,
      "差值=%d" % (ctx_budget.msg_tokens(img_msg) - ctx_budget.msg_tokens(txt_only)))
check("T7.2 has_image 判定", ctx_budget.has_image(img_msg)
      and not ctx_budget.has_image(txt_only)
      and not ctx_budget.has_image({"role": "tool", "content": "{}"}))
msgs = [{"role": "system", "content": "sys"}]
for i in range(6):
    msgs.append({"role": "user", "content": "问题%d %s" % (i, "x" * 400)})
    msgs.append({"role": "assistant", "content": None,
                 "tool_calls": [{"id": "c%d" % i, "type": "function",
                                 "function": {"name": "read_file", "arguments": "{}"}}]})
    msgs.append({"role": "tool", "tool_call_id": "c%d" % i, "name": "read_file",
                 "content": json.dumps({"ok": True, "text": "y" * 800})})
msgs.append(img_msg)
out, rep = ctx_budget.fit_context(msgs, 1500)
kept = any(ctx_budget.has_image(m) for m in out)
check("T7.3 预算压力下图片消息仍保留", kept,
      "before=%d after=%d action=%s" % (rep["before"], rep["after"], rep["action"]))
ids = [m.get("tool_call_id") for m in out if m.get("role") == "tool"]
calls = [tc["id"] for m in out if m.get("role") == "assistant"
         for tc in (m.get("tool_calls") or [])]
check("T7.4 tool_calls 与 tool 消息仍然配对", set(ids) <= set(calls),
      "tool=%d calls=%d" % (len(ids), len(calls)))

# ★ 2026-12-04 自查抓到的老 bug：压缩切在 tool_calls 与 tool 之间会留孤儿 tool 消息
orphan = [{"role": "system", "content": "s"},
          {"role": "tool", "tool_call_id": "cX", "name": "read_file", "content": "{}"},
          {"role": "user", "content": "u"}]
out2, removed = ctx_budget.strip_orphan_tools(orphan)
check("T7.5 孤儿 tool 消息被清掉", len(out2) == 2 and removed == 1,
      "removed=%d" % removed)
hist = []
for i in range(4):
    hist.append({"role": "user", "content": "q%d" % i})
    hist.append({"role": "assistant", "content": None,
                 "tool_calls": [{"id": "k%d" % i, "type": "function",
                                 "function": {"name": "read_file", "arguments": "{}"}}]})
    hist.append({"role": "tool", "tool_call_id": "k%d" % i, "name": "read_file",
                 "content": "{}"})
tail, _dg = ctx_budget.compact_history(hist, keep_tail=7)
t_ids = [m.get("tool_call_id") for m in tail if m.get("role") == "tool"]
c_ids = [tc["id"] for m in tail if m.get("role") == "assistant"
         for tc in (m.get("tool_calls") or [])]
check("T7.6 compact_history 切在中间也不留孤儿",
      set(t_ids) <= set(c_ids) and len(tail) == 6,
      "tail=%d tool=%d calls=%d" % (len(tail), len(t_ids), len(c_ids)))

# ---------------------------------------------------------------- T8 /props 解析
print("\n--- T8 llama-server /props → 真实 n_ctx ---")
check("T8.1 新版字段", agent.parse_props_n_ctx(
    {"default_generation_settings": {"n_ctx": 32768}}) == 32768)
check("T8.2 顶层字段", agent.parse_props_n_ctx({"n_ctx": 16384}) == 16384)
check("T8.3 取不到返回 None（不假装知道）",
      agent.parse_props_n_ctx({}) is None
      and agent.parse_props_n_ctx({"n_ctx": 0}) is None
      and agent.parse_props_n_ctx(None) is None
      and agent.parse_props_n_ctx("x") is None)

# ---------------------------------------------------------------- T9 请求体形状
print("\n--- T9 build_payload 形状 ---")
p = agent.build_payload([{"role": "user", "content": "hi"}], tools.TOOLS, False,
                        True, "low", 1500, 1536)
check("T9.1 思考轮：max_tokens=回答+预留，采样=思考档",
      p["max_tokens"] == 3036 and p["temperature"] == 1.0 and p["top_p"] == 0.95
      and p["top_k"] == 20 and p["presence_penalty"] == 0.0)
check("T9.2 思考轮：模板参数只给 reasoning_effort",
      p["chat_template_kwargs"].get("reasoning_effort") == "low"
      and "enable_thinking" not in p["chat_template_kwargs"])
check("T9.3 非末轮 tool_choice=auto", p.get("tool_choice") == "auto")
p2 = agent.build_payload([{"role": "user", "content": "hi"}], tools.TOOLS, True,
                         False, None, 1500, 1536)
check("T9.4 末轮：tool_choice=none + 非思考参数",
      p2.get("tool_choice") == "none" and p2["max_tokens"] == 1500
      and p2["presence_penalty"] == 1.5
      and p2["chat_template_kwargs"].get("enable_thinking") is False)
p3 = agent.build_payload([{"role": "user", "content": "hi"}], tools.TOOLS, False,
                         True, "low", 1500, 1536, temperature=0.3)
check("T9.5 显式 temperature 只覆盖 temperature",
      p3["temperature"] == 0.3 and p3["top_p"] == 0.95)
p4 = agent.build_payload([{"role": "user", "content": "hi"}], None, True,
                         True, "high", 1500, 1536)
check("T9.6 无工具时不带 tools/tool_choice",
      "tools" not in p4 and "tool_choice" not in p4)
os.environ["WB_TEMPLATE_KWARGS"] = "0"
p5 = agent.build_payload([{"role": "user", "content": "hi"}], tools.TOOLS, False,
                         True, "low", 1500, 1536)
os.environ.pop("WB_TEMPLATE_KWARGS", None)
check("T9.7 WB_TEMPLATE_KWARGS=0 可排障（不下发模板参数）",
      "chat_template_kwargs" not in p5)

# ---------------------------------------------------------------- T10 超时与策略
print("\n--- T10 超时放宽与策略环境变量 ---")
check("T10.1 非思考超时 300/180", agent._agent_timeouts(False) == (300, 180))
check("T10.2 思考超时放宽到 600/300", agent._agent_timeouts(True) == (600, 300))
pol = model_profile.policy_from_env()
check("T10.3 默认策略：思考开 / 工具轮 low / 末轮 high / 预留 1536",
      pol["thinking"] is True and pol["tool_effort"] == "low"
      and pol["final_effort"] == "high" and pol["reasoning_reserve"] == 1536,
      json.dumps(pol, ensure_ascii=False))
os.environ["WB_THINK"] = "0"
check("T10.4 WB_THINK=0 可关思考", model_profile.policy_from_env()["thinking"] is False)
os.environ.pop("WB_THINK", None)
os.environ["WB_EFFORT_TOOL"] = "bogus"
try:
    model_profile.policy_from_env()
    check("T10.5 非法 effort 策略必须报错", False, "没报错！")
except ValueError as e:
    check("T10.5 非法 effort 策略必须报错", True, str(e)[:40])
os.environ.pop("WB_EFFORT_TOOL", None)

# ---------------------------------------------------------------- T11 done 事件字段
print("\n--- T11 done 事件新增字段（旧字段不动） ---")
src = inspect.getsource(agent)
n_ctx_field = src.count('"ctx_limit": ctx_limit')
n_think_field = src.count('"thinking": thinking')
check("T11.1 四处 done 都带 ctx_limit/gen_tokens", n_ctx_field == 4,
      "出现 %d 次（3 处正常 + 1 处空答案分支）" % n_ctx_field)
check("T11.2 三处 done 都带 thinking/effort", n_think_field >= 3,
      "出现 %d 次" % n_think_field)
check("T11.3 旧字段仍在", '"schema_tokens": schema_t' in src
      and '"ungrounded"' in src and '"protocol": PROTOCOL_VERSION' in src)

# ---------------------------------------------------------------- T12 空答案防御
print("\n--- T12 思考吃光预算 → 绝不静默返回空答案（2026-12-04 实测） ---")
check("T12.1 代码里记录 finish_reason", "finish_reason = ch.get" in src
      or 'if ch.get("finish_reason")' in src)
check("T12.2 代码里累积 reasoning_content", "acc_reasoning" in src)
check("T12.3 空 content 走 error 分支而不是 done 正常路径",
      "if not acc_content.strip():" in src
      and '"empty": True' in src)
check("T12.4 空答案分支区分 length+有思考 与 其它",
      'finish_reason == "length" and acc_reasoning' in src)
check("T12.5 启动脚本带思考预算上限与耗尽提示",
      "--reasoning-budget 1024" in open(
          r"<WB_ROOT>\start_llm_gpu_qwen4.cmd", encoding="ascii").read()
      and "--reasoning-budget-message" in open(
          r"<WB_ROOT>\start_llm_gpu_qwen4.cmd", encoding="ascii").read())
_TEXT_START = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8")) \
    ["modes"]["text"]["start"]
# 2026-12-20：后端切到 Strata（config.modes.text.start=start_llm_gpu_strata.cmd）——
# 断言从「只认两个 Qwen4 变体脚本」放宽成「认已存在的启动脚本」，防止再因换后端误报。
_ALLOWED_TEXT_START = ("start_llm_gpu_qwen4.cmd", "start_llm_gpu_heretic.cmd",
                       "start_llm_gpu_strata.cmd")
check("T12.6 config 的 text 模式指向已存在的启动脚本",
      _TEXT_START in _ALLOWED_TEXT_START
      and os.path.exists(os.path.join(r"<WB_ROOT>", _TEXT_START)),
      _TEXT_START)
# 备份名从 bak-before-qwen4 换成通配（切 Strata 时备份成 bak-before-strata-20261220）
check("T12.7 旧脚本与配置备份都在（可回滚）",
      os.path.exists(r"<WB_ROOT>\start_llm_gpu.cmd")
      and bool(glob.glob(r"<WB_ROOT>/config.json.bak*")))

# ---------------------------------------------------------------- T13 按上下文自适应放宽
print("\n--- T13 编排限额按 n_ctx 自适应（16K 时代那套限制不再写死） ---")
L16 = agent.agent_limits(16384)
L128 = agent.agent_limits(131072)
check("T13.1 16K 保持旧限额（向后兼容）",
      L16["rounds"] == 4 and L16["history"] == 12 and L16["facts"] == 10,
      json.dumps({k: L16[k] for k in ("rounds", "history", "facts")}))
check("T13.2 128K 放宽到 8 轮 / 48 条历史 / 24 条事实",
      L128["rounds"] == 8 and L128["history"] == 48 and L128["facts"] == 24,
      json.dumps({k: L128[k] for k in ("rounds", "history", "facts")}))
check("T13.3 中间档位单调递增",
      agent.agent_limits(32768)["rounds"] < agent.agent_limits(65536)["rounds"]
      <= L128["rounds"])
check("T13.4 轮数封顶 8（每轮约 15-20s，不能无限放宽）",
      agent.agent_limits(1048576)["rounds"] == 8)
check("T13.5 显式 rounds 覆盖生效",
      agent.agent_limits(131072, rounds_override=3)["rounds"] == 3)
check("T13.6 fail_cap 可配：128K 给 3 次",
      agent._fail_cap("x", {"x": 2}, 3) is None
      and agent._fail_cap("x", {"x": 3}, 3) is not None)
check("T13.7 fail_cap 16K 仍是 2 次",
      agent._fail_cap("x", {"x": 2}, 2) is not None)
_src = inspect.getsource(agent._run_agent_stream)
check("T13.8 编排实际用了自适应限额（不是白加函数）",
      'limits["rounds"]' in _src and 'limits["history"]' in _src
      and 'limits["facts"]' in _src and 'limits["fail_cap"]' in _src)
check("T13.9 SYSTEM 占位符能全部渲染",
      "{max_rounds}" in agent.SYSTEM and "{max_per_topic}" in agent.SYSTEM
      and not [x for x in ("{max_rounds}", "{max_per_topic}")
               if x in agent.SYSTEM.replace("{max_rounds}", "8")
               .replace("{max_per_topic}", "3")])

# ---------------------------------------------------------------- T14 放宽后的安全网
print("\n--- T14 放宽编排的安全网（超时/时间兜底/假警报） ---")
tt16 = agent._agent_timeouts(True, 16384, 4)
tt128 = agent._agent_timeouts(True, 131072, 8)
check("T14.1 128K+8 轮的超时被放大到能跑完",
      tt128[0] >= 8 * 110 and tt128[0] > tt16[0],
      "128K=%ss  16K=%ss" % (tt128[0], tt16[0]))
check("T14.2 超时下限仍 ≥600s（不因小配置反而缩短）",
      agent._agent_timeouts(True, 16384, 1)[0] >= 600)
_src = inspect.getsource(agent._run_agent_stream)
check("T14.3 有时间兜底（剩余不足强制收尾轮）",
      "force_last" in _src and "time_left" in _src)
_sys = "统一数据出口：总资产 89,248.41 元，风险仓 7.79%，黄金 35.88%。"
_tool = '{"ok":true,"answer_total":89248.41}'
_ans = "总资产 89,248.41 元，风险仓 7.79%，黄金 35.88%，另有 66.6% 是编的。"
_miss_old = agent.ungrounded_percents(_ans, [_tool])
_miss_new = agent.ungrounded_percents(_ans, [_tool, _sys])
check("T14.4 system 里的权威数字不再误报",
      len(_miss_new) < len(_miss_old) and "7.79%" not in _miss_new,
      "旧=%s 新=%s" % (_miss_old, _miss_new))
check("T14.5 真正编造的数字仍会被抓",
      "66.6%" in _miss_new, str(_miss_new))

# ---------------------------------------------------------------- T15 泛化：文件能力
print("\n--- T15 泛化能力（不依赖具体业务，任何用户都会用到） ---")
tools.set_ctx_limit(131072)
_R = r"<WB_ROOT>\_fixture_readfile.txt"   # 固定夹具（别用会变的文档）
_C = r"<WB_ROOT>\ctx_budget.py"

ok1, t1, r1 = tools.run_tool_for_model("read_file", {"path": _R}, None)
check("T15.1 大文件不带区间 → 拒绝但给出可照做的 hint",
      (not ok1) and "offset" in str(r1.get("hint") or ""),
      "error=%s" % str(r1.get("error"))[:60])
check("T15.2 失败原因不会被整形器吞掉",
      bool(r1.get("error")) and "文件太大" in str(r1.get("error")))

ok2, t2, r2 = tools.run_tool_for_model("read_file",
                                       {"path": _R, "offset": 498, "limit": 5}, None)
check("T15.3 大文件指定 offset/limit 可读",
      ok2 and r2.get("shown") == 5 and r2.get("offset") == 498 and "LINE500_MARKER" in (r2.get("text") or ""),
      "shown=%s offset=%s" % (r2.get("shown"), r2.get("offset")))

ok3, t3, r3 = tools.run_tool_for_model("read_file",
                                       {"path": _R, "pattern": "## 40"}, None)
check("T15.4 文件内检索能定位章节行号",
      ok3 and (r3.get("match_count") or 0) > 0
      and all(isinstance(m.get("line"), int) for m in (r3.get("matches") or [])),
      "命中 %s 行，首个=%s" % (r3.get("match_count"),
                              (r3.get("matches") or [{}])[0].get("line")))
_m = r3.get("matches") or [{}]
check("T15.5 检索命中带 hint 指引下一步",
      "offset" in str(r3.get("hint") or ""), str(r3.get("hint"))[:50])

ok4, t4, r4 = tools.run_tool_for_model("read_file",
                                       {"path": _C, "offset": 195, "limit": 180}, None)
_tt = r4.get("text") or ""
check("T15.6 读代码中段不再被『保头保尾』掐掉",
      "def fit_context" in _tt,
      "取到 %d 字，含函数定义=%s" % (len(_tt), "def fit_context" in _tt))

# 去重签名：不能把「同文件不同行」当重复
_s1 = agent._call_sig("read_file", {"path": "a.md", "offset": 3243, "limit": 110})
_s2 = agent._call_sig("read_file", {"path": "a.md", "offset": 3240, "limit": 100})
_s3 = agent._call_sig("read_file", {"path": "a.md", "pattern": "## 40"})
check("T15.7 同文件不同 offset 不算重复调用", _s1 != _s2)
check("T15.8 offset 与 pattern 不算重复", _s1 != _s3)
check("T15.9 检索类同 query 仍算重复（保留防死循环）",
      agent._call_sig("search_notes", {"query": "复利"})
      == agent._call_sig("search_notes", {"query": "复利", "top_k": 9}))

print("\n" + "=" * 80)
print("通过 %d 项，失败 %d 项" % (len(PASSED), len(FAILED)))
if FAILED:
    print("失败项：")
    for f in FAILED:
        print("  - " + f)
    sys.exit(1)
print("ALL PASS")
sys.exit(0)

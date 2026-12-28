# -*- coding: utf-8 -*-
"""Qwen4-35B-A3B 模型画像 → 请求参数（纯函数、可单测、不发网络）。

为什么单独一个模块
----------------
Qwen4 是**混合思考模型**：思考 / 非思考两套采样参数完全不同，而且它的 chat template
对 enable_thinking 与 reasoning_effort 的组合会**直接 raise_exception**。
这些规则散在 agent.py 的请求体里，一次改错就是「静默失效」——请求 400，
用户只看到一句英文报错。这里把规则收成纯函数，测试逐条钉死。

来源（2026-12-04 查证，均为原值）
--------------------------------
* 官方 generation_config.json：temperature 1.0 / top_k 20 / top_p 0.95
* unsloth 文档 https://unsloth.ai/docs/models/qwen4 「Recommended Settings」
    thinking      : temperature 1.0  top_p 0.95  top_k 20  min_p 0.0  presence_penalty 0.0(Off)
    non-thinking  : temperature 0.7  top_p 0.80  top_k 20  min_p 0.0  presence_penalty 1.5
  同页补充：UD-IQ1_S / UD-IQ1_M / UD-IQ2_XXS 这类小量化要 min_p=0.01 + presence_penalty=1.5，
  否则「sometimes loop」。我们用 UD-IQ4_XS，不落这条。
* tokenizer-compat/chat_template.jinja：
    enable_thinking ∈ {true, false, none}
    reasoning_effort ∈ {xhigh, high, low, off}
    冲突即 raise_exception：
        enable_thinking=true  + reasoning_effort=off
        enable_thinking=false + reasoning_effort != off
    preserve_thinking 默认 true（跨轮保留推理，适合多轮 agent 续做）
    两个都不传 → effort='high'（默认开思考）
* 输出长度：Qwen 建议 agentic 任务 reasoning 最多 262144、最终回答最多 131072 token。
  我们受 8GB 显存 + CPU offload 限制，按 reasoning_reserve 预算（见 gen_tokens）。
"""
import os

EFFORTS = ("xhigh", "high", "low", "off")

SAMPLING = {
    "thinking": {"temperature": 1.0, "top_p": 0.95, "top_k": 20,
                 "min_p": 0.0, "presence_penalty": 0.0},
    "non_thinking": {"temperature": 0.7, "top_p": 0.80, "top_k": 20,
                     "min_p": 0.0, "presence_penalty": 1.5},
}


def env_flag(name, default):
    v = os.environ.get(name)
    if v is None:
        return default
    return str(v).strip().lower() not in ("0", "false", "off", "no", "")


def sampling(thinking):
    """两套采样参数（拷贝返回，调用方可以覆盖单项）。"""
    return dict(SAMPLING["thinking" if thinking else "non_thinking"])


def template_kwargs(thinking, effort=None, preserve_thinking=True):
    """给 llama.cpp 的 chat_template_kwargs。**绝不同时传冲突项**。

    thinking=True  + effort in (xhigh/high/low) → {"reasoning_effort": effort}
    thinking=True  + effort=None               → {}（模板默认 high）
    thinking=False                             → {"enable_thinking": False}
    冲突组合直接 ValueError —— 宁可在测试里炸，也不要把 400 发到线上。
    """
    if effort is not None and effort not in EFFORTS:
        raise ValueError("reasoning_effort 只能是 %s，收到 %r" % (EFFORTS, effort))
    if thinking:
        if effort == "off":
            raise ValueError("模板会报错：enable_thinking=true + reasoning_effort=off")
        kw = {}
        if effort is not None:
            kw["reasoning_effort"] = effort
    else:
        if effort not in (None, "off"):
            raise ValueError("模板会报错：enable_thinking=false + reasoning_effort=%s" % effort)
        kw = {"enable_thinking": False}
    if preserve_thinking:
        kw["preserve_thinking"] = True
    return kw


def effort_for_round(rnd, last_round, tool_effort="low", final_effort="high"):
    """工具决策轮用低 effort（快），最后一轮收尾用高 effort（答案质量）。

    预测（待实测）：low 足够让模型选对工具，high 只在需要综合多份资料时才有价值。
    """
    return final_effort if last_round else tool_effort


def gen_tokens(answer_tokens, thinking, reasoning_reserve):
    """llama.cpp 的 max_tokens 是「思考 + 回答」的**总**上限，不是回答上限。"""
    a = max(256, int(answer_tokens or 0))
    r = max(0, int(reasoning_reserve or 0)) if thinking else 0
    return a + r


def policy_from_env():
    """编排策略（可用环境变量覆盖，便于 A/B 与排障）。"""
    p = {
        "thinking": env_flag("WB_THINK", True),
        "tool_effort": os.environ.get("WB_EFFORT_TOOL", "low"),
        "final_effort": os.environ.get("WB_EFFORT_FINAL", "high"),
        "preserve_thinking": env_flag("WB_PRESERVE_THINKING", True),
        "reasoning_reserve": int(os.environ.get("WB_REASONING_RESERVE", "1536")),
    }
    for k in ("tool_effort", "final_effort"):
        if p[k] not in EFFORTS:
            raise ValueError("%s 只能是 %s，收到 %r" % (k, EFFORTS, p[k]))
    if p["thinking"] and p["tool_effort"] == "off":
        raise ValueError("WB_THINK=1 时 WB_EFFORT_TOOL 不能是 off（模板会报错）")
    if p["thinking"] and p["final_effort"] == "off":
        raise ValueError("WB_THINK=1 时 WB_EFFORT_FINAL 不能是 off（模板会报错）")
    return p

# -*- coding: utf-8 -*-
"""pi 动态上下文拼接 v1.0 —— 统一配置入口。

只做一件事：把 `config/context.yaml` 读成带默认值的 dict（mtime 缓存），
供 context_manager / context_regions / truth_gate / tool_router / context_guard 共用。

设计约定
--------
· 不把 48k / 90–96k / 111k 写死进代码：全部来自这里，可改可回退。
· 文件缺失 / PyYAML 缺失 / 写坏 → 回退到内置 DEFAULTS（与 yaml 同值），
  并让 `load()["_load_error"]` 留痕，避免静默失效。
· 少量环境变量（WB_CONTEXT_*）只作为运维临时覆盖，正式改动写 yaml。
"""
import copy
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_PATH = Path(os.environ.get("WB_CONTEXT_CONFIG") or (ROOT / "config" / "context.yaml"))

# 与 config/context.yaml 同值的内置兜底；只作为「文件读不到」时的降级路径。
DEFAULTS = {
    "enabled": True,
    "schema_version": "1.0",
    "model_window": 131072,
    "output_reserve": 16384,
    "rotation_enabled": True,
    "thresholds": {
        "soft_fold": 65536, "soft_compress": 81920,
        "hard_compress": 94208, "pi_fallback": 111000,
    },
    "budgets": {
        "l1_static": 2000, "l2_tools": 2000,
        "l3_injected": 8000, "l4_working_memory": 40000,
        "l3_stage_factors": {"none": 1.0, "soft_fold": 0.75,
                             "soft_compress": 0.5, "hard_compress": 0.5,
                             "pi_fallback": 0.5},
    },
    "region_caps": {
        "self_awareness": 2000, "user_profile_current": 2500,
        "workspace_active": 2500, "knowledge_index": 1500,
    },
    "in_round_guard": {
        "enabled": True,
        "single_tool_result_limit": 6000,
        "turn_tool_delta_limit": 24000,
        "externalize_over_limit": True,
        "summary_chars": 700,
        "preview_chars": 240,
        "overflow_dir": "state/context/overflow",
        "run_dir": "state/context/runs",
        "keep_days": 2,
    },
    "tools": {
        "enabled": True,
        "routing_mode": "active",
        "catalog_region": "self_awareness",
        "max_selected_tools": 6,
        "cache_toolset_profile": True,
        "fallback_to_full_catalog": True,
        "basic_tools": [
            "mcp__wb_tools__search_notes", "mcp__wb_tools__search_memory",
            "mcp__wb_tools__get_runtime_info", "mcp__wb_tools__truth_check",
            "mcp__wb_tools__picture_check", "mcp__wb_coding__read_file",
        ],
        "readonly_basic_tools": [
            "mcp__wb_tools__search_notes", "mcp__wb_tools__search_memory",
            "mcp__wb_tools__get_runtime_info", "mcp__wb_tools__truth_check",
            "mcp__wb_tools__picture_check", "mcp__wb_tools__read_file",
        ],
        "basic_tools_server_side": ["search_notes", "search_memory", "get_runtime_info",
                                    "truth_check", "picture_check", "read_file"],
        "tool_search_name": "tool_search",
    },
    "scoring": {
        "weights": {"source": 0.30, "time": 0.20, "relevance": 0.25,
                    "truth": 0.15, "user_priority": 0.10, "usage": 0.05,
                    "conflict_penalty": 0.20},
        "buckets": {"full_inject": 0.80, "summary_pointer": 0.55, "pointer_only": 0.35},
        "source_weights": {"self_awareness": 1.0, "user_profile": 0.9,
                           "workspace": 0.8, "knowledge": 0.6, "chat": 0.3},
        "truth_factors": {"T": 1.0, "U_UNCOVERED": 0.8, "U_NOREF": 0.6, "S": 0.5,
                          "U_STALE": 0.4, "U_UNPARSED": 0.9, "U_TIMEOUT": 0.7,
                          "F": 0.15, "X": 0.5},
        "half_life_days": {"self_awareness": 365, "user_profile": 30,
                           "workspace": 14, "knowledge": 180, "chat": 3},
        "default_user_priority": 0.3,
        "default_usage": 0.5,
    },
    "truth_gate": {
        # 2026-12-21：shadow 校准完成（u_rate/parse/timeout 见 snapshot），切 active
        "mode": "active", "timeout_ms": 3000, "cache_ttl_s": 60,
        "parse_failure_fallback": "original_with_flag",
        "states": ["T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED",
                   "U_STALE", "U_TIMEOUT"],
    },
    "regions": {
        "enabled": ["self_awareness", "user_profile", "workspace", "knowledge"],
        "recall_top_k": 4, "recall_min_score": 2.0, "recall_max_chars": 220,
        "recall_timeout_ms": 1500, "history_max_turns": 12,
        "workspace_lessons_top_n": 5,
        "user_profile_include_holdings": True,
        "user_profile_holdings_mode": "pointer",
        "user_profile_include_rules": True,
        "public_excludes_private": True,
    },
    "compression": {
        "structured_handoff": True, "summary_max_chars": 3500,
        "summary_rewrite_merge": True, "rotation_fallback": True,
        "rotation_line": 94208, "truncation": "structure_aware",
        "include_legacy_rule_handoff": False,
    },
    "observability": {
        "dir": "state/context",
        "metrics_jsonl": "state/context/metrics.jsonl",
        "gate_jsonl": "state/context/gate_shadow.jsonl",
        "snapshot_json": "state/context/snapshot.json",
        "keep_events": 5000,
    },
}

_LOCK = threading.RLock()
_CACHE = {"stamp": None, "path": None, "cfg": None, "loaded_at": 0.0, "error": ""}


def _deep_merge(base, over):
    """dict 递归合并；list/标量直接覆盖。over 里 None 不覆盖。"""
    out = copy.deepcopy(base)
    if not isinstance(over, dict):
        return out
    for k, v in over.items():
        if v is None:
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _env_int(name, cur):
    try:
        v = os.environ.get(name)
        return int(v) if v not in (None, "") else cur
    except Exception:
        return cur


def _apply_env(cfg):
    """运维临时覆盖（不改 yaml）。返回新 dict。"""
    c = copy.deepcopy(cfg)
    th = c.setdefault("thresholds", {})
    budget = c.setdefault("budgets", {})
    guard = c.setdefault("in_round_guard", {})
    # 旧变量名保留兼容：只覆盖 hard_compress（轮换线），不再有 48k 默认值
    old_rot = os.environ.get("WB_PI_ROTATE_TOKENS")
    if old_rot not in (None, ""):
        try:
            v = int(old_rot)
            c["rotation_enabled"] = v > 0
            if v > 0:
                th["hard_compress"] = v
                c["compression"]["rotation_line"] = v
        except Exception:
            pass
    th["soft_fold"] = _env_int("WB_CTX_SOFT_FOLD", th.get("soft_fold", 65536))
    th["soft_compress"] = _env_int("WB_CTX_SOFT_COMPRESS", th.get("soft_compress", 81920))
    th["hard_compress"] = _env_int("WB_CTX_HARD_COMPRESS", th.get("hard_compress", 94208))
    th["pi_fallback"] = _env_int("WB_CTX_PI_FALLBACK", th.get("pi_fallback", 111000))
    c["output_reserve"] = _env_int("WB_CTX_OUTPUT_RESERVE", c.get("output_reserve", 16384))
    c["model_window"] = _env_int("WB_CTX_MODEL_WINDOW", c.get("model_window", 131072))
    for k in ("l1_static", "l2_tools", "l3_injected", "l4_working_memory"):
        budget[k] = _env_int("WB_CTX_BUDGET_" + k.upper(), budget.get(k, 0))
    guard["single_tool_result_limit"] = _env_int(
        "WB_CTX_SINGLE_TOOL_LIMIT", guard.get("single_tool_result_limit", 6000))
    guard["turn_tool_delta_limit"] = _env_int(
        "WB_CTX_TURN_TOOL_LIMIT", guard.get("turn_tool_delta_limit", 24000))
    if os.environ.get("WB_CTX_GUARD_DISABLED") == "1":
        guard["enabled"] = False
    mode = os.environ.get("WB_CTX_GATE_MODE")
    if mode in ("shadow", "active"):
        c["truth_gate"]["mode"] = mode
    mode = os.environ.get("WB_CTX_TOOLS_MODE")
    if mode in ("active", "shadow", "off"):
        c["tools"]["routing_mode"] = mode
    if os.environ.get("WB_CTX_DISABLED") == "1":
        c["enabled"] = False
    return c


def load(path=None, force=False):
    """读配置（含内置默认值 + env 覆盖）。返回 dict（调用方可直接改副本）。"""
    p = Path(path) if path else DEFAULT_PATH
    try:
        st = p.stat()
        stamp = (str(p), st.st_mtime_ns, st.st_size)
    except Exception:
        stamp = (str(p), None, None)
    with _LOCK:
        if not force and _CACHE["cfg"] is not None and _CACHE["stamp"] == stamp \
                and _CACHE.get("envsig") == _env_sig():
            return copy.deepcopy(_CACHE["cfg"])
        cfg = copy.deepcopy(DEFAULTS)
        err = ""
        try:
            import yaml
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            if not isinstance(raw, dict):
                err = "config root is not a mapping"
            else:
                cfg = _deep_merge(cfg, raw)
        except FileNotFoundError:
            err = "missing: %s" % p
        except Exception as e:              # 写坏/缺 yaml → 兜底 + 留痕
            err = "%s: %s" % (type(e).__name__, e)
        cfg = _apply_env(cfg)
        if err:
            cfg["_load_error"] = err
        else:
            cfg.pop("_load_error", None)
        _CACHE.update({"stamp": stamp, "path": str(p), "cfg": cfg,
                       "loaded_at": time.time(), "error": err, "envsig": _env_sig()})
        return copy.deepcopy(cfg)


def _env_sig():
    keys = ("WB_PI_ROTATE_TOKENS", "WB_CTX_SOFT_FOLD", "WB_CTX_SOFT_COMPRESS",
            "WB_CTX_HARD_COMPRESS", "WB_CTX_PI_FALLBACK", "WB_CTX_OUTPUT_RESERVE",
            "WB_CTX_MODEL_WINDOW", "WB_CTX_SINGLE_TOOL_LIMIT", "WB_CTX_TURN_TOOL_LIMIT",
            "WB_CTX_GUARD_DISABLED", "WB_CTX_GATE_MODE", "WB_CTX_TOOLS_MODE",
            "WB_CTX_BUDGET_L1_STATIC", "WB_CTX_BUDGET_L2_TOOLS",
            "WB_CTX_BUDGET_L3_INJECTED", "WB_CTX_BUDGET_L4_WORKING_MEMORY",
            "WB_CTX_DISABLED")
    return tuple(os.environ.get(k, "") for k in keys)


def get(path, default=None):
    """点号取配置：get('truth_gate.mode')。"""
    cur = load()
    for part in str(path or "").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def cache_info():
    with _LOCK:
        return {"path": _CACHE.get("path"), "stamp": _CACHE.get("stamp"),
                "loaded_at": _CACHE.get("loaded_at"), "error": _CACHE.get("error")}


def invalidate():
    with _LOCK:
        _CACHE["stamp"] = None
        _CACHE["cfg"] = None


if __name__ == "__main__":
    import json
    c = load()
    print(json.dumps({"load_error": c.get("_load_error"), "cache": cache_info(),
                      "thresholds": c["thresholds"], "truth_gate": c["truth_gate"]["mode"],
                      "tools_mode": c["tools"]["routing_mode"]}, ensure_ascii=False, indent=1))

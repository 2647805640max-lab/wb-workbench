# -*- coding: utf-8 -*-
"""四区常驻 / 本轮召回 —— **facade**（2026-12-23 去重化简：唯一实现已迁到 tf-dca）。

为什么是 facade：
  · 之前「四区」有两套实现（这里 + TF-DCA 插件），各写一遍会漂移；
  · 现在实现只在 tf-dca（`WB_TF_DCA_DIR`，默认 <SANDBOX>/workspace/tf_dca），
    本模块只做加载 + 调用 + 失败兜底（fail-open：不抛异常、不吞掉整块上下文）。
  · 回滚：git tag pre-ctx-dedupe-20261223（迁移前）/ 本文件历史可 checkout 旧实现。
"""
import os
import sys
import time

_TF_DCA_DIR = os.environ.get("WB_TF_DCA_DIR", "<SANDBOX>/workspace/tf_dca")
_MOD = None
_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "state", "context", "regions_facade.log")


def _log(msg):
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg))
    except Exception:
        pass


def _load():
    """加载 tf-dca 的 regions 模块；失败抛异常由调用方兜底。"""
    global _MOD
    if _MOD is not None:
        return _MOD
    import importlib
    d = _TF_DCA_DIR.replace("\\", "/").rstrip("/")
    parent, pkg = os.path.dirname(d), os.path.basename(d)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    _MOD = importlib.import_module(pkg + ".regions")
    return _MOD


def _fallback_resident(why=""):
    """最小静态常驻块：tf-dca 不可用时至少给日期/角色/告警，不编数字。"""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    text = (
        "【自我认知区·常驻（降级）】\n"
        "- 日期/时区：%s\n"
        "- 角色：用户的私人助理，运行在用户自己的电脑上。\n"
        "- 上下文区降级：tf-dca 不可用(%s)；本轮不要引用规则数值/持仓等常驻事实，需要时调工具现查。\n"
        % (now, (why or "")[:120])
    )
    return {"regions": [{"region": "self_awareness", "title": "自我认知区",
                         "text": text, "items": []}], "fallback": True}


def build_resident(cfg=None, sid="", readonly=False, order=None):
    try:
        return _load().build_resident(cfg=cfg, sid=sid, readonly=readonly, order=order)
    except Exception as e:
        _log("build_resident fallback: %r" % (e,))
        return _fallback_resident(repr(e))


def recall_candidates(query, cfg=None, sid="", public=False, top_k=None, timeout_ms=None):
    try:
        return _load().recall_candidates(query, cfg=cfg, sid=sid, public=public,
                                         top_k=top_k, timeout_ms=timeout_ms)
    except Exception as e:
        _log("recall_candidates fallback([]): %r" % (e,))
        return []


def render_recall(cands, cfg=None, mode="shadow"):
    try:
        return _load().render_recall(cands, cfg=cfg, mode=mode)
    except Exception as e:
        _log("render_recall fallback(''): %r" % (e,))
        return ""


def prewarm():
    try:
        return _load().prewarm()
    except Exception as e:
        _log("prewarm noop: %r" % (e,))
        return None


def __getattr__(name):
    """其余常量/私有函数（REGION_TITLES、_item…）也走 tf-dca，保持旧引用可用。"""
    return getattr(_load(), name)

# -*- coding: utf-8 -*-
"""真值门 —— **facade**（2026-12-23 去重化简：唯一实现已迁到 tf-dca/truth_gate.py）。

本模块只做加载 + 调用 + 失败兜底（fail-open：候选全部标 U_UNCOVERED 而**不抛异常**，
调用方照常拼上下文；不会因为插件挂了就整轮没上下文）。
"""
import os
import sys
import time

_TF_DCA_DIR = os.environ.get("WB_TF_DCA_DIR", "<SANDBOX>/workspace/tf_dca")
_MOD = None
_LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "state", "context", "truth_gate_facade.log")


def _log(msg):
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg))
    except Exception:
        pass


def _load():
    global _MOD
    if _MOD is not None:
        return _MOD
    import importlib
    d = _TF_DCA_DIR.replace("\\", "/").rstrip("/")
    parent, pkg = os.path.dirname(d), os.path.basename(d)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    _MOD = importlib.import_module(pkg + ".truth_gate")
    return _MOD


def annotate_candidates(cands, cfg=None):
    try:
        return _load().annotate_candidates(cands, cfg=cfg)
    except Exception as e:
        _log("annotate_candidates fallback(U_UNCOVERED): %r" % (e,))
        out = []
        for c in (cands or []):
            try:
                c = dict(c)
                c.setdefault("truth_status", "U_UNCOVERED")
                c.setdefault("truth_note", "tf-dca 不可用 → 保守标 U")
                out.append(c)
            except Exception:
                continue
        return out


def __getattr__(name):
    return getattr(_load(), name)

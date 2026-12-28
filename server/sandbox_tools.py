# -*- coding: utf-8 -*-
"""把 <SANDBOX> 的沙箱执行器接进手机桥（复用同一套闸门，不重写第二份）。

## 为什么不在这里重新实现
sbx.py 里已经写死了这些边界：
  · workspace 内可写可执行；workspace 外**只读**（用户 2026-12-09 口径）
  · 文件访问先 realpath 规范化，再按**路径分量**判定，符号链接/junction 骗不过
  · 受限令牌（pi-sandbox 用户 + Authenticated Users deny-only）跑子进程
  · run_sandboxed 只跑白名单命令，cwd 锁 workspace，超时杀整棵进程树
  · 每一步都写审计
桥这边再写一份，只会多出第二种实现，迟早和它跑偏 —— 所以这里只做薄包装。

## 单点失败处理
沙箱目录不在（E 盘没挂/被删）时，导入失败但**不影响桥启动**：
这些工具统一返回 ok=False 并说明原因，其余工具照常。
"""
import os
import sys

_SBX_DIR = os.environ.get("WB_SBX_DIR", r"<SANDBOX>/server")

sbx = None
LOAD_ERROR = ""
try:
    if _SBX_DIR not in sys.path:
        sys.path.insert(0, _SBX_DIR)
    import sbx  # noqa: E402
except Exception as e:  # 沙箱不可用不该拖死整个桥
    LOAD_ERROR = "%s: %s" % (type(e).__name__, e)


def ready():
    return sbx is not None


def _wrap(fn, *a, **k):
    """统一兜底：沙箱自己的 SandboxError 原样转成 ok=False，别抛到 agent 循环里。"""
    if sbx is None:
        return {"ok": False,
                "error": "沙箱不可用（%s 导入失败：%s）" % (_SBX_DIR, LOAD_ERROR)}
    try:
        r = fn(*a, **k)
    except Exception as e:  # SandboxError 或别的
        name = type(e).__name__
        msg = str(e) or repr(e)
        return {"ok": False, "error": "%s: %s" % (name, msg)}
    if isinstance(r, dict):
        r.setdefault("ok", True)
        return r
    return {"ok": True, "result": r}


def t_sandbox_status(**_):
    """沙箱是否就绪 + workspace 路径 + 平台能力。"""
    if sbx is None:
        return {"ok": False, "error": "沙箱不可用：%s" % LOAD_ERROR}
    return _wrap(sbx.status)


def t_run_sandboxed(command="", cwd=".", timeout_s=120, **_):
    """在 workspace 里跑命令（白名单命令、cwd 锁 workspace、超时杀进程树）。"""
    try:
        timeout_s = int(timeout_s)
    except (TypeError, ValueError):
        timeout_s = 120
    return _wrap(sbx.run_sandboxed, str(command or ""), str(cwd or "."), timeout_s)


def t_read_output(log_id="", offset=0, limit=200, **_):
    """命令输出可能很长：分页读回。"""
    return _wrap(sbx.read_output, str(log_id or ""), int(offset or 0), int(limit or 200))


def t_edit_file(path="", old="", new="", replace_all=False, **_):
    """workspace 内精确替换；workspace 外只读，会被拒。"""
    return _wrap(sbx.edit_file, str(path or ""), str(old or ""), str(new or ""),
                 bool(replace_all))


def t_apply_patch(patch="", **_):
    """按统一 diff 改文件，暂存为待审批（workspace 外改必审批）。"""
    return _wrap(sbx.apply_patch, str(patch or ""))


def t_list_pending(**_):
    return _wrap(sbx.list_pending)


def t_show_patch(approval_id="", **_):
    return _wrap(sbx.show_patch, str(approval_id or ""))


def t_commit_patch(approval_id="", confirm=False, **_):
    return _wrap(sbx.commit_patch, str(approval_id or ""), confirm is True)


def t_discard_patch(approval_id="", **_):
    return _wrap(sbx.discard_patch, str(approval_id or ""))


def t_github_pull(repo="", dest="", branch="", **_):
    return _wrap(sbx.github_pull, str(repo or ""), str(dest or ""), str(branch or ""))


def t_search_files(pattern="", glob="*", max_results=30, path=".", **_):
    return _wrap(sbx.search_files, str(pattern or ""), str(glob or "*"),
                 int(max_results or 30), str(path or "."))

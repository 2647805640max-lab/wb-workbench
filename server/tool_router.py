# -*- coding: utf-8 -*-
"""工具目录（自我认知区）+ 动态工具路由（v1.0, 2026-12-21）。

方案 §8：
  · 常驻只放轻量目录：tool_id / 名称 / 一句话能力 / 标签 / 权限 / 风险级 /
    适用设备 / 版本 / 可用状态 / schema 指针 —— 不放完整 description+JSON Schema。
  · 任务判定后从目录选 3–6 个候选；选中工具的完整 schema 才注入 L2
    （实现：pi `--tools` allowlist + 每次运行的 mcp.json 把非基础工具设为 deferred）。
  · 缺工具：pi 内建 `tool_search`（deferred 工具的搜索/加载器，相当于 search_tools/
    load_tools 的合体）在下一轮声明匹配到的工具 schema。
  · 高风险工具默认不选（除非用户明确说要写/发/执行），底层审批闸门照旧。
  · 失败回退：allowlist 不生效/路由关闭 → 不传 --tools，回到旧的全量目录行为。

两级工具（§8.1）：
  基础/引导工具 = context.yaml tools.basic_tools（search_notes/search_memory/
                  get_runtime_info/truth_check/picture_check/read_file）
  任务工具       = 其余 22 个，按意图关键词/标签路由
"""
import json
import os
import re
import time
from pathlib import Path

import context_config as cc

ROOT = Path(__file__).resolve().parent

# pi 的 MCP 工具命名：mcp__<server>__<tool>（server 名里 '-' 变 '_'）
# 可见工具 = wb-tools 的 14 个 direct + wb-coding 的 14 个（mcp.json toolExposure 去重后）。
# 这里显式写死映射（与 <SANDBOX>/pi-agent-dir\mcp.json 2026-12-20 状态一致），
# 改动 mcp.json 后应同步；serve() 校验：若发现对不上，路由返回 off / fail-open。
WB_TOOLS_VISIBLE = [
    "search_notes", "web_search", "search_prompts", "read_holdings", "fetch_news",
    "search_timeline", "read_rules", "truth_check", "picture_check", "search_memory",
    "get_runtime_info", "write_holdings", "brief_refresh", "send_to_phone",
]
WB_CODING_VISIBLE = [
    "sandbox_status", "read_file", "list_dir", "search_files", "fetch_url",
    "github_pull", "edit_file", "apply_patch", "list_pending", "show_patch",
    "commit_patch", "discard_patch", "run_sandboxed", "read_output",
]
# 公网只读 wb-tools 实例允许的工具（wb_mcp_server._PI_READONLY_ALLOW 的镜像）
RO_ALLOW = {
    "search_notes", "web_search", "fetch_url", "read_file", "list_dir",
    "search_files", "search_prompts", "read_holdings", "fetch_news",
    "search_timeline", "read_rules", "truth_check", "picture_check",
    "search_memory", "get_runtime_info", "read_output",
    "sandbox_status", "list_pending", "show_patch",
}

# 目录元数据：capability 一句话；keywords 用于规则预路由；hit 命中即加分。
# 没有 LLM、没有网络；纯本地文本匹配（毫秒级）。
_META = {
    "search_notes": ("检索本机文档库(kb/invest/qa)", "low", ["知识库", "笔记", "资料", "文档", "检索", "查书", "概念", "理论", "书单"]),
    "search_memory": ("检索长期记忆/偏好/历史决策", "low", ["记忆", "偏好", "之前", "上次", "历史决策", "约定", "习惯"]),
    "search_timeline": ("检索本机流水库(行情/仓位/巡检)", "low", ["流水", "行情", "大盘", "涨跌", "触阈", "仓位变化", "巡检", "时间线"]),
    "read_rules": ("读运行时规则与未确认提醒", "low", ["规则", "上限", "回撤", "熔断", "提醒", "阈值", "风控"]),
    "read_holdings": ("读用户真实持仓数据库", "low", ["持仓", "资产", "仓位", "账户", "多少钱", "持仓明细", "基金", "股票"]),
    "get_runtime_info": ("读当前模型/运行时真值", "low", ["什么模型", "运行时", "上下文", "参数", "启动脚本"]),
    "truth_check": ("确定性核验断言 vs 事实源", "low", ["核验", "真假", "冲突", "断言", "truth"]),
    "picture_check": ("逻辑图像论判定(EXISTS/TYPE/SLOT/LINK/DOMAIN)", "low", ["命题", "存在吗", "类型", "槽位", "逻辑", "图像论"]),
    "web_search": ("联网搜索实时信息", "low", ["联网", "搜索", "实时", "最新", "新闻", "行情"]),
    "fetch_news": ("抓财经/时事 RSS 标题列表", "low", ["新闻", "简报", "时事", "资讯", "rss"]),
    "fetch_url": ("抓取网页/文章正文", "low", ["网页", "链接", "url", "全文", "文章", "readme", "http"]),
    "read_file": ("读白名单目录文本文件(带行号)", "low", ["读文件", "文件内容", "源码", "看看文件", "打开文件", "配置", "readme", "总结", "读一下"]),
    "list_dir": ("列目录", "low", ["目录", "文件夹", "列目录"]),
    "search_files": ("按正则搜文件内容", "low", ["搜索文件", "grep", "正则", "找文件", "搜代码"]),
    "search_prompts": ("检索金色出图提示词", "low", ["生图", "提示词", "prompt", "画图", "出图", "风格"]),
    "read_output": ("分页读沙箱命令输出日志", "low", ["命令输出", "log_id", "日志", "读输出"]),
    "sandbox_status": ("看沙箱就绪状态/工作区", "low", ["沙箱", "sandbox", "工作区"]),
    "run_sandboxed": ("在沙箱工作区跑 shell 命令", "medium", ["执行命令", "运行", "run", "shell", "bash", "脚本", "跑一下", "测试"]),
    "edit_file": ("精确替换文件片段(workspace 内)", "medium", ["修改", "编辑", "改文件", "替换", "修复", "edit"]),
    "apply_patch": ("应用 unified diff(暂存/审批)", "medium", ["补丁", "patch", "diff", "批量修改"]),
    "github_pull": ("下载 GitHub 仓库到 workspace", "medium", ["github", "拉代码", "克隆", "仓库"]),
    "list_pending": ("列待审批补丁", "low", ["待审批", "pending", "审批列表"]),
    "show_patch": ("查看暂存补丁 diff", "low", ["查看补丁", "show_patch", "审批内容"]),
    "write_holdings": ("写持仓(暂存→用户确认)", "high", ["写持仓", "写入持仓", "更新持仓", "记一笔", "持仓入库"]),
    "commit_patch": ("提交已批准的补丁", "high", ["提交补丁", "commit_patch", "确认补丁"]),
    "discard_patch": ("丢弃暂存补丁", "medium", ["丢弃补丁", "撤销补丁", "discard_patch"]),
    "brief_refresh": ("刷新每日简报(后台)", "medium", ["刷新简报", "更新简报", "每日简报"]),
    "send_to_phone": ("把本机文件发到手机工作台", "medium", ["发手机", "发到手机", "发给我", "传到手机", "发到工作台", "发送文件"]),
}

# 探索性动词：出现时允许选 medium 风险工具；高风险要显式命中关键词才选
_EXPLORE_WORDS = ("读", "看", "查", "搜", "找", "改", "写", "跑", "执行", "发", "更新", "刷新", "核验", "验证")

_CATALOG_CACHE = {"key": None, "catalog": None, "lines": None, "readonly_lines": None}


def _meta(name):
    cap, risk, kws = _META.get(name, (name, "low", []))
    return cap, risk, kws


def _pi_name(name, readonly=False):
    """tool name → pi 的 mcp__<server>__<tool>。readonly 时只走 wb-tools。"""
    if readonly:
        return "mcp__wb_tools__%s" % name
    if name in WB_TOOLS_VISIBLE:
        return "mcp__wb_tools__%s" % name
    return "mcp__wb_coding__%s" % name


def _schemas():
    """懒加载 tools.TOOLS → {name: function schema}。"""
    try:
        import tools as _tools
        out = {}
        for t in getattr(_tools, "TOOLS", []) or []:
            f = t.get("function") or {}
            if f.get("name"):
                out[f["name"]] = t
        return out
    except Exception:
        return {}


def _est_tokens(text):
    try:
        import context_manager as cm
        return cm.estimate_tokens(text)
    except Exception:
        return max(1, len(str(text or "")) // 3)


def build_catalog(readonly=False, refresh=False):
    """构建目录条目（完整 schema 放在 state/context/tool_catalog.json 供 schema_ref）。"""
    ck = ("ro" if readonly else "main", time.strftime("%Y-%m-%d"))
    if not refresh and _CATALOG_CACHE["key"] == ck and _CATALOG_CACHE["catalog"] is not None:
        return _CATALOG_CACHE["catalog"]
    schemas = _schemas()
    names = (sorted(RO_ALLOW) if readonly else (WB_TOOLS_VISIBLE + WB_CODING_VISIBLE))
    out = []
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    for name in names:
        if name not in _META:
            continue
        cap, risk, kws = _meta(name)
        full = schemas.get(name) or {}
        f = full.get("function") or {}
        schema_txt = json.dumps(f.get("parameters") or {}, ensure_ascii=False)
        desc_txt = str(f.get("description") or "")
        # readonly 模式下 wb-tools 只暴露白名单；普通模式里有些工具由 wb-coding 暴露
        if readonly:
            avail = name in RO_ALLOW
            pin = _pi_name(name, readonly=True) if avail else ""
        else:
            avail = name in WB_TOOLS_VISIBLE or name in WB_CODING_VISIBLE
            pin = _pi_name(name, readonly=False)
        out.append({
            "tool_id": "tool_%s" % name, "name": name, "pi_name": pin,
            "pi_name_readonly": ("mcp__wb_tools__%s" % name) if name in RO_ALLOW else "",
            "server": "wb-tools" if (readonly or name in WB_TOOLS_VISIBLE) else "wb-coding",
            "capability": cap, "tags": kws[:3] + [risk],
            "keywords": kws, "permissions": (["write"] if risk != "low" else ["read"]),
            "risk_level": risk, "needs_confirm": name in
            ("write_holdings", "commit_patch", "send_to_phone"),
            "devices": ["pc"], "version": "1.0",
            "available": avail, "available_readonly": name in RO_ALLOW,
            "schema_ref": "state/context/tool_catalog.json#%s" % name,
            "schema_tokens": _est_tokens(schema_txt),
            "description_tokens": _est_tokens(desc_txt + " " + schema_txt),
            "freeze": risk == "low", "observed_at": now,
            "schema_present": bool(full),
        })
    # 写 schema 目录（含完整 schema；不在常驻块里）
    try:
        p = ROOT / "state" / "context" / "tool_catalog.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        doc = {"generated_at": now, "readonly": bool(readonly),
               "tools": {it["name"]: {"item": it, "schema": schemas.get(it["name"]) or {}}
                         for it in out}}
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass
    _CATALOG_CACHE.update({"key": ck, "catalog": out, "lines": None, "readonly_lines": None})
    return out


def load_catalog(readonly=False):
    return build_catalog(readonly=readonly)


def catalog_lines(readonly=False):
    """常驻目录索引（**只**名字+一句话能力+风险；不含 schema）。"""
    catalog = build_catalog(readonly=readonly)
    basic = _basic_pi_names(readonly)
    basic_names = []
    for it in catalog:
        pn = it["pi_name_readonly"] if readonly else it["pi_name"]
        if pn and pn in basic:
            basic_names.append(it["name"])
    lines = []
    lines.append("  · 基础(常驻直挂): %s + tool_search" % "、".join(basic_names))
    task = [it for it in catalog if it["name"] not in basic_names]
    if task:
        chunks = []
        for it in task:
            risk = it["risk_level"]
            mark = {"low": "", "medium": "△", "high": "⚠"}.get(risk, "")
            chunks.append("%s%s(%s)" % (mark, it["name"], it["capability"].split("(")[0][:14]))
        lines.append("  · 按需(目录→选中注入 schema；缺工具用 tool_search): " + "；".join(chunks))
        lines.append("  · 图例: △=写/执行类(命中才选) ⚠=高风险需确认；完整 schema 在 state/context/tool_catalog.json")
    return lines


# ---------------------------------------------------------------- 路由

def _basic_pi_names(readonly=False):
    cfg = cc.load()
    t = cfg.get("tools") or {}
    names = t.get("readonly_basic_tools") if readonly else t.get("basic_tools")
    return list(names or [])


def _norm(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


def score_tools(query, readonly=False, cfg=None):
    """规则预路由：关键词命中 → 分。返回 [(name, score, hits)] 降序。"""
    q = _norm(query)
    if not q:
        return []
    catalog = build_catalog(readonly=readonly)
    basic_names = set()
    for it in catalog:
        pn = it["pi_name_readonly"] if readonly else it["pi_name"]
        if pn in _basic_pi_names(readonly):
            basic_names.add(it["name"])
    out = []
    for it in catalog:
        name = it["name"]
        if name in basic_names or not it.get("available"):
            continue
        kws = it.get("keywords") or []
        hits = [k for k in kws if _norm(k) and _norm(k) in q]
        score = 0.0
        for h in hits:
            score += 1.0 + min(len(h), 6) / 6.0
        # 英文工具名直接出现在问题里 → 强命中
        if name.lower() in q:
            score += 2.0
        if score and it.get("risk_level") == "high":
            # 高风险：必须关键词直接命中（上面已经要求）且用户有明确动作词
            if not any(w in q for w in ("写", "提交", "确认", "发", "刷新")):
                score *= 0.3
        if score <= 0:
            continue                      # 2026-12-21：0 分工具不许混进候选（否则按字母序凑满 6 个）
        out.append((name, round(score, 2), hits))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


def route(query, readonly=False, cfg=None, log=True):
    """任务判定 + 工具选择。返回 dict：

      mode       active|shadow|off（配置）
      allowed    pi --tools 白名单（active 时非空）：tool_search + 基础 + 选中
      selected   选中的任务工具 [{name, pi_name, score, hits}]
      basic      常驻基础（pi 名）
      rejected   未选中（解释）
      note       说明
    """
    cfg = cfg or cc.load()
    tcfg = cfg.get("tools") or {}
    mode = str(tcfg.get("routing_mode") or "active").lower()
    basic = [x for x in _basic_pi_names(readonly) if x]
    tool_search = str(tcfg.get("tool_search_name") or "tool_search")
    cat = build_catalog(readonly=readonly)
    avail_pi = set()
    avail_ro = set()
    for it in cat:
        if it.get("pi_name"):
            avail_pi.add(it["pi_name"])
        if it.get("pi_name_readonly"):
            avail_ro.add(it["pi_name_readonly"])
    basic = [b for b in basic if b in (avail_ro if readonly else avail_pi)]
    res = {"mode": mode, "basic": basic, "selected": [], "allowed": [],
           "rejected": [], "note": ""}
    if not tcfg.get("enabled", True) or mode == "off":
        res["note"] = "tools routing off → 旧行为（不传 --tools，全量 schema）"
        return res
    ranked = score_tools(query, readonly=readonly, cfg=cfg)
    max_n = int(tcfg.get("max_selected_tools") or 6)
    selected = []
    for name, sc, hits in ranked:
        if len(selected) >= max_n:
            res["rejected"].append({"name": name, "score": sc, "why": "超出 max_selected_tools"})
            continue
        it = next((x for x in cat if x["name"] == name), None)
        if not it:
            continue
        pin = it["pi_name_readonly"] if readonly else it["pi_name"]
        if not pin:
            continue
        # 高风险只有真的命中才选；低/中风险命中 1 个关键词即选
        selected.append({"name": name, "pi_name": pin, "score": sc, "hits": hits,
                         "capability": it["capability"], "risk_level": it["risk_level"],
                         "needs_confirm": it.get("needs_confirm")})
    res["selected"] = selected
    if mode == "active":
        allow = [tool_search] + basic + [s["pi_name"] for s in selected]
        # 保序去重
        res["allowed"] = list(dict.fromkeys(allow))
        res["note"] = "active: 基础 %d + 任务 %d + tool_search；其余 deferred，tool_search 可加载" % (
            len(basic), len(selected))
    else:
        res["note"] = "shadow: 只算选择不限制（--tools 不下发）"
    if log:
        try:
            p = ROOT / "state" / "context" / "tool_route.jsonl"
            p.parent.mkdir(parents=True, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                    "q": _norm(query)[:120], "mode": mode,
                                    "readonly": bool(readonly),
                                    "selected": [s["name"] for s in selected],
                                    "basic": basic,
                                    "ranked": [[n, sc, h] for n, sc, h in ranked[:10]]},
                                   ensure_ascii=False) + "\n")
        except Exception:
            pass
    return res


def token_accounting(readonly=False):
    """L2 账本：基础 schema + 选中 schema 的 token 估算按名字返回。"""
    cat = build_catalog(readonly=readonly)
    return {it["name"]: {"desc": it["description_tokens"], "schema": it["schema_tokens"],
                         "risk": it["risk_level"]} for it in cat}


def patch_mcp_config(mcp_doc, readonly=False, routing_active=True, run_id="",
                     header="X-WB-Context-Run", direct_tools=None):
    """把共享 mcp.json 的副本改成「本次运行」版本：

      · 每个 server 加 X-WB-Context-Run 头（run_id；MCP HTTP 侧据此做轮内护栏）
      · routing_active 时：server exposure=deferred；toolExposure 里
          基础工具 + 本轮**选中工具**（direct_tools，pi 名）→ direct，
          其余 deferred。
    为什么要给选中工具 direct（2026-12-21 实测）：只靠 `--tools` 指定 deferred 工具时，
      pi 仍要求先调 tool_search 才声明它（多花一轮）；把选中工具直接设 direct 后
      schema 当轮就进 L2；未选中的仍由 tool_search 兜底加载。
    direct_tools: ["mcp__wb_tools__read_holdings", ...]（pi 名；tool_search 会被忽略）
    返回新的 dict（不修改入参）。
    """
    import copy
    doc = copy.deepcopy(mcp_doc or {})
    cfg = cc.load()
    basics_ss = set((cfg.get("tools") or {}).get("basic_tools_server_side") or [])
    sel_by_server = {}
    for pn in (direct_tools or []):
        parts = str(pn).split("__")
        if len(parts) == 3 and parts[0] == "mcp":
            sel_by_server.setdefault(parts[1], set()).add(parts[2])
    for sname, entry in (doc.get("mcpServers") or {}).items():
        if not isinstance(entry, dict):
            continue
        if run_id:
            h = entry.get("headers")
            if not isinstance(h, dict):
                h = {}
            h = dict(h)
            h[header] = str(run_id)
            entry["headers"] = h
        if not routing_active:
            continue
        old = dict(entry.get("toolExposure") or {})
        hidden_exact = {k for k, v in old.items() if v == "hidden" and "*" not in k}
        new_te = {"*": "deferred"}
        for k in hidden_exact:                 # 原来的重复副本继续 hidden
            new_te[k] = "hidden"
        skey = str(sname).replace("-", "_")
        direct_map = sel_by_server.get(skey, set())
        for b in basics_ss:
            if b in hidden_exact:
                continue
            new_te[b] = "direct"
        for b in direct_map:                   # 本轮路由选中的工具：直接声明（L2）
            if b in hidden_exact:
                continue
            new_te[b] = "direct"
        entry["exposure"] = "deferred"
        entry["toolExposure"] = new_te
    # v2.0 Phase 1：MCP 超时预算必须大于工具最大执行时间（沙箱 run_sandboxed 最长 600s +
    # launcher 额外 90s，旧 wb-coding timeout=600 会先切断仍在跑的命令）。只放宽不改紧。
    for sname, entry in (doc.get("mcpServers") or {}).items():
        if not isinstance(entry, dict):
            continue
        try:
            old_t = int(entry.get("timeout") or 0)
            if "coding" in str(sname).lower():
                entry["timeout"] = max(old_t, int(os.environ.get("WB_CODING_MCP_TIMEOUT", "900")))
            elif "tools" in str(sname).lower():
                entry["timeout"] = max(old_t, int(os.environ.get("WB_TOOLS_MCP_TIMEOUT", "240")))
        except Exception:
            pass
    return doc


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "查一下我的持仓和规则上限，然后读 README 第 40 章"
    print(json.dumps(route(q), ensure_ascii=False, indent=1))
    for l in catalog_lines():
        print(l)

# -*- coding: utf-8 -*-
"""影像后端：Qwen-Image 2.1（参照图 + LoRA 叠加 + 4 步 Lightning）与 MiniMax H3 图生视频。

设计：
  * wb_api 仍是唯一入口/队列/持久化；本模块只做参数归一、工作流构造、参考图落盘、
    ComfyUI 提交与 H3 视频落盘。
  * MOSS 旧链路不动；引擎缺省 moss。
  * 依赖注入 api 模块，避免循环 import。
"""
import asyncio
import base64
import hashlib
import io
import json
import math
import os
import re
import subprocess
import time
import uuid
import weakref
from pathlib import Path

import aiohttp

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

QWEN_LABEL = "Qwen-Image 2.1 · Lightning 4步"
H3_LABEL = "MiniMax H3 · Turbo"
QWEN21_LORAS = [
    "qwen21_nsfw\\edit2511_nsfw_scottzilla.safetensors",
    "qwen21_nsfw\\q21_bigbreast_bigbutt.safetensors",
    "qwen21_nsfw\\q21_breasts_slider_v1.safetensors",
    "qwen21_nsfw\\q21_fix_1.0_dora.safetensors",
    "qwen21_nsfw\\q21_voluptuous_v1.safetensors",
    "qwen21_nsfw\\q21nsfw_01_f23gg.safetensors",
    "qwen21_nsfw\\q21nsfw_03_runninghub_aio.safetensors",
]
MOSS_LORAS = ["moss\\MossM4lfoid.qkvsplit.safetensors"]
MOSS_ACCEL_NAMES = (
    "moss\\moss_image_sft_4step_v2.0.safetensors",
    "moss\\lora_3step.safetensors",
    "moss\\moss_image_sft_4steps_lora_v2_rank72.safetensors",
    "moss\\moss_image_sft_8steps_dmd.safetensors",
    "moss\\moss_image_sft_8steps_dmd_dm.safetensors",
)
ENGINE_ALIASES = {
    "moss": "moss", "moss-image": "moss", "moss_image": "moss", "mossimage": "moss",
    "qwen21": "qwen21", "qwen": "qwen21", "qwen2.1": "qwen21", "qwen2.1-image": "qwen21",
    "qwen-image-2.1": "qwen21", "qwen_image_2_1": "qwen21", "qwen21-image": "qwen21",
    "h3": "h3", "minimax": "h3", "minimaxh3": "h3", "minimax-h3": "h3",
    "minimax_h3": "h3", "minimaxh3video": "h3",
}
_REF_RE = re.compile(r"^data:image/[A-Za-z0-9.+-]+;base64,", re.I)
_REF_ID_RE = re.compile(r"^[0-9a-f]{16}$")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv")

# 2026-12-30 显存安全包络（config.json 的 media.* 可覆盖；默认值=已实测范围）。
# 见 findings/media-audit.md MA-10：未实测的更大尺寸/更长时长不再静默截断，直接 E_RANGE。
MOSS_MAX_SIDE_DEFAULT = 1280
QWEN_MAX_RESOLUTION_DEFAULT = 1024
H3_MAX_SIDE_DEFAULT = 640
H3_MIN_DURATION_DEFAULT = 3.0
H3_MAX_DURATION_DEFAULT = 5.0
# decode_refs 像素预算：单张 ≤16MP，累计 ≤4 张 ×16MP（MA-12）。
_REF_MAX_PIXELS = 16 * 1024 * 1024
_REF_TOTAL_PIXELS = 4 * _REF_MAX_PIXELS
# H3 自动拉起单次启动锁（按事件循环隔离，避免测试/多 loop 复用出错）。
_H3_START_LOCKS = weakref.WeakKeyDictionary()


class MediaError(Exception):
    def __init__(self, code, message, status=400):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.status = status


def api_mod():
    import sys
    return sys.modules["wb_api"]


# ---------------------------------------------------------------- 配置

def _media(api):
    return api.CFG.get("media") or {}


def _qcfg(api):
    c = dict(_media(api).get("qwen") or {})
    c.setdefault("unet", "qwen_image_2.1_int8_convrot.safetensors")
    c.setdefault("clip", "qwen3vl_8b_w4a8.safetensors")
    c.setdefault("clip_type", "qwen_image")
    c.setdefault("vae", "qwen_image_2.1_vae_bf16.safetensors")
    c.setdefault("accel", "qwen21\\qwen_image_2.1_lightning_4step.safetensors")
    c.setdefault("timeout_sec", 1200)
    c.setdefault("step", 4)
    c.setdefault("resolution", 1024)
    return c


def _hcfg(api):
    c = dict(_media(api).get("h3") or {})
    c.setdefault("base", "http://127.0.0.1:8191")
    c.setdefault("unet_i2v", "minimax_h3_fl2va_pruned_int8_convrot.safetensors")
    c.setdefault("unet_r2v", "minimax_h3_ref2va_pruned_int8_convrot.safetensors")
    c.setdefault("clip", "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors")
    c.setdefault("clip_type", "minimax")
    c.setdefault("vae", "minimax_h3_video_vae_fp16.safetensors")
    c.setdefault("audio_vae", "minimax_h3_audio_vae_fp32.safetensors")
    c.setdefault("lora_4", "h3\\minimax_h3_fl2v_turbo_4step_v0.1.safetensors")
    c.setdefault("lora_8", "h3\\minimax_h3_fl2v_turbo_8step_v1.0.safetensors")
    c.setdefault("lora_r2v", "h3\\minimax_h3_ref2v_turbo_4step_v0.1.safetensors")
    c.setdefault("width", 640)
    c.setdefault("height", 640)
    c.setdefault("duration", 4)
    c.setdefault("default_steps", 4)
    c.setdefault("timeout_sec", 1800)
    c.setdefault("crf", 24.0)
    c.setdefault("free_base", "http://127.0.0.1:8193")
    return c


def _media_int(api, section, key, default):
    try:
        c = _media(api).get(section) or {}
        v = c.get(key)
        if v is None or (isinstance(v, str) and not v.strip()):
            return int(default)
        return int(v)
    except Exception:
        return int(default)


def _media_float(api, section, key, default):
    try:
        c = _media(api).get(section) or {}
        v = c.get(key)
        if v is None or (isinstance(v, str) and not v.strip()):
            return float(default)
        x = float(v)
        return x if math.isfinite(x) else float(default)
    except Exception:
        return float(default)


def moss_max_side(api):
    return max(256, _media_int(api, "moss", "max_side", MOSS_MAX_SIDE_DEFAULT))


def qwen_max_resolution(api):
    return max(512, _media_int(api, "qwen", "max_resolution", QWEN_MAX_RESOLUTION_DEFAULT))


def h3_max_side(api):
    return max(256, _media_int(api, "h3", "max_side", H3_MAX_SIDE_DEFAULT))


def h3_min_duration(api):
    return _media_float(api, "h3", "min_duration", H3_MIN_DURATION_DEFAULT)


def h3_max_duration(api):
    return max(h3_min_duration(api),
               _media_float(api, "h3", "max_duration", H3_MAX_DURATION_DEFAULT))


def _roots(api):
    r = _media(api).get("loras_roots") or {}
    shared = [r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras",
              r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras",
              r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras"]
    return {
        "qwen21": [Path(x) for x in (r.get("qwen21") or shared)],
        "moss": [Path(x) for x in (r.get("moss") or shared)],
        "h3": [Path(x) for x in (r.get("h3") or [r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras"])],
    }


def _state_dir(api):
    return Path(api.CFG.get("_state") or (api.ROOT / "state"))


def _images_dir(api):
    return Path(api.CFG.get("_images") or (_state_dir(api) / "images"))


def _videos_dir(api):
    d = _state_dir(api) / "videos"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _refs_dir(api):
    d = _state_dir(api) / "refs"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 参数归一

def norm_engine(v):
    s = str(v or "").strip().lower()
    if not s:
        return "moss"
    return ENGINE_ALIASES.get(s)


def _f(v, default, lo=None, hi=None):
    try:
        x = float(v)
    except Exception:
        x = float(default)
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _i(v, default, lo=None, hi=None):
    try:
        x = int(v)
    except Exception:
        x = int(default)
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def h3_frames(duration):
    """官方 17k+5 网格：max(5, round(s*24)) 向上取整到 17k+5。"""
    n = max(5, int(round(float(duration) * 24)))
    return n + ((5 - (n % 17)) % 17)


def h3_steps(api, h3_mode, requested):
    if h3_mode == "r2v":
        return 4
    cfg = _hcfg(api)
    default = int(cfg.get("default_steps") or 8)
    try:
        st = int(requested)
    except Exception:
        st = default
    if st not in (4, 8):
        st = default
    return st if st in (4, 8) else 8


def _clean_lora_name(name):
    """结构校验：仅接受相对路径；拒绝绝对路径、`..`、`:`（ADS/盘符）、
    首尾空白、以及任一路径段尾随空格/点（NTFS 别名，MA-05）。"""
    if not isinstance(name, str):
        return None
    s = name.replace("/", "\\")
    if not s or s != s.strip():
        return None
    if s.startswith("\\") or ".." in s or ":" in s:
        return None
    for part in s.split("\\"):
        if not part or part in (".", ".."):
            return None
        if part != part.rstrip(" ."):
            return None
    return s


_LORA_PREFIXES = {
    "qwen21": ("qwen21\\", "qwen21_nsfw\\"),
    "moss": ("moss\\",),
    "h3": ("h3\\",),
}


def _lora_prefix_ok(engine, rel):
    return any(rel.startswith(p) for p in _LORA_PREFIXES.get(engine, ()))


def _lora_excluded_normcase(api, engine):
    """内置加速/旧坏件排除表（normcase 比较，大小写变体同样命中）。"""
    names = []
    if engine == "qwen21":
        names = [_qcfg(api).get("accel")]
    elif engine == "moss":
        names = list(MOSS_ACCEL_NAMES) + ["moss\\MossM4lfoid.safetensors"]
    elif engine == "h3":
        h = _hcfg(api)
        names = [h.get("lora_4"), h.get("lora_8"), h.get("lora_r2v")]
    out = set()
    for n in names:
        c = _clean_lora_name(n)
        if c:
            out.add(os.path.normcase(c))
    return out


def _lora_canonical(api, engine):
    """规范白名单：扫描该引擎实际 LoRA 根的 *.safetensors。

    键=os.path.normcase(rel)（NTFS 大小写不敏感去重），值=磁盘上的规范 rel。
    排除内置加速/旧坏件；只收引擎前缀下的文件（qwen21 与 moss 共享根时隔离引擎）。
    """
    excluded = _lora_excluded_normcase(api, engine)
    out = {}
    for root in _roots(api).get(engine) or []:
        try:
            if not root.is_dir():
                continue
            for p in root.rglob("*.safetensors"):
                try:
                    if not p.is_file():
                        continue
                    rel = str(p.relative_to(root)).replace("/", "\\")
                except Exception:
                    continue
                if not _lora_prefix_ok(engine, rel):
                    continue
                key = os.path.normcase(rel)
                if key in excluded:
                    continue
                out.setdefault(key, rel)
        except Exception:
            continue
    return out


def _lora_exists(api, engine, name):
    canon = _lora_canonical(api, engine)
    return canon.get(os.path.normcase(name)) == name


def normalize_loras(api, engine, raw):
    """校验并归一用户 LoRA；不超过 3 个。返回 [{name,strength}]。

    白名单 = 实际根目录扫描结果（_lora_canonical）。输入必须与扫描到的规范名
    逐字一致：大小写变体、尾随点/空格、`..`、绝对路径、ADS 全部 E_LORA。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise MediaError("E_LORA", "loras 必须是数组")
    if len(raw) > 3:
        raise MediaError("E_LORA", "最多叠加 3 个 LoRA")
    canon = _lora_canonical(api, engine)
    out = []
    for it in raw:
        if isinstance(it, str):
            name, strength = it, 1.0
        elif isinstance(it, dict):
            name, strength = it.get("name"), it.get("strength", 1.0)
        else:
            raise MediaError("E_LORA", "LoRA 参数格式不对")
        nm = _clean_lora_name(name)
        if not nm:
            raise MediaError("E_LORA", "LoRA 名称非法")
        canonical = canon.get(os.path.normcase(nm))
        if canonical is None:
            raise MediaError("E_LORA", "LoRA 不可用或不存在：%s" % nm)
        if canonical != nm:
            raise MediaError("E_LORA", "LoRA 名称大小写/写法不规范（应为 %s）：%s" % (canonical, nm))
        try:
            _sf = float(strength)
        except Exception:
            _sf = 1.0
        if _sf != _sf or _sf in (float("inf"), float("-inf")):
            raise MediaError("E_LORA", "LoRA 强度非法：%r" % (strength,))
        out.append({"name": canonical, "strength": round(_f(_sf, 1.0, 0.0, 1.5), 3)})
    return out


def _allowed_lora_list(api, engine):
    canon = _lora_canonical(api, engine)
    names = list(canon.values())
    known = MOSS_LORAS if engine == "moss" else (QWEN21_LORAS if engine == "qwen21" else [])
    ordered = []
    for k in known:
        c = canon.get(os.path.normcase(k))
        if c and c not in ordered:
            ordered.append(c)
    ordered += sorted(x for x in names if x not in ordered)
    return ordered


def _lora_label(name):
    stem = Path(name).stem
    return stem


def _lora_public(api, engine):
    """公开 LoRA 列表只列实际存在且通过白名单的规范名（MA-14）。"""
    canon = _lora_canonical(api, engine)
    if engine == "moss":
        name = "moss\\MossM4lfoid.qkvsplit.safetensors"
        if canon.get(os.path.normcase(name)) == name:
            return [{"name": name, "label": "Malfoid（默认 0.6）", "default": 0.6}]
        return []
    if engine == "qwen21":
        out = []
        for n in QWEN21_LORAS:
            c = canon.get(os.path.normcase(n))
            if c:
                out.append({"name": c, "label": _lora_label(c), "default": 0})
        return out
    return []


def _moss_model_label(api, engine):
    # 不在这里读模板，job 由 wb_api 的 model_version() 填。
    return "MOSS v2 (SFT)"


def image_models(api):
    """给 /api/models 的 image_models 结构（也可单独成为 /api/image/models）。"""
    q = _qcfg(api)
    h = _hcfg(api)
    moss_hi = moss_max_side(api)
    moss_ratios = [[w, hh] for w, hh in ([1024, 1024], [832, 1216], [1216, 832])
                   if w <= moss_hi and hh <= moss_hi]
    if not moss_ratios:
        edge = min(1024, (moss_hi // 8) * 8)
        moss_ratios = [[edge, edge]]
    h3_hi = h3_max_side(api)
    h3_ratios = [[w, hh] for w, hh in ([480, 640], [640, 640], [640, 480])
                 if w <= h3_hi and hh <= h3_hi]
    if not h3_ratios:
        edge = min(640, (h3_hi // 32) * 32)
        h3_ratios = [[edge, edge]]
    dmin = int(math.ceil(h3_min_duration(api)))
    dmax = int(math.floor(h3_max_duration(api)))
    if dmax < dmin:
        dmax = dmin
    durations = list(range(dmin, dmax + 1))
    h3_default_steps = h3_steps(api, "i2v", h.get("default_steps"))
    return {
        "default": "moss",
        "engines": [
            {"key": "moss", "label": "MOSS-Image", "kind": "image",
             "steps": 4, "cfg": 1.0, "supports_ref": False, "supports_negative": True,
             "ratios": moss_ratios, "max_side": moss_hi, "max_n": 4,
             "hint": "4 步蒸馏 · 中文提示词", "loras": _lora_public(api, "moss")},
            {"key": "qwen21", "label": "Qwen-Image 2.1", "kind": "image",
             "steps": 4, "cfg": 1.0, "supports_ref": True, "max_refs": 4,
             "supports_negative": False, "max_n": 4,
             "max_resolution": qwen_max_resolution(api),
             "hint": "4 步 Lightning · 可上传参照图",
             "accel": q.get("accel"), "loras": _lora_public(api, "qwen21")},
            {"key": "h3", "label": "MiniMax H3", "kind": "video",
             "steps": int(h3_default_steps), "cfg": 1.0,
             "supports_ref": True, "max_refs": 1, "supports_negative": False, "max_n": 1,
             "ratios": h3_ratios, "max_side": h3_hi,
             "durations": durations,
             "min_duration": h3_min_duration(api), "max_duration": h3_max_duration(api),
             "h3_modes": ["i2v", "t2v", "r2v"],
             "hint": "图生视频 · 带声音", "loras": _lora_public(api, "h3")},
        ],
    }


def job_model_label(api, engine, job):
    if engine == "qwen21":
        label = QWEN_LABEL
    elif engine == "h3":
        mode = job.get("h3_mode") or "i2v"
        label = "%s %s · %d步" % (H3_LABEL, mode.upper(), int(job.get("steps") or 8))
    else:
        label = ""
    ex = job.get("loras") or []
    if ex:
        label += " + " + " + ".join("%s@%s" % (Path(x["name"]).stem, x["strength"]) for x in ex)
    return label


# ---------------------------------------------------------------- 请求归一（唯一入口）

def _int_param(v, name, default=None):
    """严格整数解析：非法/非整数 → MediaError E_INPUT 400（不静默回落，MA-15）。"""
    if isinstance(v, bool):
        raise MediaError("E_INPUT", "%s 必须是整数" % name)
    if v is None or (isinstance(v, str) and not v.strip()):
        if default is None:
            raise MediaError("E_INPUT", "%s 不能为空" % name)
        return int(default)
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if not math.isfinite(v) or not float(v).is_integer():
            raise MediaError("E_INPUT", "%s 必须是整数" % name)
        return int(v)
    if isinstance(v, str):
        try:
            return int(v.strip())
        except Exception:
            raise MediaError("E_INPUT", "%s 必须是整数" % name)
    raise MediaError("E_INPUT", "%s 必须是整数" % name)


def _float_param(v, name, default=None):
    """严格数字解析：非法/NaN/Inf → MediaError E_INPUT 400。"""
    if isinstance(v, bool):
        raise MediaError("E_INPUT", "%s 必须是数字" % name)
    if v is None or (isinstance(v, str) and not v.strip()):
        if default is None:
            raise MediaError("E_INPUT", "%s 不能为空" % name)
        return float(default)
    try:
        x = float(v)
    except Exception:
        raise MediaError("E_INPUT", "%s 必须是数字" % name)
    if not math.isfinite(x):
        raise MediaError("E_INPUT", "%s 必须是有限数字" % name)
    return x


def _grid(x, step):
    return int(round(float(x) / float(step))) * int(step)


def _range_err(name, value, lo, hi):
    return MediaError("E_RANGE", "%s=%s 超出允许范围 %s..%s" % (name, value, lo, hi))


def _moss_dims(api, body):
    """MOSS 尺寸包络：int、256..media.moss.max_side（默认 1280）、8 的倍数。"""
    d = api.CFG.get("defaults") or {}
    lo, hi = 256, moss_max_side(api)
    w = _int_param(body.get("width"), "width", d.get("width", 1024))
    h = _int_param(body.get("height"), "height", d.get("height", 1024))
    for nm, val in (("width", w), ("height", h)):
        if val < lo or val > hi:
            raise _range_err(nm, val, lo, hi)
    rw, rh = _grid(w, 8), _grid(h, 8)
    for nm, val in (("width", rw), ("height", rh)):
        if val < lo or val > hi:
            raise _range_err(nm, val, lo, hi)
    return rw, rh


def _moss_effective(api, body):
    """MOSS steps 1..40 / cfg 0..20；再按加速口径取有效值（保持旧行为）。"""
    d = api.CFG.get("defaults") or {}
    draft = bool(body.get("draft"))
    req_steps = _int_param(body.get("steps"), "steps", d.get("steps", 24))
    if req_steps < 1 or req_steps > 40:
        raise _range_err("steps", req_steps, 1, 40)
    req_cfg = _float_param(body.get("cfg"), "cfg", d.get("cfg", 3.0))
    if req_cfg < 0 or req_cfg > 20:
        raise _range_err("cfg", req_cfg, 0, 20)
    fn = getattr(api, "_effective_image_params", None)
    if callable(fn):
        st, cf = fn(req_steps, req_cfg, draft=draft)
    else:
        st, cf = req_steps, req_cfg
    st, cf = int(st), float(cf)
    if st < 1 or st > 40:
        raise _range_err("steps", st, 1, 40)
    if cf < 0 or cf > 20:
        raise _range_err("cfg", cf, 0, 20)
    return st, cf, draft


def _qwen_resolution(api, body):
    """Qwen 分辨率包络：512..media.qwen.max_resolution（默认 1024）、32 的倍数。"""
    q = _qcfg(api)
    lo, hi = 512, qwen_max_resolution(api)
    rv = _int_param(body.get("resolution"), "resolution", q.get("resolution", 1024))
    if rv < lo or rv > hi:
        raise _range_err("resolution", rv, lo, hi)
    out = _grid(rv, 32)
    if out < lo or out > hi:
        raise _range_err("resolution", out, lo, hi)
    return out


def _h3_dims(api, body):
    """H3 尺寸包络：int、256..media.h3.max_side（默认 640）、32 的倍数。"""
    h = _hcfg(api)
    lo, hi = 256, h3_max_side(api)
    w = _int_param(body.get("width"), "width", h.get("width", 640))
    hh = _int_param(body.get("height"), "height", h.get("height", 640))
    for nm, val in (("width", w), ("height", hh)):
        if val < lo or val > hi:
            raise _range_err(nm, val, lo, hi)
    rw, rh = _grid(w, 32), _grid(hh, 32)
    for nm, val in (("width", rw), ("height", rh)):
        if val < lo or val > hi:
            raise _range_err(nm, val, lo, hi)
    return rw, rh


def _h3_duration(api, body):
    """H3 时长包络：media.h3.min_duration..max_duration（默认 3..5）。"""
    h = _hcfg(api)
    lo, hi = h3_min_duration(api), h3_max_duration(api)
    dv = _float_param(body.get("duration"), "duration", h.get("duration", 4))
    if dv < lo or dv > hi:
        raise _range_err("duration", dv, lo, hi)
    return round(dv, 2)


def _refs_from_ids(api, ids, max_refs, required):
    """ref_ids（16 位小写 hex）→ 归档文件 state/refs/<id>.png；文件必须存在。"""
    if not isinstance(ids, list):
        raise MediaError("E_REF", "ref_ids 必须是数组")
    if len(ids) > max_refs:
        raise MediaError("E_REF", "参照图最多 %d 张" % max_refs)
    if required and not ids:
        raise MediaError("E_REF", "这个引擎至少需要 1 张参照图")
    rdir = _refs_dir(api)
    out = []
    seen = set()
    for idx, rid in enumerate(ids):
        if not isinstance(rid, str) or not _REF_ID_RE.match(rid):
            raise MediaError("E_REF", "第 %d 个 ref_id 非法" % (idx + 1))
        if rid in seen:
            continue
        p = rdir / (rid + ".png")
        try:
            rp = p.resolve()
            if rp.parent != rdir.resolve() or not rp.is_file():
                raise MediaError("E_REF", "参照图不存在：%s" % rid)
        except MediaError:
            raise
        except Exception:
            raise MediaError("E_REF", "参照图不存在：%s" % rid)
        seen.add(rid)
        out.append({"id": rid, "path": str(p)})
    return out


def _is_archive_ref_path(api, rid, path):
    if not isinstance(path, str) or not path:
        return False
    try:
        p = Path(path).resolve()
        rdir = _refs_dir(api).resolve()
        return p.parent == rdir and p.name == (rid + ".png") and p.is_file()
    except Exception:
        return False


def _model_version(api):
    fn = getattr(api, "model_version", None)
    if callable(fn):
        try:
            return str(fn() or "")
        except Exception:
            return ""
    return ""


def _model_label(api, engine, body, loras, h3_mode, steps):
    explicit = body.get("model")
    if engine == "moss":
        if loras is None:
            return str(explicit or _model_version(api) or "")
        base = (_model_version(api) or "MOSS-Image").split(" + ")[0]
        if loras:
            base += " + " + " + ".join(
                "%s@%s" % (Path(x["name"]).stem, x["strength"]) for x in loras)
        return str(explicit or base)
    return str(explicit or job_model_label(
        api, engine, {"loras": loras or [], "h3_mode": h3_mode, "steps": steps}) or "")


def normalize_image_request(api, body):
    """影像请求唯一归入口（/api/image 与 /api/tasks kind=image 共用，FIX-CONTRACT §1）。

    同步；data URL 参照图会写 state/refs，调用方应放 to_thread。
    幂等：对返回的 dict 再调一次不报错、不重复写盘（loras 为规范名；无 data URL
    时按 ref_ids 恢复 ref_paths；规范化后的 ref_paths 只在指向 state/refs 归档且
    与 ref_ids 一致时接受，客户端任意 ref_paths 一律 E_INPUT）。
    """
    if not isinstance(body, dict):
        raise MediaError("E_INPUT", "请求体必须是 JSON 对象")
    engine = norm_engine(body.get("engine"))
    if engine is None:
        raise MediaError("E_ENGINE", "不支持的影像引擎：%s" % body.get("engine"))
    _raw_prompt = body.get("prompt")
    if _raw_prompt is not None and not isinstance(_raw_prompt, str):
        raise MediaError("E_INPUT", "prompt 必须是字符串")
    prompt = str(_raw_prompt or "").strip()
    if not prompt:
        raise MediaError("E_INPUT", "prompt 不能为空")
    d = api.CFG.get("defaults") or {}
    h3_mode = None
    duration = None
    fps = None
    length = None
    resolution = None
    negative = ""
    if engine == "moss":
        width, height = _moss_dims(api, body)
        steps, cfg, draft = _moss_effective(api, body)
        neg = body.get("negative", d.get("negative", ""))
        negative = "" if neg is None else str(neg)
    elif engine == "qwen21":
        draft = False
        resolution = _qwen_resolution(api, body)
        width = height = resolution
        steps, cfg = 4, 1.0
    else:
        draft = False
        h3_mode = str(body.get("h3_mode") or "i2v").strip().lower()
        if h3_mode not in ("i2v", "t2v", "r2v"):
            raise MediaError("E_H3", "h3_mode 只能是 i2v/t2v/r2v")
        width, height = _h3_dims(api, body)
        duration = _h3_duration(api, body)
        length = h3_frames(duration)
        len_raw = body.get("length")
        if len_raw not in (None, ""):
            lv = _int_param(len_raw, "length")
            if lv != length:
                raise MediaError(
                    "E_RANGE", "length=%s 与 duration 推导的 %s 不一致（客户端 length 不被信任）" % (lv, length))
        steps = int(h3_steps(api, h3_mode, body.get("steps")))
        cfg = 1.0
        fps = 24

    # ---- 参照图（refs data URL 优先；否则按 ref_ids 恢复；拒绝客户端 ref_paths）
    raw_ref_paths = body.get("ref_paths")
    refs = []
    if engine == "moss":
        # MOSS 不支持参照图：保持旧行为忽略 refs/ref_ids；ref_paths 只能是空归档
        if raw_ref_paths not in (None, []):
            raise MediaError("E_INPUT", "ref_paths 不能由客户端传入")
    else:
        accepts = (engine == "qwen21") or (h3_mode != "t2v")
        max_refs = 4 if engine == "qwen21" else 1
        required = (engine == "h3" and h3_mode != "t2v")
        if not accepts:
            if raw_ref_paths not in (None, []):
                raise MediaError("E_INPUT", "ref_paths 不能由客户端传入")
        else:
            has_data = body.get("refs") is not None or body.get("ref") is not None
            if has_data:
                if raw_ref_paths is not None:
                    raise MediaError("E_INPUT", "ref_paths 不能由客户端传入")
                refs = decode_refs(api, body, max_refs=max_refs, required=required)
            else:
                ids = body.get("ref_ids")
                if raw_ref_paths is not None and not isinstance(raw_ref_paths, list):
                    raise MediaError("E_INPUT", "ref_paths 不能由客户端传入")
                if ids is None:
                    if raw_ref_paths:
                        raise MediaError("E_INPUT", "ref_paths 不能由客户端传入")
                    if required:
                        raise MediaError("E_REF", "这个引擎至少需要 1 张参照图")
                    refs = []
                else:
                    refs = _refs_from_ids(api, ids, max_refs=max_refs, required=required)
                    if raw_ref_paths is not None:
                        ok = len(raw_ref_paths) == len(refs) and all(
                            _is_archive_ref_path(api, r["id"], rp)
                            for r, rp in zip(refs, raw_ref_paths))
                        if not ok:
                            raise MediaError("E_INPUT", "ref_paths 与 ref_ids 不匹配或不是归档文件")
    ref_ids = [r["id"] for r in refs]
    ref_paths = [r["path"] for r in refs]

    # ---- LoRA（MOSS 未传 loras → None，保持旧默认规则）
    raw_loras = body.get("loras")
    if engine == "moss" and raw_loras is None:
        loras = None
    else:
        loras = normalize_loras(api, engine, raw_loras)

    # ---- 旧单张字段 lora（MOSS）：{enabled, strength, name?}。
    # 红队 P1：旧实现把 body.lora.name 原样交给 build_workflow → 任意路径/被封旧件绕过 loras 白名单。
    # 这里收口：格式校验 + name 必须 = 配置默认/加速名（精确）或规范白名单用户 LoRA；强度夹到 0..1.5。
    lora_override = None
    if engine == "moss" and body.get("lora") is not None:
        _lr = body.get("lora")
        if not isinstance(_lr, (dict, bool)):
            raise MediaError("E_LORA", "lora 字段必须是对象或布尔")
        if isinstance(_lr, bool):
            lora_override = _lr
        else:
            _lr = dict(_lr)
            _nm = _lr.get("name")
            if _nm is not None:
                _nm = str(_nm)
                _d = api.CFG.get("defaults") or {}
                _allowed_cfg = set()
                # 只允许「默认角色 LoRA」名；加速/草案 LoRA 由加速链自动挂，
                # 不允许通过 lora.name 再叠一份（redteam RT-02b）。
                for _x in ((_d.get("lora") or {}).get("name"),):
                    if _x:
                        _allowed_cfg.add(str(_x))
                if _nm in _allowed_cfg:
                    _lr["name"] = _nm
                else:
                    _lr["name"] = normalize_loras(api, "moss",
                                                  [{"name": _nm, "strength": 1.0}])[0]["name"]
            if "strength" in _lr:
                _lr["strength"] = round(_f(_lr["strength"], 0.6, 0.0, 1.5), 3)
            if "enabled" in _lr:
                _lr["enabled"] = bool(_lr["enabled"])
            lora_override = _lr

    model = _model_label(api, engine, body, loras, h3_mode, steps)
    # n 的校验/截断按契约由调用方处理（这里只给一个兼容旧行为的建议值）。
    try:
        n = int(body.get("n") or 1)
    except Exception:
        n = 1
    n = max(1, min(4, n))
    if engine == "h3":
        n = 1
    return {
        "engine": engine,
        "kind": "video" if engine == "h3" else "image",
        "prompt": prompt,
        "negative": negative,
        "width": int(width),
        "height": int(height),
        "steps": int(steps),
        "cfg": float(cfg),
        "draft": bool(draft),
        "model": model,
        "loras": loras,
        "lora": lora_override,
        "ref_ids": ref_ids,
        "ref_paths": ref_paths,
        "ref_count": len(ref_ids),
        "h3_mode": h3_mode,
        "duration": duration,
        "fps": fps,
        "length": length,
        "resolution": resolution,
        "n": n,
    }


# ---------------------------------------------------------------- 参考图

def decode_refs(api, body, max_refs=4, required=False):
    """把 refs/ref 的 data URL 落成 PNG。返回 [{id,path,w,h}]；不修改 body。

    2026-12-30：Image.open 后先查 .size 再 load()；单张 ≤16MP、累计 ≤64MP；
    临时名 uuid 防并发互踩，目标已存在/被并发写好即视为成功；PNG optimize=False
    （写入更快；id 仍是源字节 sha256[:16]，与落盘 PNG 字节无关）。
    """
    if Image is None:
        raise MediaError("E_REF", "服务器缺少 Pillow，无法解析参照图", 500)
    if not isinstance(body, dict):
        raise MediaError("E_REF", "参照图请求格式不对")
    items = []
    if isinstance(body.get("refs"), list):
        items = list(body.get("refs"))
    elif body.get("refs") is not None:
        raise MediaError("E_REF", "refs 必须是数组")
    if not items and body.get("ref") is not None:
        items = [body.get("ref")]
    if not items:
        if required:
            raise MediaError("E_REF", "这个引擎至少需要 1 张参照图")
        return []
    if len(items) > max_refs:
        raise MediaError("E_REF", "参照图最多 %d 张" % max_refs)
    out = []
    seen = set()
    total = 0
    pixels_total = 0
    for idx, raw in enumerate(items):
        if not isinstance(raw, str) or not raw.strip():
            raise MediaError("E_REF", "第 %d 张参照图为空" % (idx + 1))
        s = raw.strip()
        if s.lower().startswith("data:"):
            if not _REF_RE.match(s):
                raise MediaError("E_REF", "第 %d 张参照图格式不支持（需要 data:image/...;base64,）" % (idx + 1))
            s = s.split(",", 1)[1]
        try:
            b = base64.b64decode(s, validate=False)
        except Exception:
            raise MediaError("E_REF", "第 %d 张参照图 base64 解码失败" % (idx + 1))
        rid = hashlib.sha256(b).hexdigest()[:16]
        if rid in seen:
            continue
        seen.add(rid)
        total += len(b)
        if len(b) > 12 * 1024 * 1024:
            raise MediaError("E_REF", "第 %d 张参照图超过 12MB" % (idx + 1))
        if total > 24 * 1024 * 1024:
            raise MediaError("E_REF", "参照图总量超过 24MB，请压缩后再传")
        try:
            im = Image.open(io.BytesIO(b))
            w, h = im.size
        except Exception as e:
            raise MediaError("E_REF", "第 %d 张参照图无法读取：%s" % (idx + 1, e))
        # 先查尺寸/像素预算，再解码（避免 67M 像素炸弹先 load 再拒）。
        if w < 64 or h < 64 or w > 8192 or h > 8192:
            raise MediaError("E_REF", "第 %d 张参照图尺寸 %dx%d 超出范围（64..8192）" % (idx + 1, w, h))
        px = int(w) * int(h)
        if px > _REF_MAX_PIXELS or pixels_total + px > _REF_TOTAL_PIXELS:
            raise MediaError(
                "E_REF", "第 %d 张参照图像素过大（%dx%d，单张≤16MP、累计≤64MP）" % (idx + 1, w, h))
        pixels_total += px
        fw, fh = w, h
        try:
            im.load()
            im = im.convert("RGB")
            if max(w, h) > 1600:
                sc = 1600.0 / max(w, h)
                im = im.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.LANCZOS)
            fw, fh = im.size
            buf = io.BytesIO()
            im.save(buf, "PNG", optimize=False)
        except Exception as e:
            raise MediaError("E_REF", "第 %d 张参照图无法读取：%s" % (idx + 1, e))
        # 2026-12-30 基准采集（只记录，不改行为）：手机传上来的参照图到底是多大/多少像素/
        # 存完多大 —— 排查「参照图被截断 / 上传被削掉一截」只能拿这三个数对齐。
        try:
            api.perf("image_ref", idx=idx, n=len(items), rid=rid,
                     in_bytes=len(b), w=w, h=h,
                     out_w=fw, out_h=fh, stored_bytes=len(buf.getvalue()))
        except Exception:
            pass
        p = _refs_dir(api) / (rid + ".png")
        if not p.exists():
            tmp = p.with_name("%s.%s.tmp" % (p.name, uuid.uuid4().hex))
            try:
                tmp.write_bytes(buf.getvalue())
                try:
                    tmp.replace(p)
                except OSError:
                    # 并发解码同一张：另一请求已写好目标即可接受。
                    if not p.exists():
                        raise
            except OSError as e:
                raise MediaError("E_REF", "第 %d 张参照图落盘失败：%s" % (idx + 1, e), 500)
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
        out.append({"id": rid, "path": str(p), "w": w, "h": h})
    # 2026-12-30：超 20MB 打一条预警（阈值只在日志里，不改校验：真上限仍是单张 12MB / 总量 24MB）
    try:
        if total > 20 * 1024 * 1024:
            api.log("参照图总量 %.1fMB（>20MB；单张上限 12MB / 总量 24MB）"
                    % (total / 1048576.0))
    except Exception:
        pass
    return out


def ref_is_valid(path):
    return bool(path and os.path.isfile(path))


async def _upload_one(session, base, path, sha16, api=None):
    name = "wb_ref_%s.png" % sha16
    data = Path(path).read_bytes()
    form = aiohttp.FormData()
    form.add_field("image", data, filename=name, content_type="image/png")
    form.add_field("overwrite", "true")
    form.add_field("type", "input")
    async with session.post(base.rstrip("/") + "/upload/image", data=form,
                            timeout=aiohttp.ClientTimeout(total=60)) as r:
        raw = await r.text()
        if r.status != 200:
            raise MediaError("E_REF", "上传参照图失败 HTTP %d: %s" % (r.status, raw[:200]))
        d = json.loads(raw)
    out = d.get("name") or name
    sub = d.get("subfolder") or ""
    # 2026-12-30 基准采集（只记录）：上传完把 ComfyUI 存下的那份读回来，和本地发出去的比。
    # 只有回读能证明「参照图到 ComfyUI 有没有被截断/改尺寸」。
    try:
        if api is not None:
            rb = b""
            rw = rh = None
            async with session.get(base.rstrip("/") + "/view",
                                   params={"filename": out, "subfolder": sub, "type": "input"},
                                   timeout=aiohttp.ClientTimeout(total=30)) as vr:
                if vr.status == 200:
                    rb = await vr.read()
            if rb and Image is not None:
                try:
                    rw, rh = Image.open(io.BytesIO(rb)).size
                except Exception:
                    pass
            api.perf("image_ref_actual", rid=sha16, sent_bytes=len(data),
                     actual_bytes=len(rb), actual_w=rw, actual_h=rh)
    except Exception:
        pass
    return (sub.replace("\\", "/") + "/" + out) if sub else out


async def upload_refs(api, base, job):
    names = []
    paths = job.get("ref_paths") or []
    ids = job.get("ref_ids") or []
    if len(paths) != len(ids):
        ids = [hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16] for p in paths]
    async with aiohttp.ClientSession() as s:
        for p, rid in zip(paths, ids):
            if not os.path.isfile(p):
                raise MediaError("E_REF", "参照图文件丢失：%s" % p)
            names.append(await _upload_one(s, base, p, rid, api=api))
    job["ref_names"] = names
    return names


async def free_engine(api, base, timeout=20):
    if not base:
        return False
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(base.rstrip("/") + "/free",
                              json={"unload_models": True, "free_memory": True},
                              timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                ok = r.status < 300
                if ok:
                    api.log("已让 %s 卸载模型（/free HTTP %s）" % (base, r.status))
                return ok
    except Exception as e:
        api.log("free %s 跳过：%r" % (base, e))
        return False


async def free_h3(api):
    """MOSS/Qwen 提交前把 8191 的 H3 权重卸掉；未启动忽略。"""
    base = _hcfg(api).get("base")
    if base and await _probe(base, timeout=2):
        await free_engine(api, base, timeout=30)


async def free_all_media(api):
    # 2026-12-29 实测：切回文本时 Strata 加载报 [pinned-memory-exhausted]。
    # H3(8191) 即使 /free 仍占 6.4GB pinned；8192/8193/旧 8188 的 ComfyUI 进程
    # 也各自保留 pinned staging 池，三者叠加后 Strata 的 11.6GB pinned 缓存放不下。
    # 切离影像模式时先尽量 /free，再停掉这些空闲 ComfyUI 进程（下次出图由
    # switch_mode("image")/run_h3 自动拉起 8192/8191；8193/8188 不再自动拉起）。
    h = _hcfg(api)
    await free_h3(api)
    fb = h.get("free_base")
    if fb:
        await free_engine(api, fb, timeout=10)
    ports = set()
    for base in (api.CFG["comfy"]["base"], h.get("base"), fb):
        try:
            ports.add(int(str(base).rstrip("/").rsplit(":", 1)[-1]))
        except Exception:
            pass
    for p in ((_media(api).get("free_ports")) or []):
        try:
            ports.add(int(p))
        except Exception:
            pass
    for port in sorted(ports):
        try:
            await asyncio.to_thread(_stop_py_on_port, api, port, "影像实例")
        except Exception as e:
            api.log("停止端口 %s 影像进程失败（忽略）：%r" % (port, e))


def _pid_on_port(port):
    try:
        p = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=10,
                           creationflags=0x08000000)
        for line in p.stdout.decode("utf-8", "replace").splitlines():
            if ":%d " % int(port) in line and "LISTENING" in line:
                parts = line.split()
                if len(parts) >= 5 and parts[-1].isdigit():
                    return int(parts[-1])
    except Exception:
        pass
    return None


def _stop_py_on_port(api, port, label="影像实例"):
    """停掉指定端口上的空闲 python 进程（只杀 python；不碰 wb_api/文本模型）。"""
    pid = _pid_on_port(port)
    if not pid:
        return False
    try:
        t = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                           capture_output=True, timeout=8, creationflags=0x08000000)
        if "python" not in t.stdout.decode("utf-8", "replace").lower():
            api.log("端口 %s 占用者 pid=%s 不是 python，拒绝停止" % (port, pid))
            return False
        r = subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, timeout=20, creationflags=0x08000000)
        ok = r.returncode == 0
        api.log("停止空闲%s pid=%s（释放 pinned memory）%s" % (label, pid, "成功" if ok else "失败"))
        return ok
    except Exception as e:
        api.log("停止端口 %s 进程异常：%r" % (port, e))
        return False


async def _probe(base, timeout=3):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(base.rstrip("/") + "/system_stats",
                             timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                return r.status == 200
    except Exception:
        return False


async def prepare_qwen(api, job):
    await free_h3(api)
    base = api.CFG["comfy"]["base"]
    if job.get("ref_paths"):
        await upload_refs(api, base, job)


# ---------------------------------------------------------------- 工作流：Qwen

def _validate_job_loras(api, engine, raw):
    """工作流构造的二次校验（纵深防御）：只接受规范白名单原名，强度 0..1.5。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise MediaError("E_LORA", "loras 必须是数组")
    if len(raw) > 3:
        raise MediaError("E_LORA", "最多叠加 3 个 LoRA")
    canon = _lora_canonical(api, engine)
    out = []
    for it in raw:
        if not isinstance(it, dict):
            raise MediaError("E_LORA", "LoRA 参数格式不对")
        nm = _clean_lora_name(it.get("name"))
        if not nm:
            raise MediaError("E_LORA", "LoRA 名称非法")
        c = canon.get(os.path.normcase(nm))
        if c is None or c != nm:
            raise MediaError("E_LORA", "LoRA 不可用或不存在：%s" % nm)
        try:
            st = float(it.get("strength", 1.0))
        except Exception:
            raise MediaError("E_LORA", "LoRA 强度非法")
        if not math.isfinite(st) or st < 0 or st > 1.5:
            raise MediaError("E_LORA", "LoRA 强度超出范围 0..1.5")
        out.append({"name": c, "strength": st})
    return out


def build_qwen_workflow(api, job):
    q = _qcfg(api)
    qloras = _validate_job_loras(api, "qwen21", job.get("loras"))
    q_hi = qwen_max_resolution(api)
    res_raw = job.get("resolution")
    if res_raw is None or (isinstance(res_raw, str) and not res_raw.strip()):
        res = int(q.get("resolution") or 1024)
    else:
        res = _int_param(res_raw, "resolution")
    if res < 512 or res > q_hi or res % 32 != 0:
        raise MediaError("E_RANGE", "resolution=%s 不在已验证包络内（512..%d，32 的倍数）" % (res, q_hi))
    if job.get("steps") not in (None, ""):
        stq = _int_param(job.get("steps"), "steps")
        if stq != 4:
            raise MediaError("E_RANGE", "Qwen steps 固定为 4（收到 %s）" % stq)
    if job.get("cfg") not in (None, ""):
        cq = _float_param(job.get("cfg"), "cfg")
        if abs(cq - 1.0) > 1e-9:
            raise MediaError("E_RANGE", "Qwen cfg 固定为 1.0（收到 %s）" % cq)
    ref_names = job.get("ref_names") or []
    if not isinstance(ref_names, list) or len(ref_names) > 4:
        raise MediaError("E_REF", "参照图最多 4 张")
    seed = _int_param(job.get("seed"), "seed", 0)
    g = {}
    # 固定节点号，避免与动态 LoRA 链/参照图节点撞号：
    # 1 UNET；30.. 加速/用户 LoRA；5 KV cache；6 CLIP；7 VAE；
    # 8 文本编码+空 latent；9 采样；10 解码；11 保存；20.. 参照图。
    g["1"] = {"class_type": "UNETLoader",
              "inputs": {"unet_name": q["unet"], "weight_dtype": "default"}}
    src = "1"
    nxt = 30
    if q.get("accel"):
        g[str(nxt)] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"model": [src, 0], "lora_name": q["accel"],
                                  "strength_model": 1.0}}
        src = str(nxt)
        nxt += 1
    for it in qloras:
        g[str(nxt)] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"model": [src, 0], "lora_name": it["name"],
                                  "strength_model": float(it.get("strength", 1.0))}}
        src = str(nxt)
        nxt += 1
    cache_id = "5"
    g[cache_id] = {"class_type": "QwenImage21Cache",
                   "inputs": {"model": [src, 0], "device": "auto", "dtype": "default"}}
    g["6"] = {"class_type": "CLIPLoader",
              "inputs": {"clip_name": q["clip"], "type": q.get("clip_type", "qwen_image"),
                         "device": "default"}}
    g["7"] = {"class_type": "VAELoader", "inputs": {"vae_name": q["vae"]}}
    # 参照图节点 20..；无参照时可省略，但 images 必须存在（autogrow）
    images = {}
    for i, name in enumerate(ref_names):
        lid = str(20 + i)
        g[lid] = {"class_type": "LoadImage", "inputs": {"image": name}}
        images["image_%d" % (i + 1)] = [lid, 0]
    enc = {"class_type": "TextEncodeQwenImage21",
           "inputs": {"clip": ["6", 0], "prompt": job.get("prompt") or "",
                      "negative_prompt": job.get("negative") or "",
                      "resolution": res,
                      "vae": ["7", 0], "images": images}}
    g["8"] = enc
    g["9"] = {"class_type": "KSampler",
              "inputs": {"model": [cache_id, 0], "seed": seed,
                         "steps": int(q.get("step") or 4), "cfg": 1.0,
                         "sampler_name": "euler", "scheduler": "simple",
                         "positive": ["8", 0], "negative": ["8", 1],
                         "latent_image": ["8", 2], "denoise": 1.0}}
    g["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["7", 0]}}
    g["11"] = {"class_type": "SaveImage",
               "inputs": {"images": ["10", 0], "filename_prefix": "wb_qwen"}}
    return g


# ---------------------------------------------------------------- 工作流：H3

def build_h3_workflow(api, job):
    h = _hcfg(api)
    mode = job.get("h3_mode") or "i2v"
    if mode not in ("i2v", "t2v", "r2v"):
        raise MediaError("E_H3", "h3_mode 只能是 i2v/t2v/r2v")
    st_raw = job.get("steps")
    if st_raw is None or (isinstance(st_raw, str) and not st_raw.strip()):
        req_steps = int(h3_steps(api, mode, None))
    else:
        req_steps = _int_param(st_raw, "steps")
        if req_steps not in (4, 8):
            raise MediaError("E_RANGE", "steps=%s 超出允许范围（4 或 8）" % req_steps)
    if mode == "r2v":
        unet, lora, steps = h["unet_r2v"], h["lora_r2v"], 4
    else:
        unet = h["unet_i2v"]
        lora = h["lora_4"] if req_steps == 4 else h["lora_8"]
        steps = req_steps
    hloras = _validate_job_loras(api, "h3", job.get("loras"))
    seed = _int_param(job.get("seed"), "seed", 0)
    hi = h3_max_side(api)
    w = _int_param(job.get("width"), "width", h.get("width", 640))
    hgt = _int_param(job.get("height"), "height", h.get("height", 640))
    for nm, val in (("width", w), ("height", hgt)):
        if val < 256 or val > hi or val % 32 != 0:
            raise MediaError("E_RANGE", "%s=%s 不在已验证包络内（256..%d，32 的倍数）" % (nm, val, hi))
    d_lo, d_hi = h3_min_duration(api), h3_max_duration(api)
    dur_raw = job.get("duration")
    if dur_raw is None or (isinstance(dur_raw, str) and not dur_raw.strip()):
        dur = float(h.get("duration", 4))
    else:
        dur = _float_param(dur_raw, "duration")
    if dur < d_lo or dur > d_hi:
        raise MediaError("E_RANGE", "duration=%s 超出允许范围 %s..%s" % (dur, d_lo, d_hi))
    length = h3_frames(dur)
    len_raw = job.get("length")
    if len_raw not in (None, ""):
        lv = _int_param(len_raw, "length")
        if lv != length:
            raise MediaError("E_RANGE", "length=%s 与 duration 推导的 %s 不一致（忽略客户端 length）" % (lv, length))
    g = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": h["clip"], "type": h.get("clip_type", "minimax")}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": h["vae"]}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": h["audio_vae"]}},
    }
    src = "1"
    nxt = 30
    if lora:
        g[str(nxt)] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"model": [src, 0], "lora_name": lora, "strength_model": 1.0}}
        src = str(nxt); nxt += 1
    for it in hloras:
        g[str(nxt)] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"model": [src, 0], "lora_name": it["name"],
                                  "strength_model": float(it.get("strength", 1.0))}}
        src = str(nxt); nxt += 1
    g["5"] = {"class_type": "MiniMaxH3SigmaShift",
              "inputs": {"model": [src, 0], "shift_video": 12.0, "shift_audio": 3.0}}
    prompt = job.get("prompt") or ""
    ref_names = job.get("ref_names") or []
    if not isinstance(ref_names, list) or len(ref_names) > 1:
        raise MediaError("E_REF", "H3 参照图最多 1 张")
    if mode == "r2v":
        if not ref_names:
            raise MediaError("E_H3", "r2v 模式需要一张参照图")
        g["20"] = {"class_type": "LoadImage", "inputs": {"image": ref_names[0]}}
        g["6"] = {"class_type": "MiniMaxH3ReferenceToVideo",
                  "inputs": {"clip": ["2", 0], "vae": ["3", 0], "audio_vae": ["4", 0],
                             "prompt": prompt, "width": w, "height": hgt, "length": length,
                             "ref_image_size": "match",
                             "ref_images": {"ref_image_0": ["20", 0]}}}
    else:
        inp = {"clip": ["2", 0], "vae": ["3", 0], "prompt": prompt,
               "width": w, "height": hgt, "length": length}
        if mode == "i2v":
            if not ref_names:
                raise MediaError("E_H3", "i2v 模式需要一张首帧图")
            g["20"] = {"class_type": "LoadImage", "inputs": {"image": ref_names[0]}}
            inp["first_frame"] = ["20", 0]
        g["6"] = {"class_type": "MiniMaxH3ImageToVideo", "inputs": inp}
    g["7"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}}
    g["8"] = {"class_type": "KSampler",
              "inputs": {"model": ["5", 0], "seed": seed,
                         "steps": steps, "cfg": 1.0, "sampler_name": "euler",
                         "scheduler": "simple", "positive": ["6", 0],
                         "negative": ["7", 0], "latent_image": ["6", 1], "denoise": 1.0}}
    g["9"] = {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}}
    g["10"] = {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["8", 0], "vae": ["4", 0]}}
    g["11"] = {"class_type": "CreateVideo", "inputs": {"images": ["9", 0], "fps": 24, "audio": ["10", 0]}}
    g["12"] = {"class_type": "SaveVideo",
               "inputs": {"video": ["11", 0], "filename_prefix": "wb_h3_" + str(job.get("id") or "out"),
                          "format": "mp4", "codec": "h264", "encoding": "re-encode",
                          "crf": float(h.get("crf") or 24.0)}}
    return g


# ---------------------------------------------------------------- H3 运行

def _iter_output_files(entry):
    out = ((entry or {}).get("outputs") or {})
    for node_out in out.values():
        if not isinstance(node_out, dict):
            continue
        for key in ("images", "gifs", "videos", "animated", "files", "outputs", "result"):
            v = node_out.get(key)
            if isinstance(v, dict):
                v = [v]
            if not isinstance(v, list):
                continue
            for it in v:
                if isinstance(it, dict) and it.get("filename"):
                    yield it


def _pick_video(entry):
    for it in _iter_output_files(entry):
        fn = str(it.get("filename") or "")
        if fn.lower().endswith(VIDEO_EXTS):
            return it
    # 兜底：SaveVideo 可能把文件放在 "animated": [true] 的 images 里
    for it in _iter_output_files(entry):
        return it
    return None


def make_poster(mp4, out_png, fallback_ref=None):
    """抽第一帧做封面；失败依次退到参照图、灰底占位图。返回 True 真实抽帧。"""
    try:
        import cv2
        cap = cv2.VideoCapture(str(mp4))
        ok, frame = cap.read()
        cap.release()
        if ok and frame is not None:
            cv2.imwrite(str(out_png), frame)
            if os.path.isfile(out_png) and os.path.getsize(out_png) > 100:
                return True
    except Exception:
        pass
    if fallback_ref and os.path.isfile(fallback_ref):
        try:
            im = Image.open(fallback_ref).convert("RGB")
            im.save(out_png, "PNG")
            return False
        except Exception:
            pass
    try:
        Image.new("RGB", (640, 640), (32, 36, 44)).save(out_png, "PNG")
    except Exception:
        pass
    return False


async def _history(api, session, base, pid):
    try:
        async with session.get(base.rstrip("/") + "/history/" + pid,
                               timeout=aiohttp.ClientTimeout(total=15)) as r:
            if r.status != 200:
                return None
            d = await r.json()
    except Exception:
        return None
    return (d or {}).get(pid)


def _entry_error(entry):
    st = (entry or {}).get("status") or {}
    if st.get("status_str") == "error":
        try:
            return json.dumps(st.get("messages") or [], ensure_ascii=False)[:500]
        except Exception:
            return "H3 执行错误"
    return ""


def _log(api, msg):
    try:
        fn = getattr(api, "log", None)
        if callable(fn):
            fn(msg)
    except Exception:
        pass


async def cancel_prompt(api, base, prompt_id, timeout=20):
    """尽力让 ComfyUI 停止 prompt：删队列 → interrupt → 等终态/队列不含。

    返回 bool（是否确认终止）；任何异常吞掉并 log，不抛出（FIX-CONTRACT §3）。
    """
    if not base or not prompt_id:
        return False
    b = str(base).rstrip("/")
    pid = str(prompt_id)
    try:
        tmo = max(0.0, float(timeout if timeout is not None else 20))
    except Exception:
        tmo = 20.0
    deadline = time.time() + tmo
    confirmed = False
    try:
        async with aiohttp.ClientSession() as s:
            # 1) 未开始：从队列删除
            try:
                async with s.post(b + "/queue", json={"delete": [pid]},
                                  timeout=aiohttp.ClientTimeout(total=5)) as r:
                    await r.read()
            except Exception as e:
                _log(api, "cancel_prompt 删除队列 %s 失败：%r" % (pid, e))
            # 2) 执行中：interrupt（带 prompt_id；若该版本拒绝则退回空 body）
            try:
                async with s.post(b + "/interrupt", json={"prompt_id": pid},
                                  timeout=aiohttp.ClientTimeout(total=5)) as r:
                    await r.read()
                    if r.status >= 400:
                        raise RuntimeError("HTTP %d" % r.status)
            except Exception as e:
                try:
                    async with s.post(b + "/interrupt", json={},
                                      timeout=aiohttp.ClientTimeout(total=5)) as r:
                        await r.read()
                except Exception as e2:
                    _log(api, "cancel_prompt interrupt %s 失败：%r / %r" % (pid, e, e2))
            # 3) 轮询 history 终态 / queue 不含该 prompt
            while True:
                try:
                    hist = await _history(api, s, b, pid)
                    if hist:
                        st = (hist.get("status") or {}).get("status_str")
                        if _entry_error(hist) or st in ("success", "error"):
                            confirmed = True
                            break
                except Exception:
                    pass
                try:
                    async with s.get(b + "/queue",
                                     timeout=aiohttp.ClientTimeout(total=5)) as r:
                        d = await r.json()
                    ids = set()
                    for key in ("queue_running", "queue_pending"):
                        for item in (d or {}).get(key) or []:
                            if isinstance(item, (list, tuple)) and len(item) > 1:
                                ids.add(str(item[1]))
                            elif isinstance(item, dict) and item.get("prompt_id"):
                                ids.add(str(item["prompt_id"]))
                    if pid not in ids:
                        confirmed = True
                        break
                except Exception:
                    pass
                if time.time() >= deadline:
                    break
                await asyncio.sleep(0.3)
    except Exception as e:
        _log(api, "cancel_prompt %s 异常：%r" % (pid, e))
    if not confirmed:
        _log(api, "cancel_prompt 未能确认终止 pid=%s（timeout=%ss）" % (pid, timeout))
    return confirmed


async def _wait_h3(api, job, session, base, pid, wf, deadline):
    """WS 看进度；WS 不可用就轮询 history。返回 (entry, error)。"""
    cid = uuid.uuid4().hex
    node_kind = {k: (v.get("class_type") or "") for k, v in wf.items()}

    async def poll_once(entry=None):
        e = entry or await _history(api, session, base, pid)
        if not e:
            return None, None, False
        err = _entry_error(e)
        st = (e.get("status") or {}).get("status_str")
        if err or st in ("success", "error"):
            return e, (err or ("H3 执行失败" if st == "error" else "")), True
        return e, None, False

    try:
        ws_url = base.replace("http://", "ws://").replace("https://", "wss://") + "/ws?clientId=" + cid
        async with session.ws_connect(ws_url, heartbeat=20, timeout=aiohttp.ClientTimeout(total=max(30, deadline - time.time()))) as ws:
            while time.time() < deadline:
                if getattr(ws, "closed", False):
                    api.log("H3 WS 已关闭，改轮询 history")
                    break
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=8)
                except asyncio.TimeoutError:
                    e = await _history(api, session, base, pid)
                    if e:
                        err = _entry_error(e)
                        st = (e.get("status") or {}).get("status_str")
                        if err or st in ("success", "error"):
                            return e, (err or ("H3 执行失败" if st == "error" else ""))
                    continue
                if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING,
                                aiohttp.WSMsgType.ERROR):
                    api.log("H3 WS %s，改轮询 history" % (msg.type,))
                    break
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                except Exception:
                    continue
                t = d.get("type")
                v = d.get("data") or {}
                if t == "progress":
                    mx = v.get("max") or 0
                    if mx:
                        pct = int(85 * float(v.get("value") or 0) / mx)
                        job["progress"] = max(int(job.get("progress") or 0), pct)
                        job["message"] = "H3 采样 %s/%s" % (v.get("value"), mx)
                elif t == "executing":
                    node = v.get("node")
                    if node is None and v.get("prompt_id") == pid:
                        break
                    kind = node_kind.get(str(node), "")
                    if kind in ("VAEDecode", "VAEDecodeAudio"):
                        job["progress"] = max(int(job.get("progress") or 0), 88); job["message"] = "H3 解码视频/音频"
                    elif kind == "CreateVideo" or kind == "SaveVideo":
                        job["progress"] = max(int(job.get("progress") or 0), 94); job["message"] = "H3 封装视频"
                    elif kind in ("CLIPLoader", "UNETLoader", "LoraLoaderModelOnly", "VAELoader"):
                        job["message"] = "H3 加载模型"
                elif t in ("execution_error", "execution_interrupted"):
                    return None, "ComfyUI H3 报错：" + json.dumps(v, ensure_ascii=False)[:500]
                elif t == "execution_success" and v.get("prompt_id") == pid:
                    break
    except Exception as e:
        api.log("H3 WS 不可用（%r），改轮询 history" % (e,))
    # 等到 history 出现终态
    while time.time() < deadline:
        e = await _history(api, session, base, pid)
        if e:
            err = _entry_error(e)
            st = (e.get("status") or {}).get("status_str")
            if err or st in ("success", "error"):
                return e, (err or ("H3 执行失败" if st == "error" else ""))
        await asyncio.sleep(5)
    return None, "H3 超时"


async def _fail(api, job, msg):
    job.update({"state": "error", "error": str(msg), "message": "失败",
                "finished": time.time()})
    api._persist(job)
    api.log("H3 job %s 失败: %s" % (job.get("id"), msg))


def _h3_start_lock():
    """同一事件循环内共享的单次启动锁（按 loop 隔离，避免跨测试/多 loop 绑定）。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.Lock()
    lock = _H3_START_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _H3_START_LOCKS[loop] = lock
    return lock


async def _ensure_h3_ready(api, base, h):
    """探测 8191；未就绪则按 media.h3.start 单次拉起并等待（start_wait_sec 默认 240s）。

    * 无启动脚本 → 立即失败（不再空等 90-225s）；
    * 检查 _start_detached 返回值；失败抛 MediaError(E_H3)；
    * 同一事件循环内并发调用只拉起一次（后到者等锁后重新探测）。
    """
    if await _probe(base, timeout=5):
        return
    hs = h.get("start") or ""
    cmd = (Path(api.ROOT) / hs) if hs else None
    if cmd is None or not cmd.is_file():
        raise MediaError("E_H3", "H3 实例未启动（%s），且启动脚本不存在：%s" % (
            base, hs or "(media.h3.start 未配置)"))
    async with _h3_start_lock():
        if await _probe(base, timeout=3):
            return
        wait_sec = _float_param(h.get("start_wait_sec"), "start_wait_sec", 240.0)
        wait_sec = max(1.0, wait_sec)
        fn = getattr(api, "_start_detached", None)
        if not callable(fn):
            raise MediaError("E_H3", "自动启动 H3 失败：api._start_detached 不可用")
        _log(api, "H3 实例未启动，自动执行 %s（最多等待 %.0fs）" % (hs, wait_sec))
        try:
            started = await asyncio.to_thread(fn, str(cmd))
        except Exception as e:
            raise MediaError("E_H3", "自动启动 H3 失败（%s）：%r" % (hs, e))
        if not started:
            raise MediaError("E_H3", "自动启动 H3 失败：%s 返回 False（请查看 logs/h3.log）" % hs)
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            await asyncio.sleep(2)
            if await _probe(base, timeout=3):
                return
        raise MediaError(
            "E_H3",
            "H3 实例未启动（%s），自动启动 %s 后等待 %.0fs 仍未就绪（media.h3.start_wait_sec）；请查看 logs/h3.log"
            % (base, hs, wait_sec))


async def _cancel_and_free_h3(api, base, pid):
    """超时/取消/异常：先 interrupt+等终态，再 /free（必须在租约释放前完成）。"""
    try:
        ok = await cancel_prompt(api, base, pid, timeout=20)
        _log(api, "H3 prompt %s 取消%s" % (pid, "已确认终止" if ok else "未确认终止（已尝试）"))
    except Exception as e:
        _log(api, "H3 取消失败：%r" % (e,))
    try:
        ok_free = await free_engine(api, base, timeout=30)
        _log(api, "H3 /free %s -> %s" % (base, ok_free))
    except Exception as e:
        _log(api, "H3 /free 失败：%r" % (e,))


async def run_h3(api, job):
    """独立 8191 实例：提交/等结果/落 mp4/抽封面。

    2026-12-30：不再自取 _mutex_*（lead 的 GpuArbiter 在 run_image_job 外层包租约）；
    提交前过 api.vram_gate("h3")（旧 wb_api 无此函数时跳过并记日志）；超时/取消/
    异常先 cancel_prompt + /free 再返回/抛出；finally 不再提前放资源。
    """
    h = _hcfg(api)
    base = h["base"]
    timeout = int(h.get("timeout_sec") or 1800)
    t0 = time.time()
    # 1) 文本模型在跑就拒绝（8GB 同时放不下；arbiter 租约保证已停，这里是纵深）
    try:
        busy = await asyncio.to_thread(
            api._tasklist_running,
            ["llama-server.exe", "llama-cli.exe", "llama-completion.exe", "strata.exe", "strata-vision.exe"])
    except Exception:
        busy = set()
    if busy:
        await _fail(api, job, "文本模型进程正在占用显存（%s）。8GB 显存放不下 H3，请先切到影像模式/停止文本模型。" % ", ".join(sorted(busy)))
        return
    pid = None
    try:
        # 2) 把 8192/8193 上的权重卸掉（在租约内安全）
        await free_engine(api, api.CFG["comfy"]["base"], timeout=30)
        if h.get("free_base"):
            await free_engine(api, h["free_base"], timeout=10)
        await asyncio.sleep(1.0)
        # 3) 8191 未起则单次拉起（无脚本立即失败）
        await _ensure_h3_ready(api, base, h)
        # 4) 提交前显存闸门（lead 提供）
        gate = getattr(api, "vram_gate", None)
        if not callable(gate):
            _log(api, "api.vram_gate 不存在，跳过 H3 显存闸门（兼容旧 wb_api）")
        else:
            try:
                try:
                    res = gate("h3")
                except TypeError:
                    res = gate("h3", allowed_pids=None)
            except AttributeError as ge:
                _log(api, "api.vram_gate 内部 AttributeError（%r），跳过 H3 显存闸门" % (ge,))
                res = None
            if res is not None:
                if isinstance(res, tuple) and len(res) >= 2:
                    gok, gmsg = bool(res[0]), str(res[1])
                else:
                    gok, gmsg = bool(res), ""
                if not gok:
                    try:
                        await free_engine(api, base, timeout=30)
                    except Exception:
                        pass
                    await _fail(api, job, "显存闸门拒绝 H3：%s" % (gmsg or "资源不足"))
                    return
        # 5) 上传参考图 + 构造工作流（二次校验 loras/包络）
        await upload_refs(api, base, job)
        wf = build_h3_workflow(api, job)
        job.update({"state": "running", "message": "H3 提交中", "progress": max(1, int(job.get("progress") or 0)),
                    "started": job.get("started") or time.time()})
        api._persist(job)
        async with aiohttp.ClientSession() as s:
            async with s.post(base.rstrip("/") + "/prompt",
                              json={"prompt": wf, "client_id": uuid.uuid4().hex},
                              timeout=aiohttp.ClientTimeout(total=60)) as r:
                raw = await r.text()
                if r.status != 200:
                    await _fail(api, job, "H3 /prompt HTTP %d: %s" % (r.status, raw[:400]))
                    return
                data = json.loads(raw)
            pid = data.get("prompt_id")
            if not pid:
                await _fail(api, job, "H3 提交无 prompt_id：%s" % raw[:300])
                return
            job["prompt_id"] = pid
            job["message"] = "H3 生成中"
            api._persist(job)
            api.log("H3 job %s 已提交 pid=%s (%s %dx%d %d帧 steps=%d)" % (
                job["id"], pid, job.get("h3_mode"), job.get("width"), job.get("height"),
                int(job.get("length") or 0), int(job.get("steps") or 0)))
            entry, err = await _wait_h3(api, job, s, base, pid, wf, time.time() + timeout)
            if err or not entry:
                await _cancel_and_free_h3(api, base, pid)
                pid = None
                await _fail(api, job, err or "H3 无结果")
                return
            item = _pick_video(entry)
            if not item:
                await _fail(api, job, "H3 完成但找不到视频输出：%s" %
                            json.dumps((entry.get("outputs") or {}), ensure_ascii=False)[:300])
                return
            job["progress"] = max(int(job.get("progress") or 0), 96)
            job["message"] = "H3 下载视频"
            params = {"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                      "type": item.get("type", "output")}
            async with s.get(base.rstrip("/") + "/view", params=params,
                             timeout=aiohttp.ClientTimeout(total=180)) as r:
                if r.status != 200:
                    await _fail(api, job, "H3 下载视频失败 HTTP %d" % r.status)
                    return
                blob = await r.read()
        if not blob or len(blob) < 1000:
            await _fail(api, job, "H3 返回的视频为空")
            return
        vdir = _videos_dir(api)
        vid = vdir / (job["id"] + ".mp4")
        tmp = vid.with_suffix(".mp4.part")
        tmp.write_bytes(blob)
        tmp.replace(vid)
        poster = _images_dir(api) / (job["id"] + ".png")
        refs = job.get("ref_paths") or []
        real_poster = await asyncio.to_thread(make_poster, vid, poster, refs[0] if refs else None)
        job.update({"state": "done", "progress": 100, "message": "完成",
                    "finished": time.time(), "image_path": str(poster),
                    "poster_path": str(poster), "video_path": str(vid),
                    "video_bytes": len(blob), "poster_real": bool(real_poster)})
        meta = dict(job.get("meta") or {})
        meta.update({"task": meta.get("task"), "engine": "h3", "kind": "video"})
        job["meta"] = {k: v for k, v in meta.items() if v is not None}
        api._persist(job)
        api.log("H3 job %s 完成 %.1fs  mp4 %d bytes -> %s %s" % (
            job["id"], time.time() - (job.get("started") or t0), len(blob), vid.name,
            "（封面为真实首帧）" if real_poster else "（封面回退到输入参照图/占位图）"))
    except asyncio.CancelledError:
        if pid:
            await _cancel_and_free_h3(api, base, pid)
        else:
            try:
                await free_engine(api, base, timeout=30)
            except Exception:
                pass
        raise
    except MediaError as e:
        if pid:
            await _cancel_and_free_h3(api, base, pid)
        else:
            try:
                await free_engine(api, base, timeout=30)
            except Exception:
                pass
        await _fail(api, job, e.message)
    except Exception as e:
        if pid:
            await _cancel_and_free_h3(api, base, pid)
        else:
            try:
                await free_engine(api, base, timeout=30)
            except Exception:
                pass
        await _fail(api, job, "H3 异常：%s: %s" % (type(e).__name__, e))

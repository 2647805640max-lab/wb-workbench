# -*- coding: utf-8 -*-
"""影像后端离线测试（2026-12-29）：工作流构造 / 参数校验 / 持久化 / 视频取回。

约束：
  * 不调用真实 GPU / ComfyUI，不启动或重启任何服务；
  * 只读 config.json 与 workflows/moss_txt2img.json，所有运行期状态改写都在
    state/media_test/ 下的临时目录里（CFG._state/_images、临时 LoRA 根、临时 jobs.db）；
  * 不改 wb_api.py / media_gen.py / jobstore.py / config.json。

运行：
    python -m pytest tests\\test_media_gen_20261229.py -q
或：
    python -m unittest discover -s tests -p "test_media_gen_20261229.py" -v
"""
import asyncio
import atexit
import base64
import copy
import hashlib
import io
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

import py_compile

ROOT = Path(__file__).resolve().parent.parent
# 2026-12-30：测试工作目录放系统临时目录，不写生产 state（原为 state/media_test）。
WORK = Path(tempfile.mkdtemp(prefix="wb_media_test_"))
WORK.mkdir(parents=True, exist_ok=True)
atexit.register(shutil.rmtree, str(WORK), True)

# ---------------------------------------------------------------- 先 py_compile，再 import
_COMPILE_OUT = Path(tempfile.mkdtemp(prefix="compile_", dir=str(WORK)))
for _mod in ("wb_api.py", "media_gen.py", "jobstore.py"):
    py_compile.compile(str(ROOT / _mod), cfile=str(_COMPILE_OUT / (_mod + "c")), doraise=True)
shutil.rmtree(_COMPILE_OUT, ignore_errors=True)

import wb_api  # noqa: E402
import media_gen  # noqa: E402
import jobstore  # noqa: E402

from PIL import Image  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

REAL_CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
REAL_WORKFLOW = str((ROOT / REAL_CFG["comfy"]["workflow"]).resolve())


# ---------------------------------------------------------------- 公共工具

def _make_image_bytes(w=96, h=96, color=(120, 60, 200), mode="RGB", fmt="PNG"):
    im = Image.new(mode, (w, h), color)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


def _make_data_url(w=96, h=96, color=(120, 60, 200), mode="RGB", fmt="PNG"):
    raw = _make_image_bytes(w, h, color, mode, fmt)
    mime = "jpeg" if fmt.upper() in ("JPEG", "JPG") else fmt.lower()
    return "data:image/%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii")), raw


def _iter_refs(obj):
    """遍历工作流 inputs，产出所有 [node_id, output_idx] 引用。"""
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_refs(v)
    elif isinstance(obj, (list, tuple)):
        if (len(obj) == 2 and isinstance(obj[0], str) and len(obj[0]) > 0
                and obj[0].isdigit() and isinstance(obj[1], int)):
            yield obj
        else:
            for v in obj:
                yield from _iter_refs(v)


def _nodes_of(g, cls):
    return [(k, v) for k, v in g.items() if (v or {}).get("class_type") == cls]


class GraphAssertMixin:
    def assert_valid_graph(self, g):
        """每个节点 class_type/inputs 合法；所有 [id, idx] 引用指向存在的节点；无自环/环。"""
        self.assertTrue(g, "工作流不能为空")
        for nid, node in g.items():
            self.assertIsInstance(nid, str)
            self.assertIn("class_type", node, "节点 %s 缺 class_type" % nid)
            self.assertIn("inputs", node, "节点 %s 缺 inputs" % nid)
            self.assertIsInstance(node["inputs"], dict)
            for ref in _iter_refs(node["inputs"]):
                self.assertIn(ref[0], g, "节点 %s 引用了不存在的节点 %s" % (nid, ref[0]))
                self.assertNotEqual(ref[0], nid, "节点 %s 自引用" % nid)
        # 环检测（DFS）
        state = {}

        def visit(nid):
            state[nid] = 1
            for ref in _iter_refs((g[nid] or {}).get("inputs") or {}):
                st = state.get(ref[0], 0)
                self.assertNotEqual(st, 1, "工作流存在环：%s -> %s" % (nid, ref[0]))
                if st == 0:
                    visit(ref[0])
            state[nid] = 2

        for nid in g:
            if state.get(nid, 0) == 0:
                visit(nid)


class EnvMixin:
    """隔离配置：临时 state/images/refs/videos、临时 LoRA 根；只读真实 config。"""

    def _env_setup(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t_", dir=str(WORK)))
        self._old_cfg = wb_api.CFG
        cfg = copy.deepcopy(REAL_CFG)
        st = self.tmp / "state"
        (st / "images").mkdir(parents=True, exist_ok=True)
        cfg["_state"] = str(st)
        cfg["_images"] = str(st / "images")
        cfg["paths"] = dict(cfg.get("paths") or {})
        cfg["paths"]["state"] = str(st)
        cfg["paths"]["images"] = str(st / "images")
        cfg["comfy"] = dict(cfg.get("comfy") or {})
        cfg["comfy"]["workflow"] = REAL_WORKFLOW
        lr = self.tmp / "loras"
        for eng in ("moss", "qwen21", "h3"):
            (lr / eng).mkdir(parents=True, exist_ok=True)
        media = dict(cfg.get("media") or {})
        media["loras_roots"] = {k: [str(lr)] for k in ("moss", "qwen21", "h3")}
        media["qwen"] = dict(media.get("qwen") or {})
        media["h3"] = dict(media.get("h3") or {})
        cfg["media"] = media
        wb_api.CFG = cfg
        self.cfg = cfg
        self.state = st
        self.loras_root = lr
        # LIFO：先恢复 CFG，再删临时目录
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(lambda: setattr(wb_api, "CFG", self._old_cfg))

    def _make_lora(self, relpath, engine=None):
        """在临时 LoRA 根下创建占位文件（_lora_exists 只看文件是否存在）。"""
        p = self.loras_root / relpath.replace("\\", "/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"stub-lora")
        return p

    def _setup_temp_db(self):
        self._old_db_path = jobstore.DB_PATH
        jobstore.DB_PATH = self.tmp / "jobs.db"
        self.addCleanup(lambda: setattr(jobstore, "DB_PATH", self._old_db_path))
        jobstore.init()

    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(lambda: setattr(obj, name, old))


# ---------------------------------------------------------------- Qwen 工作流

class QwenWorkflowTests(EnvMixin, GraphAssertMixin, unittest.TestCase):
    setUp = EnvMixin._env_setup
    tearDown = lambda self: None

    def _job(self, **kw):
        j = {"id": "0123456789ab", "prompt": "a cat", "negative": "blurry",
             "seed": 42, "resolution": 1024, "ref_names": [], "loras": []}
        j.update(kw)
        return j

    def test_default_4step_cfg1_euler_simple_no_refs(self):
        q = media_gen._qcfg(wb_api)
        self.assertEqual(q.get("step"), 4, "Qwen 默认步数必须是 4")
        g = media_gen.build_qwen_workflow(wb_api, self._job())
        self.assert_valid_graph(g)

        self.assertEqual(g["1"]["class_type"], "UNETLoader")
        self.assertEqual(g["1"]["inputs"]["unet_name"], q["unet"])
        # 固定节点
        self.assertEqual(g["6"]["class_type"], "CLIPLoader")
        self.assertEqual(g["6"]["inputs"]["clip_name"], q["clip"])
        self.assertEqual(g["6"]["inputs"]["type"], q.get("clip_type", "qwen_image"))
        self.assertEqual(g["7"]["class_type"], "VAELoader")
        self.assertEqual(g["7"]["inputs"]["vae_name"], q["vae"])

        # 加速 LoRA 在 UNET 后，Cache 在链尾，KSampler 吃 Cache
        self.assertIn("30", g)
        self.assertEqual(g["30"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["30"]["inputs"]["lora_name"], q["accel"])
        self.assertEqual(g["30"]["inputs"]["model"], ["1", 0])
        self.assertEqual(g["30"]["inputs"]["strength_model"], 1.0)
        self.assertEqual(g["5"]["class_type"], "QwenImage21Cache")
        self.assertEqual(g["5"]["inputs"]["model"], ["30", 0])

        ks = g["9"]["inputs"]
        self.assertEqual(g["9"]["class_type"], "KSampler")
        self.assertEqual(g["9"]["inputs"]["model"], ["5", 0])
        self.assertEqual(ks["steps"], 4)
        self.assertEqual(ks["cfg"], 1.0)
        self.assertEqual(ks["sampler_name"], "euler")
        self.assertEqual(ks["scheduler"], "simple")
        self.assertEqual(ks["seed"], 42)
        self.assertEqual(ks["denoise"], 1.0)
        self.assertEqual(ks["positive"], ["8", 0])
        self.assertEqual(ks["negative"], ["8", 1])
        self.assertEqual(ks["latent_image"], ["8", 2])

        enc = g["8"]["inputs"]
        self.assertEqual(g["8"]["class_type"], "TextEncodeQwenImage21")
        self.assertEqual(enc["clip"], ["6", 0])
        self.assertEqual(enc["vae"], ["7", 0])
        self.assertEqual(enc["prompt"], "a cat")
        self.assertEqual(enc["negative_prompt"], "blurry")
        self.assertEqual(enc["resolution"], 1024)
        # 无 refs：images 必须存在且为空；不应生成 LoadImage / 20.. 节点
        self.assertEqual(enc["images"], {})
        self.assertEqual(_nodes_of(g, "LoadImage"), [])
        self.assertNotIn("20", g)

        self.assertEqual(g["10"]["class_type"], "VAEDecode")
        self.assertEqual(g["10"]["inputs"], {"samples": ["9", 0], "vae": ["7", 0]})
        self.assertEqual(g["11"]["class_type"], "SaveImage")
        self.assertEqual(g["11"]["inputs"]["images"], ["10", 0])
        self.assertEqual(g["11"]["inputs"]["filename_prefix"], "wb_qwen")

    def test_refs_image_keys_and_no_node_collision(self):
        names = ["ref_a.png", "ref_b.png", "ref_c.png", "ref_d.png"]
        g = media_gen.build_qwen_workflow(wb_api, self._job(ref_names=names))
        self.assert_valid_graph(g)
        enc = g["8"]["inputs"]
        self.assertEqual(list(enc["images"].keys()), ["image_1", "image_2", "image_3", "image_4"])
        self.assertEqual(enc["images"]["image_1"], ["20", 0])
        self.assertEqual(enc["images"]["image_2"], ["21", 0])
        self.assertEqual(enc["images"]["image_3"], ["22", 0])
        self.assertEqual(enc["images"]["image_4"], ["23", 0])
        for i, name in enumerate(names):
            nid = str(20 + i)
            self.assertEqual(g[nid]["class_type"], "LoadImage")
            self.assertEqual(g[nid]["inputs"], {"image": name})
        # 固定节点类没被 LoadImage / LoRA 覆盖
        self.assertEqual(g["1"]["class_type"], "UNETLoader")
        self.assertEqual(g["5"]["class_type"], "QwenImage21Cache")
        self.assertEqual(g["6"]["class_type"], "CLIPLoader")
        self.assertEqual(g["7"]["class_type"], "VAELoader")
        self.assertEqual(g["8"]["class_type"], "TextEncodeQwenImage21")
        self.assertEqual(g["9"]["class_type"], "KSampler")
        self.assertEqual(g["10"]["class_type"], "VAEDecode")
        self.assertEqual(g["11"]["class_type"], "SaveImage")
        # 4 张 refs + 默认加速：20..23 不与 30+ / 5..11 撞号
        self.assertEqual(set(g.keys()) - {"1", "5", "6", "7", "8", "9", "10", "11",
                                           "20", "21", "22", "23", "30"}, set())

    def test_lora_chain_unet_accel_user1_user2_cache_ksampler(self):
        self._make_lora(r"qwen21\user1.safetensors")
        self._make_lora(r"qwen21\user2.safetensors")
        l1 = {"name": r"qwen21\user1.safetensors", "strength": 0.5}
        l2 = {"name": r"qwen21\user2.safetensors", "strength": 1.25}
        g = media_gen.build_qwen_workflow(wb_api, self._job(loras=[l1, l2], ref_names=["r.png"]))
        self.assert_valid_graph(g)
        q = media_gen._qcfg(wb_api)
        self.assertEqual(g["31"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["31"]["inputs"]["lora_name"], l1["name"])
        self.assertEqual(g["31"]["inputs"]["strength_model"], 0.5)
        self.assertEqual(g["31"]["inputs"]["model"], ["30", 0])
        self.assertEqual(g["32"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["32"]["inputs"]["lora_name"], l2["name"])
        self.assertEqual(g["32"]["inputs"]["strength_model"], 1.25)
        self.assertEqual(g["32"]["inputs"]["model"], ["31", 0])
        self.assertEqual(g["30"]["inputs"]["lora_name"], q["accel"])
        self.assertEqual(g["5"]["inputs"]["model"], ["32", 0])
        self.assertEqual(g["9"]["inputs"]["model"], ["5", 0])
        # 链顺序：UNET(1) -> 30 -> 31 -> 32 -> Cache(5) -> KSampler(9)
        self.assertEqual(g["31"]["inputs"]["model"], ["30", 0])
        self.assertEqual(g["32"]["inputs"]["model"], ["31", 0])

    def test_accel_disabled_starts_user_lora_at_30(self):
        self._make_lora(r"qwen21\user1.safetensors")
        q = dict(media_gen._qcfg(wb_api))
        q["accel"] = ""
        self.cfg["media"]["qwen"] = q
        g = media_gen.build_qwen_workflow(
            wb_api, self._job(loras=[{"name": r"qwen21\user1.safetensors", "strength": 0.8}]))
        self.assert_valid_graph(g)
        self.assertEqual(g["30"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["30"]["inputs"]["lora_name"], r"qwen21\user1.safetensors")
        self.assertEqual(g["30"]["inputs"]["model"], ["1", 0])
        self.assertEqual(g["5"]["inputs"]["model"], ["30", 0])
        self.assertEqual(_nodes_of(g, "LoraLoaderModelOnly"), [("30", g["30"])])

    def test_seed_zero_and_default_resolution(self):
        q = dict(media_gen._qcfg(wb_api))
        g = media_gen.build_qwen_workflow(wb_api, self._job(seed=0, resolution=None))
        self.assertEqual(g["9"]["inputs"]["seed"], 0)
        self.assertEqual(g["8"]["inputs"]["resolution"], int(q.get("resolution") or 1024))


# ---------------------------------------------------------------- H3 工作流

class H3WorkflowTests(EnvMixin, GraphAssertMixin, unittest.TestCase):
    setUp = EnvMixin._env_setup
    tearDown = lambda self: None

    def _job(self, **kw):
        j = {"id": "abcdef012345", "prompt": "walking", "seed": 7,
             "width": 640, "height": 640, "duration": 4, "h3_mode": "i2v",
             "ref_names": ["ref_a.png"], "loras": []}
        j.update(kw)
        return j

    def _assert_common(self, g, h, steps, length):
        # 加载器
        self.assertEqual(g["2"]["class_type"], "CLIPLoader")
        self.assertEqual(g["2"]["inputs"]["clip_name"], h["clip"])
        self.assertEqual(g["2"]["inputs"]["type"], h.get("clip_type", "minimax"))
        self.assertEqual(g["3"]["class_type"], "VAELoader")
        self.assertEqual(g["3"]["inputs"]["vae_name"], h["vae"])
        self.assertEqual(g["4"]["class_type"], "VAELoader")
        self.assertEqual(g["4"]["inputs"]["vae_name"], h["audio_vae"])
        # SigmaShift / KSampler
        self.assertEqual(g["5"]["class_type"], "MiniMaxH3SigmaShift")
        self.assertEqual(g["5"]["inputs"]["shift_video"], 12.0)
        self.assertEqual(g["5"]["inputs"]["shift_audio"], 3.0)
        ks = g["8"]["inputs"]
        self.assertEqual(g["8"]["class_type"], "KSampler")
        self.assertEqual(ks["steps"], steps)
        self.assertEqual(ks["cfg"], 1.0)
        self.assertEqual(ks["sampler_name"], "euler")
        self.assertEqual(ks["scheduler"], "simple")
        self.assertEqual(ks["seed"], 7)
        self.assertEqual(ks["denoise"], 1.0)
        self.assertEqual(ks["positive"], ["6", 0])
        self.assertEqual(ks["negative"], ["7", 0])
        self.assertEqual(ks["latent_image"], ["6", 1])
        # 负向文本编码
        self.assertEqual(g["7"]["class_type"], "CLIPTextEncode")
        self.assertEqual(g["7"]["inputs"]["clip"], ["2", 0])
        self.assertEqual(g["7"]["inputs"]["text"], "")
        # 双 VAE 解码
        self.assertEqual(g["9"]["class_type"], "VAEDecode")
        self.assertEqual(g["9"]["inputs"], {"samples": ["8", 0], "vae": ["3", 0]})
        self.assertEqual(g["10"]["class_type"], "VAEDecodeAudio")
        self.assertEqual(g["10"]["inputs"], {"samples": ["8", 0], "vae": ["4", 0]})
        self.assertEqual(g["11"]["class_type"], "CreateVideo")
        self.assertEqual(g["11"]["inputs"], {"images": ["9", 0], "fps": 24, "audio": ["10", 0]})
        self.assertEqual(g["12"]["class_type"], "SaveVideo")
        sv = g["12"]["inputs"]
        self.assertEqual(sv["video"], ["11", 0])
        self.assertEqual(sv["filename_prefix"], "wb_h3_abcdef012345")
        self.assertEqual(sv["format"], "mp4")
        self.assertEqual(sv["codec"], "h264")
        self.assertEqual(sv["encoding"], "re-encode")
        self.assertEqual(sv["crf"], float(h.get("crf") or 24.0))

    def test_i2v_step4_uses_fl2va_lora4_and_first_frame(self):
        h = media_gen._hcfg(wb_api)
        g = media_gen.build_h3_workflow(wb_api, self._job(steps=4))
        self.assert_valid_graph(g)
        self.assertEqual(g["1"]["inputs"]["unet_name"], h["unet_i2v"])
        self.assertEqual(g["30"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_4"])
        self.assertEqual(g["30"]["inputs"]["model"], ["1", 0])
        self.assertEqual(g["5"]["inputs"]["model"], ["30", 0])
        self.assertEqual(g["8"]["inputs"]["model"], ["5", 0])
        self.assertEqual(g["20"]["class_type"], "LoadImage")
        self.assertEqual(g["20"]["inputs"], {"image": "ref_a.png"})
        self.assertEqual(g["6"]["class_type"], "MiniMaxH3ImageToVideo")
        inp = g["6"]["inputs"]
        self.assertEqual(inp["first_frame"], ["20", 0])
        self.assertEqual(inp["clip"], ["2", 0])
        self.assertEqual(inp["vae"], ["3", 0])
        self.assertEqual(inp["prompt"], "walking")
        self.assertEqual(inp["width"], 640)
        self.assertEqual(inp["height"], 640)
        self.assertEqual(inp["length"], 107)       # duration=4
        self.assertNotIn("ref_images", inp)
        self._assert_common(g, h, 4, 107)

    def test_i2v_step8_uses_lora8(self):
        h = media_gen._hcfg(wb_api)
        g = media_gen.build_h3_workflow(wb_api, self._job(steps=8))
        self.assert_valid_graph(g)
        self.assertEqual(g["1"]["inputs"]["unet_name"], h["unet_i2v"])
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_8"])
        self.assertEqual(g["8"]["inputs"]["steps"], 8)
        self._assert_common(g, h, 8, 107)

    def test_i2v_default_steps_uses_config_default(self):
        h = media_gen._hcfg(wb_api)
        default = int(h.get("default_steps") or 8)
        self.assertIn(default, (4, 8))
        g = media_gen.build_h3_workflow(wb_api, self._job())
        self.assert_valid_graph(g)
        self.assertEqual(g["8"]["inputs"]["steps"], default)
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_4"] if default == 4 else h["lora_8"])
        self._assert_common(g, h, default, 107)

    def test_t2v_has_no_first_frame_and_no_load_image(self):
        h = media_gen._hcfg(wb_api)
        g = media_gen.build_h3_workflow(wb_api, self._job(h3_mode="t2v", ref_names=[], steps=4))
        self.assert_valid_graph(g)
        inp = g["6"]["inputs"]
        self.assertEqual(g["6"]["class_type"], "MiniMaxH3ImageToVideo")
        self.assertNotIn("first_frame", inp)
        self.assertNotIn("20", g)
        self.assertEqual(_nodes_of(g, "LoadImage"), [])
        self.assertEqual(inp["length"], 107)
        self.assertEqual(g["1"]["inputs"]["unet_name"], h["unet_i2v"])
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_4"])
        self._assert_common(g, h, 4, 107)

    def test_r2v_ref2va_forced_4step_and_ref_images(self):
        h = media_gen._hcfg(wb_api)
        g = media_gen.build_h3_workflow(wb_api, self._job(h3_mode="r2v", steps=8))
        self.assert_valid_graph(g)
        self.assertEqual(g["1"]["inputs"]["unet_name"], h["unet_r2v"])
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_r2v"])
        self.assertEqual(g["30"]["inputs"]["model"], ["1", 0])
        self.assertEqual(g["5"]["inputs"]["model"], ["30", 0])
        self.assertEqual(g["20"]["class_type"], "LoadImage")
        self.assertEqual(g["20"]["inputs"], {"image": "ref_a.png"})
        self.assertEqual(g["6"]["class_type"], "MiniMaxH3ReferenceToVideo")
        inp = g["6"]["inputs"]
        self.assertEqual(inp["ref_images"], {"ref_image_0": ["20", 0]})
        self.assertEqual(inp["ref_image_size"], "match")
        self.assertEqual(inp["audio_vae"], ["4", 0])
        self.assertEqual(inp["clip"], ["2", 0])
        self.assertEqual(inp["vae"], ["3", 0])
        self.assertNotIn("first_frame", inp)
        self.assertEqual(inp["length"], 107)
        # r2v 即使请求 8 步也强制 4 步
        self.assertEqual(g["8"]["inputs"]["steps"], 4)
        self._assert_common(g, h, 4, 107)

    def test_length_grid_3_4_5_and_explicit_override(self):
        self.assertEqual(media_gen.h3_frames(3), 73)
        self.assertEqual(media_gen.h3_frames(4), 107)
        self.assertEqual(media_gen.h3_frames(5), 124)
        for dur, expect in ((3, 73), (4, 107), (5, 124)):
            with self.subTest(duration=dur):
                g = media_gen.build_h3_workflow(
                    wb_api, self._job(duration=dur, ref_names=["r.png"], steps=4))
                self.assertEqual(g["6"]["inputs"]["length"], expect)
                self.assertEqual(expect % 17, 5)
        # 2026-12-30 新契约：length 由 duration 经 h3_frames 推导（忽略客户端 length），
        # 显式传不一致的 length 不再优先，二次校验直接 E_RANGE。
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.build_h3_workflow(wb_api, self._job(duration=5, length=55, ref_names=["r.png"]))
        self.assertEqual(cm.exception.code, "E_RANGE")
        self.assertEqual(cm.exception.status, 400)
        for dur in (1, 2, 3, 4, 5, 10):
            self.assertEqual(media_gen.h3_frames(dur) % 17, 5)
            self.assertGreaterEqual(media_gen.h3_frames(dur), 5)

    def test_user_loras_follow_preset_lora(self):
        self._make_lora(r"h3\u1.safetensors")
        self._make_lora(r"h3\u2.safetensors")
        h = media_gen._hcfg(wb_api)
        l1 = {"name": r"h3\u1.safetensors", "strength": 0.75}
        l2 = {"name": r"h3\u2.safetensors", "strength": 1.0}
        g = media_gen.build_h3_workflow(wb_api, self._job(steps=4, loras=[l1, l2]))
        self.assert_valid_graph(g)
        self.assertEqual(g["30"]["inputs"]["lora_name"], h["lora_4"])
        self.assertEqual(g["31"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["31"]["inputs"]["lora_name"], l1["name"])
        self.assertEqual(g["31"]["inputs"]["strength_model"], 0.75)
        self.assertEqual(g["31"]["inputs"]["model"], ["30", 0])
        self.assertEqual(g["32"]["inputs"]["lora_name"], l2["name"])
        self.assertEqual(g["32"]["inputs"]["strength_model"], 1.0)
        self.assertEqual(g["32"]["inputs"]["model"], ["31", 0])
        self.assertEqual(g["5"]["inputs"]["model"], ["32", 0])
        self.assertEqual(g["8"]["inputs"]["model"], ["5", 0])

    def test_missing_refs_and_invalid_mode_raise_media_error(self):
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.build_h3_workflow(wb_api, self._job(h3_mode="i2v", ref_names=[]))
        self.assertEqual(cm.exception.code, "E_H3")
        self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.build_h3_workflow(wb_api, self._job(h3_mode="r2v", ref_names=[]))
        self.assertEqual(cm.exception.code, "E_H3")
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.build_h3_workflow(wb_api, self._job(h3_mode="x2v"))
        self.assertEqual(cm.exception.code, "E_H3")
        # t2v 不需要参照图
        g = media_gen.build_h3_workflow(wb_api, self._job(h3_mode="t2v", ref_names=[]))
        self.assertNotIn("20", g)

    def test_h3_steps_normalization(self):
        default = int(media_gen._hcfg(wb_api).get("default_steps") or 8)
        self.assertEqual(media_gen.h3_steps(wb_api, "r2v", 8), 4)
        self.assertEqual(media_gen.h3_steps(wb_api, "r2v", None), 4)
        self.assertEqual(media_gen.h3_steps(wb_api, "i2v", 4), 4)
        self.assertEqual(media_gen.h3_steps(wb_api, "i2v", "8"), 8)
        self.assertEqual(media_gen.h3_steps(wb_api, "i2v", None), default)
        self.assertEqual(media_gen.h3_steps(wb_api, "t2v", 5), default)
        self.assertEqual(media_gen.h3_steps(wb_api, "i2v", "abc"), default)
        self.assertEqual(media_gen.h3_steps(wb_api, "i2v", 0), default)


# ---------------------------------------------------------------- 参数校验

class ValidationTests(EnvMixin, unittest.TestCase):
    setUp = EnvMixin._env_setup
    tearDown = lambda self: None

    def test_norm_engine_aliases(self):
        cases = {
            None: "moss", "": "moss", "   ": "moss", "moss": "moss",
            "MOSS-Image": "moss", "moss_image": "moss", "mossimage": "moss",
            "qwen21": "qwen21", "QWEN": "qwen21", "qwen2.1": "qwen21",
            "qwen2.1-image": "qwen21", "qwen-image-2.1": "qwen21",
            "qwen_image_2_1": "qwen21", "qwen21-image": "qwen21",
            "h3": "h3", "minimax": "h3", "minimaxh3": "h3", "minimax-h3": "h3",
            "minimax_h3": "h3", "minimaxh3video": "h3",
        }
        for raw, expect in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(media_gen.norm_engine(raw), expect)
        for bad in ("sdxl", "qwen3", "h4", "moss2", "flux", 123):
            self.assertIsNone(media_gen.norm_engine(bad), "未知引擎必须返回 None：%r" % (bad,))

    def test_normalize_loras_valid_forms_and_strength_clamp(self):
        self._make_lora(r"qwen21\ok.safetensors")
        self._make_lora(r"qwen21_nsfw\ok2.safetensors")
        self._make_lora(r"qwen21\third.safetensors")
        out = media_gen.normalize_loras(wb_api, "qwen21", [
            "qwen21/ok.safetensors",                                   # 字符串 + "/" 归一
            {"name": r"qwen21_nsfw\ok2.safetensors", "strength": 0.75},
            {"name": r"qwen21\third.safetensors", "strength": 9},       # clamp 到 1.5
        ])
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0], {"name": r"qwen21\ok.safetensors", "strength": 1.0})
        self.assertEqual(out[1], {"name": r"qwen21_nsfw\ok2.safetensors", "strength": 0.75})
        self.assertEqual(out[2]["strength"], 1.5)
        out2 = media_gen.normalize_loras(wb_api, "qwen21", [
            {"name": r"qwen21\ok.safetensors", "strength": -3}])
        self.assertEqual(out2[0]["strength"], 0.0)
        # 未传 raw
        self.assertEqual(media_gen.normalize_loras(wb_api, "qwen21", None), [])
        self.assertEqual(media_gen.normalize_loras(wb_api, "qwen21", []), [])

    def _assert_lora_error(self, engine, raw, code="E_LORA"):
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.normalize_loras(wb_api, engine, raw)
        self.assertEqual(cm.exception.code, code, "raw=%r" % (raw,))
        self.assertEqual(cm.exception.status, 400)
        return cm.exception

    def test_normalize_loras_rejects_traversal_and_absolute_paths(self):
        self._make_lora(r"qwen21\ok.safetensors")
        # 根目录外的真实文件：不能借相对路径读出去
        (self.tmp / "secret.safetensors").write_bytes(b"secret")
        for bad in (
            r"..\secret.safetensors",
            r"qwen21\..\..\secret.safetensors",
            r"qwen21/../../secret.safetensors",
            r"C:\Windows\win.ini",
            r"\abs.safetensors",
            "qwen21\\..\\ok.safetensors",
            "qwen21\\bad:name.safetensors",
            "",
            "   ",
        ):
            with self.subTest(name=bad):
                self._assert_lora_error("qwen21", [bad])

    def test_normalize_loras_rejects_more_than_3_and_bad_shapes(self):
        names = []
        for i in range(4):
            rel = "qwen21\\u%d.safetensors" % i
            self._make_lora(rel)
            names.append(rel)
        self._assert_lora_error("qwen21", names[:4])
        self._assert_lora_error("qwen21", "not-a-list")
        self._assert_lora_error("qwen21", {"name": names[0]})
        self._assert_lora_error("qwen21", [123])
        self._assert_lora_error("qwen21", [{"strength": 0.5}])
        self._assert_lora_error("qwen21", [{"name": ""}])
        # 3 个合法
        self.assertEqual(len(media_gen.normalize_loras(wb_api, "qwen21", names[:3])), 3)

    def test_normalize_loras_rejects_wrong_prefix_missing_and_accel(self):
        self._make_lora(r"qwen21\ok.safetensors")
        self._make_lora(r"moss\MossM4lfoid.qkvsplit.safetensors")
        self._make_lora(r"h3\user.safetensors")
        # 加速 LoRA 即使文件存在也不能当作用户 LoRA 传入
        accel = media_gen._qcfg(wb_api)["accel"]
        self._make_lora(accel)
        self._assert_lora_error("qwen21", [accel])
        for accel_name in media_gen.MOSS_ACCEL_NAMES:
            self._make_lora(accel_name)
            self._assert_lora_error("moss", [accel_name])
        h = media_gen._hcfg(wb_api)
        for key in ("lora_4", "lora_8", "lora_r2v"):
            self._make_lora(h[key])
            self._assert_lora_error("h3", [h[key]])
        # 引擎前缀不匹配
        self._assert_lora_error("qwen21", [r"moss\MossM4lfoid.qkvsplit.safetensors"])
        self._assert_lora_error("qwen21", [r"h3\user.safetensors"])
        self._assert_lora_error("moss", [r"qwen21\ok.safetensors"])
        self._assert_lora_error("h3", [r"qwen21\ok.safetensors"])
        # 文件不存在
        self._assert_lora_error("qwen21", [r"qwen21\missing.safetensors"])
        # 合法用户 LoRA
        self.assertEqual(media_gen.normalize_loras(
            wb_api, "h3", [r"h3\user.safetensors"]),
            [{"name": r"h3\user.safetensors", "strength": 1.0}])
        self.assertEqual(media_gen.normalize_loras(
            wb_api, "moss", [r"moss\MossM4lfoid.qkvsplit.safetensors"]),
            [{"name": r"moss\MossM4lfoid.qkvsplit.safetensors", "strength": 1.0}])
        self.assertEqual(media_gen.normalize_loras(
            wb_api, "qwen21", [r"qwen21\ok.safetensors"]),
            [{"name": r"qwen21\ok.safetensors", "strength": 1.0}])

    def _assert_ref_error(self, body, **kw):
        with self.assertRaises(media_gen.MediaError) as cm:
            media_gen.decode_refs(wb_api, body, **kw)
        self.assertEqual(cm.exception.code, "E_REF")
        self.assertEqual(cm.exception.status, 400)
        return cm.exception

    def test_decode_refs_data_url_returns_png_id_and_dims(self):
        url, raw = _make_data_url(96, 80, (10, 20, 30))
        body = {"refs": [url]}
        before = copy.deepcopy(body)
        refs = media_gen.decode_refs(wb_api, body, max_refs=4)
        self.assertEqual(body, before, "decode_refs 不应修改 body")
        self.assertEqual(len(refs), 1)
        rid = hashlib.sha256(raw).hexdigest()[:16]
        self.assertEqual(refs[0]["id"], rid)
        p = Path(refs[0]["path"])
        self.assertEqual(p.parent.resolve(), (self.state / "refs").resolve())
        self.assertEqual(p.name, rid + ".png")
        self.assertTrue(p.is_file())
        self.assertEqual((refs[0]["w"], refs[0]["h"]), (96, 80))
        with Image.open(p) as im:
            self.assertEqual(im.size, (96, 80))
            self.assertEqual(im.mode, "RGB")
            self.assertEqual(im.format, "PNG")
        # 相同内容第二次调用复用同一文件/id
        refs2 = media_gen.decode_refs(wb_api, {"ref": url}, max_refs=4)
        self.assertEqual(refs2[0]["id"], rid)
        self.assertEqual(refs2[0]["path"], refs[0]["path"])
        self.assertEqual(len(list((self.state / "refs").glob("*.png"))), 1)

    def test_decode_refs_duplicate_dataurl_is_deduped(self):
        url, raw = _make_data_url(96, 96, (1, 2, 3))
        refs = media_gen.decode_refs(wb_api, {"refs": [url, url]}, max_refs=4)
        self.assertEqual(len(refs), 1,
                         "重复 dataURL 应去重为 1 张，实际返回 %d 条（%s）"
                         % (len(refs), [r["id"] for r in refs]))
        self.assertEqual(len(list((self.state / "refs").glob("*.png"))), 1)

    def test_decode_refs_more_than_max_rejected(self):
        items = []
        for i in range(5):
            url, _ = _make_data_url(72, 72, (10 + i, 20, 30))
            items.append(url)
        self._assert_ref_error({"refs": items}, max_refs=4)
        # H3 单图上限
        self._assert_ref_error({"refs": items[:2]}, max_refs=1, required=True)

    def test_decode_refs_bad_image_and_bad_shapes_rejected(self):
        good, _ = _make_data_url(96, 96, (9, 9, 9))
        self._assert_ref_error({"refs": ["data:image/png;base64," + base64.b64encode(b"not-an-image").decode()]})
        self._assert_ref_error({"refs": ["data:text/plain;base64," + good.split(",", 1)[1]]})
        self._assert_ref_error({"refs": ["data:image/png;base64,@@@@"]})
        self._assert_ref_error({"refs": [""]})
        self._assert_ref_error({"refs": [None]})
        self._assert_ref_error({"refs": [123]})
        self._assert_ref_error({"refs": "not-a-list"})
        self._assert_ref_error({"prompt": "no refs"}, required=True)
        self._assert_ref_error({"refs": []}, required=True)
        # 空数组且非必填 → []
        self.assertEqual(media_gen.decode_refs(wb_api, {"refs": []}), [])
        # 真实图片后面跟坏图 → 整体抛错（不能部分成功）
        self._assert_ref_error({"refs": [good, "data:image/png;base64,AAAA"]})

    def test_decode_refs_large_image_downscaled_and_rgba_to_rgb(self):
        url, raw = _make_data_url(2000, 1000, (200, 100, 50))
        refs = media_gen.decode_refs(wb_api, {"refs": [url]}, max_refs=4)
        self.assertEqual((refs[0]["w"], refs[0]["h"]), (2000, 1000), "返回的是原图尺寸")
        with Image.open(refs[0]["path"]) as im:
            self.assertEqual(im.size, (1600, 800), "落盘图最长边应缩到 1600")
            self.assertEqual(im.mode, "RGB")
        self.assertEqual(refs[0]["id"], hashlib.sha256(raw).hexdigest()[:16])
        # 64x64 边界可通过；RGBA 转 RGB
        url_rgba, _ = _make_data_url(64, 64, (1, 2, 3, 128), mode="RGBA")
        refs_rgba = media_gen.decode_refs(wb_api, {"refs": [url_rgba]}, max_refs=4)
        with Image.open(refs_rgba[0]["path"]) as im:
            self.assertEqual(im.size, (64, 64))
            self.assertEqual(im.mode, "RGB")

    def test_decode_refs_plain_base64_without_prefix_accepted(self):
        raw = _make_image_bytes(96, 96, (5, 6, 7))
        b64 = base64.b64encode(raw).decode()
        refs = media_gen.decode_refs(wb_api, {"refs": [b64]}, max_refs=4)
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["id"], hashlib.sha256(raw).hexdigest()[:16])

    def test_ref_is_valid(self):
        url, _ = _make_data_url()
        ref = media_gen.decode_refs(wb_api, {"refs": [url]})[0]
        self.assertTrue(media_gen.ref_is_valid(ref["path"]))
        self.assertFalse(media_gen.ref_is_valid(str(self.state / "refs" / "missing.png")))
        self.assertFalse(media_gen.ref_is_valid(None))
        self.assertFalse(media_gen.ref_is_valid(""))


# ---------------------------------------------------------------- jobstore / job_public

class JobstoreMetaTests(EnvMixin, unittest.TestCase):
    def setUp(self):
        self._env_setup()
        self._setup_temp_db()
        self.jid = "a1b2c3d4e5f6"
        self.now = time.time()

    def _video_job(self, state="done"):
        return {
            "id": self.jid, "prompt": "视频提示词", "negative": "",
            "width": 640, "height": 640, "steps": 4, "cfg": 1.0, "seed": 9,
            "state": state, "progress": 100 if state == "done" else 10,
            "message": "完成" if state == "done" else "生成中", "error": None,
            "created": self.now - 5, "started": self.now - 4,
            "finished": self.now - 1 if state == "done" else None,
            "image_path": str(self.state / "images" / (self.jid + ".png")),
            "engine": "h3", "kind": "video",
            "loras": [{"name": r"h3\user.safetensors", "strength": 0.8}],
            "ref_ids": ["0" * 16, "1" * 16],
            "ref_paths": [str(self.state / "refs" / ("0" * 16 + ".png")),
                          str(self.state / "refs" / ("1" * 16 + ".png"))],
            "ref_count": 2, "h3_mode": "r2v", "duration": 4, "fps": 24,
            "resolution": 640,
            "video_path": str(self.state / "videos" / (self.jid + ".mp4")),
            "poster_path": str(self.state / "images" / (self.jid + ".png")),
            "video_bytes": 123456,
            "meta": {"task": "t-abc", "batch": "", "index": 0, "n": 1},
        }

    def test_meta_roundtrip_video_job(self):
        expected_keys = {"engine", "kind", "loras", "ref_ids", "ref_paths", "ref_count",
                         "h3_mode", "duration", "fps", "resolution", "video_path",
                         "poster_path", "video_bytes"}
        self.assertTrue(expected_keys.issubset(set(jobstore._META_KEYS)),
                        "jobstore._META_KEYS 缺字段：%s" % (expected_keys - set(jobstore._META_KEYS)))
        job = self._video_job()
        jobstore.upsert(job)
        got = jobstore.get(self.jid)
        self.assertIsNotNone(got)
        for k in expected_keys:
            self.assertEqual(got["meta"].get(k), job[k], "meta[%s] 往返不一致" % k)
            self.assertEqual(got.get(k), job[k], "顶层 %s 未从 meta 恢复" % k)
        self.assertEqual(got["meta"]["task"], "t-abc")
        self.assertEqual(got["meta"]["index"], 0)
        self.assertEqual(got["state"], "done")
        self.assertEqual(got["progress"], 100)
        self.assertEqual(got["prompt"], "视频提示词")
        self.assertEqual(got["seed"], 9)
        self.assertEqual(got["image_path"], job["image_path"])
        self.assertAlmostEqual(got["finished"], job["finished"], places=3)
        # 重启后 load_recent 也要能恢复顶层扩展字段
        loaded = jobstore.load_recent(5)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["id"], self.jid)
        self.assertEqual(loaded[0]["loras"], job["loras"])
        self.assertEqual(loaded[0]["engine"], "h3")
        self.assertEqual(loaded[0]["video_path"], job["video_path"])
        # recent 列表保留 meta
        rec = jobstore.recent(limit=5)
        self.assertEqual(rec[0]["id"], self.jid)
        self.assertEqual(rec[0]["meta"]["engine"], "h3")
        self.assertEqual(rec[0]["meta"]["h3_mode"], "r2v")

    def test_upsert_updates_state_but_keeps_meta(self):
        job = self._video_job(state="queued")
        job["progress"] = 0
        job["finished"] = None
        job["video_path"] = None
        job["video_bytes"] = None
        job["image_path"] = None
        jobstore.upsert(job)
        got = jobstore.get(self.jid)
        self.assertEqual(got["state"], "queued")
        self.assertIsNone(got["meta"].get("video_path"))
        self.assertEqual(got["meta"]["engine"], "h3")
        # 同 id 二次写入：更新 state/progress/video 字段
        job.update({"state": "done", "progress": 100, "message": "完成",
                    "finished": self.now,
                    "video_path": str(self.state / "videos" / (self.jid + ".mp4")),
                    "video_bytes": 999})
        jobstore.upsert(job)
        got2 = jobstore.get(self.jid)
        self.assertEqual(got2["state"], "done")
        self.assertEqual(got2["progress"], 100)
        self.assertEqual(got2["meta"]["video_path"], job["video_path"])
        self.assertEqual(got2["video_path"], job["video_path"])
        self.assertEqual(got2["meta"]["video_bytes"], 999)
        self.assertEqual(got2["meta"]["engine"], "h3")
        self.assertEqual(got2["meta"]["loras"], job["loras"])
        self.assertAlmostEqual(got2["created"], job["created"], places=3)
        # 只有一行
        self.assertEqual(jobstore.stats()["total"], 1)


class JobPublicTests(EnvMixin, unittest.TestCase):
    setUp = EnvMixin._env_setup
    tearDown = lambda self: None

    def _job(self, jid="abcdef012345", **kw):
        base = {"id": jid, "state": "done", "progress": 100, "message": "完成",
                "error": None, "prompt": "p", "width": 640, "height": 640,
                "steps": 4, "seed": 1, "cfg": 1.0,
                "created": time.time() - 10, "finished": time.time() - 5,
                "image_path": None}
        base.update(kw)
        return base

    def _write_video(self, jid, data=b"\x00\x00\x00\x18ftypmp42" + b"x" * 200):
        vdir = self.state / "videos"
        vdir.mkdir(parents=True, exist_ok=True)
        p = vdir / (jid + ".mp4")
        p.write_bytes(data)
        return p

    def test_done_video_job_has_video_and_urls(self):
        jid = "abcdef012345"
        self._write_video(jid)
        loras = [{"name": r"h3\user.safetensors", "strength": 0.8}]
        job = self._job(jid, engine="h3", kind="video", loras=loras, ref_count=1,
                        duration=4, fps=24, resolution=640, model="MiniMax H3 · Turbo I2V · 4步")
        pub = wb_api.job_public(job)
        self.assertEqual(pub["id"], jid)
        self.assertEqual(pub["state"], "done")
        self.assertEqual(pub["kind"], "video")
        self.assertEqual(pub["engine"], "h3")
        self.assertTrue(pub["has_video"])
        self.assertEqual(pub["video_url"], "/api/job/%s/video" % jid)
        self.assertEqual(pub["image_url"], "/api/job/%s/image" % jid)
        self.assertEqual(pub["loras"], loras)
        self.assertEqual(pub["ref_count"], 1)
        self.assertEqual(pub["duration"], 4)
        self.assertEqual(pub["fps"], 24)
        self.assertEqual(pub["resolution"], 640)
        self.assertAlmostEqual(pub["seconds"], 5.0, places=1)
        # 可 JSON 序列化（HTTP 返回的前提）
        json.dumps(pub, ensure_ascii=False)

    def test_done_video_without_file_not_advertised(self):
        jid = "abcdef012346"
        job = self._job(jid, engine="h3", kind="video")
        pub = wb_api.job_public(job)
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        # 文件放在非规范路径不算
        (self.state / (jid + ".mp4")).write_bytes(b"mp4")
        (self.state / "images").mkdir(parents=True, exist_ok=True)
        (self.state / "images" / (jid + ".mp4")).write_bytes(b"mp4")
        pub = wb_api.job_public(job)
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])

    def test_done_video_with_missing_video_path_is_not_advertised(self):
        jid = "abcdef012347"
        job = self._job(jid, engine="h3", kind="video",
                        video_path=str(self.state / "videos" / (jid + ".mp4")))
        self.assertFalse((self.state / "videos" / (jid + ".mp4")).exists())
        pub = wb_api.job_public(job)
        self.assertFalse(pub["has_video"],
                         "视频文件不存在时 has_video 应为 False（当前 video_path 非空即 True，"
                         "video_url 会指向 404）")
        self.assertIsNone(pub["video_url"])

    def test_queued_or_running_video_never_advertised(self):
        jid = "abcdef012348"
        self._write_video(jid)      # 即使文件已存在，未 done 也不能给 has_video
        for state in ("queued", "running", "error"):
            with self.subTest(state=state):
                job = self._job(jid, state=state, engine="h3", kind="video")
                pub = wb_api.job_public(job)
                self.assertFalse(pub["has_video"])
                self.assertIsNone(pub["video_url"])
                self.assertIsNone(pub["image_url"])

    def test_done_image_job_fields(self):
        jid = "abcdef012349"
        self._write_video(jid)      # 该 id 恰好有视频文件也不能把 image 任务当视频
        job = self._job(jid, engine="qwen21", kind="image",
                        loras=[{"name": r"qwen21\u.safetensors", "strength": 0.5}],
                        ref_count=2, resolution=1024)
        pub = wb_api.job_public(job)
        self.assertEqual(pub["kind"], "image")
        self.assertEqual(pub["engine"], "qwen21")
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        self.assertEqual(pub["image_url"], "/api/job/%s/image" % jid)
        self.assertEqual(pub["ref_count"], 2)
        self.assertEqual(pub["resolution"], 1024)
        self.assertEqual(pub["loras"], job["loras"])

    def test_defaults_for_legacy_job_and_h3_kind_inference(self):
        legacy = self._job("abcdef01234a")
        pub = wb_api.job_public(legacy)
        self.assertEqual(pub["engine"], "moss")
        self.assertEqual(pub["kind"], "image")
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        self.assertEqual(pub["image_url"], "/api/job/abcdef01234a/image")
        self.assertEqual(pub["loras"], [])
        self.assertEqual(pub["ref_count"], 0)
        # 只给 engine=h3 不给 kind，应推断为 video
        jid = "abcdef01234b"
        self._write_video(jid)
        pub2 = wb_api.job_public(self._job(jid, engine="h3"))
        self.assertEqual(pub2["kind"], "video")
        self.assertEqual(pub2["engine"], "h3")
        self.assertTrue(pub2["has_video"])
        # 别的 job 的视频文件不串号
        pub3 = wb_api.job_public(self._job("abcdef01234c", engine="h3", kind="video"))
        self.assertFalse(pub3["has_video"])


# ---------------------------------------------------------------- 旧 MOSS build_workflow

class MossWorkflowTests(EnvMixin, GraphAssertMixin, unittest.TestCase):
    setUp = EnvMixin._env_setup
    tearDown = lambda self: None

    def _job(self, **kw):
        j = {"id": "0123456789ab", "prompt": "hello", "negative": "bad",
             "width": 832, "height": 1216, "steps": 4, "cfg": 1.0, "seed": 123}
        j.update(kw)
        return j

    def _chain(self, w):
        loras = sorted(_nodes_of(w, "LoraLoaderModelOnly"), key=lambda kv: int(kv[0]))
        return loras

    def test_moss_default_4step_accel_plus_default_char_lora(self):
        d = wb_api.CFG["defaults"]
        acc = d.get("accel") or {}
        lcfg = d.get("lora") or {}
        self.assertTrue(acc.get("enabled") and acc.get("name"),
                        "MOSS 默认应开启 4 步加速 LoRA（config defaults.accel）")
        self.assertTrue(lcfg.get("enabled") and lcfg.get("name"),
                        "MOSS 默认应挂角色 LoRA（config defaults.lora）")
        self.assertEqual(int(acc.get("steps") or 0), 4)
        w = wb_api.build_workflow(self._job())      # 无 engine、无 loras
        self.assert_valid_graph(w)

        chain = self._chain(w)
        names = [n["inputs"]["lora_name"] for _, n in chain]
        self.assertEqual(names, [acc["name"], lcfg["name"]],
                         "LoRA 链必须 = UNET→加速→默认角色 LoRA")
        # 链顺序：UNET(1) -> 第一个 LoRA -> 第二个 LoRA
        self.assertEqual(chain[0][1]["inputs"]["model"], ["1", 0])
        self.assertEqual(chain[1][1]["inputs"]["model"], [chain[0][0], 0])
        tail = chain[-1][0]
        # 加速开启时 SkipLayerGuidance 被摘掉，KSampler 直连 ModelSamplingSD3
        self.assertNotIn("8", w)
        self.assertEqual(_nodes_of(w, "SkipLayerGuidanceDiTSimple"), [])
        self.assertEqual(w["7"]["class_type"], "ModelSamplingSD3")
        self.assertEqual(w["7"]["inputs"]["model"], [tail, 0])
        self.assertEqual(w["9"]["class_type"], "KSampler")
        self.assertEqual(w["9"]["inputs"]["model"], ["7", 0])
        # 参数落到模板节点
        self.assertEqual(w["4"]["inputs"]["text"], "M4lfoid, hello")
        self.assertEqual(w["5"]["inputs"]["text"], "bad")
        self.assertEqual(w["6"]["inputs"]["width"], 832)
        self.assertEqual(w["6"]["inputs"]["height"], 1216)
        ks = w["9"]["inputs"]
        self.assertEqual(ks["seed"], 123)
        self.assertEqual(ks["steps"], 4)
        self.assertEqual(ks["cfg"], 1.0)
        self.assertEqual(ks["sampler_name"], d.get("sampler_name", "euler"))
        self.assertEqual(ks["scheduler"], d.get("scheduler", "simple"))
        self.assertEqual(w["11"]["inputs"]["filename_prefix"], "wb")
        self.assertEqual(w["1"]["class_type"], "MOSSImageUNETLoader")

    def test_moss_explicit_loras_replace_default_char(self):
        d = wb_api.CFG["defaults"]
        acc = d.get("accel") or {}
        lcfg = d.get("lora") or {}
        # 2026-12-30：build_workflow 现在做白名单二次校验（红队 RT-02），
        # 必须用磁盘上真实存在的规范名；本机 MOSS 可用的用户 LoRA 只有 Malfoid qkvsplit。
        extra = {"name": r"moss\MossM4lfoid.qkvsplit.safetensors", "strength": 0.45}
        w = wb_api.build_workflow(self._job(loras=[extra]))
        self.assert_valid_graph(w)
        chain = self._chain(w)
        names = [n["inputs"]["lora_name"] for _, n in chain]
        expect = []
        if acc.get("enabled") and acc.get("name"):
            expect.append(acc["name"])
        expect.append(extra["name"])
        self.assertEqual(names, expect)
        last = chain[-1][1]["inputs"]
        self.assertEqual(last["lora_name"], extra["name"])
        self.assertEqual(last["strength_model"], 0.45)
        # 显式 loras 只挂「加速 + 所列」：默认角色 LoRA 不再额外多挂一份
        self.assertEqual(names.count(lcfg.get("name")), 1)
        # 显式 loras 时不追加默认触发词（_has_malf 匹配的是 "malfoid"，M4lfoid 文件名不命中）
        self.assertEqual(w["4"]["inputs"]["text"], "hello")

    def test_moss_without_accel_keeps_slg_and_default_char(self):
        d = self.cfg["defaults"]
        d["accel"] = dict(d.get("accel") or {})
        d["accel"]["enabled"] = False
        lcfg = d.get("lora") or {}
        self.assertTrue(lcfg.get("enabled") and lcfg.get("name"))
        w = wb_api.build_workflow(self._job())
        self.assert_valid_graph(w)
        chain = self._chain(w)
        self.assertEqual([n["inputs"]["lora_name"] for _, n in chain], [lcfg["name"]])
        self.assertEqual(w["7"]["inputs"]["model"], [chain[0][0], 0])
        # 没有加速时 SLG 保留：7 -> 8 -> 9
        self.assertEqual(w["8"]["class_type"], "SkipLayerGuidanceDiTSimple")
        self.assertEqual(w["8"]["inputs"]["model"], ["7", 0])
        self.assertEqual(w["9"]["inputs"]["model"], ["8", 0])
        self.assertEqual(w["4"]["inputs"]["text"], "M4lfoid, hello")

    def test_effective_image_params_accel(self):
        d = wb_api.CFG["defaults"]
        acc = d.get("accel") or {}
        self.assertTrue(acc.get("enabled") and acc.get("name"))
        asteps = int(acc.get("steps") or 8)
        acfg = float(acc.get("cfg", 1.0))
        self.assertEqual(wb_api._effective_image_params(28, 3.0), (asteps, acfg))
        self.assertEqual(wb_api._effective_image_params(4, 3.5), (4, acfg))
        self.assertEqual(wb_api._effective_image_params(0, 3.0), (asteps, acfg))
        self.assertEqual(wb_api._effective_image_params(8, 2.0), (8, acfg))
        draft = acc.get("draft") or {}
        if draft.get("name"):
            self.assertEqual(wb_api._effective_image_params(8, 2.0, draft=True),
                             (int(draft.get("steps") or 3), acfg))
            self.assertEqual(wb_api._accel_for({"draft": True})["name"], draft["name"])


# ---------------------------------------------------------------- HTTP handler（离线）

class HandlerTests(EnvMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._env_setup()

    async def asyncSetUp(self):
        app = web.Application()
        app.router.add_get("/api/job/{jid}/video", wb_api.h_job_video)
        app.router.add_get("/api/job/{jid}/image", wb_api.h_job_image)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_missing_video_returns_404_for_both_routes(self):
        for jid in ("0123456789ab", "abcdef012345", "not-hex-id12"):
            with self.subTest(jid=jid):
                r = await self.client.get("/api/job/%s/video" % jid)
                self.assertEqual(r.status, 404)
                self.assertEqual(await r.json(), {"ok": False, "error": "E_NOTFOUND"})
                await r.release()
                r = await self.client.get("/api/job/%s/image?fmt=mp4" % jid)
                self.assertEqual(r.status, 404)
                self.assertEqual(await r.json(), {"ok": False, "error": "E_NOTFOUND"})
                await r.release()

    async def test_standard_video_mp4_served_on_both_routes(self):
        jid = "0123456789ab"
        payload = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 4
        vdir = self.state / "videos"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / (jid + ".mp4")).write_bytes(payload)

        for path in ("/api/job/%s/video" % jid, "/api/job/%s/image?fmt=mp4" % jid):
            with self.subTest(path=path):
                r = await self.client.get(path)
                body = await r.read()
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers.get("Content-Type"), "video/mp4")
                self.assertEqual(body, payload)
                self.assertNotIn("Content-Disposition", r.headers)
                await r.release()
        # 大写 fmt=MP4 也按 mp4 处理
        r = await self.client.get("/api/job/%s/image?fmt=MP4" % jid)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers.get("Content-Type"), "video/mp4")
        await r.release()
        # dl=1 附件下载
        for path in ("/api/job/%s/video?dl=1" % jid, "/api/job/%s/image?fmt=mp4&dl=true" % jid):
            with self.subTest(path=path):
                r = await self.client.get(path)
                await r.read()
                self.assertEqual(r.status, 200)
                self.assertEqual(r.headers.get("Content-Type"), "video/mp4")
                self.assertEqual(r.headers.get("Content-Disposition"),
                                 'attachment; filename="wb-%s.mp4"' % jid)
                await r.release()

    async def test_nonstandard_video_paths_not_served(self):
        jid = "abcdef012345"
        (self.state / (jid + ".mp4")).write_bytes(b"mp4")           # state/<id>.mp4
        (self.tmp / (jid + ".mp4")).write_bytes(b"mp4")
        vdir = self.state / "videos"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / (jid + ".mp4.part")).write_bytes(b"mp4")            # 未完成文件
        (vdir / (jid + ".mp4.txt")).write_bytes(b"mp4")
        for path in ("/api/job/%s/video" % jid, "/api/job/%s/image?fmt=mp4" % jid):
            with self.subTest(path=path):
                r = await self.client.get(path)
                self.assertEqual(r.status, 404)
                await r.release()


# ---------------------------------------------------------------- h_image 提交（离线，无 GPU/ComfyUI）

class SubmitHandlerTests(EnvMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._env_setup()
        self._setup_temp_db()
        self._orig_jobs = wb_api.JOBS
        self._orig_order = wb_api.JOB_ORDER
        self._orig_mode = copy.deepcopy(wb_api.MODE_STATE)
        wb_api.JOBS = {}
        wb_api.JOB_ORDER = []
        self.addCleanup(lambda: setattr(wb_api, "JOBS", self._orig_jobs))
        self.addCleanup(lambda: setattr(wb_api, "JOB_ORDER", self._orig_order))
        self.addCleanup(lambda: wb_api.MODE_STATE.update(self._orig_mode))
        wb_api.MODE_STATE["mode"] = "image"
        self.submitted = []
        self._patch(wb_api, "_image_runner",
                    lambda job: self._fake_runner(job))

    async def _fake_runner(self, job):
        self.submitted.append(job["id"])

    async def asyncSetUp(self):
        async def fake_refresh():
            return True, False

        async def fake_comfy(session, *a, **k):
            return True, "stub"

        async def fake_switch_mode(mode, engine=None, reason="switch_mode"):
            # 2026-12-30：h_image 降级路径改走 arbiter/switch_mode（lead），测试里桩掉。
            return {"ok": True, "mode": mode, "engine": engine, "stopped": None}

        self._patch(wb_api, "_refresh_mode_idle", fake_refresh)
        self._patch(wb_api, "vram_check", lambda *a, **k: (True, "stub-ok"))
        self._patch(wb_api, "comfy_alive", fake_comfy)
        self._patch(wb_api, "switch_mode", fake_switch_mode)
        self._patch(wb_api, "_touch_image_activity", lambda: None)
        self._patch(wb_api, "log", lambda *a, **k: None)
        tm = getattr(wb_api, "tasks_mod", None)
        if tm is not None:
            self._patch(tm, "Q", None)
        app = web.Application()
        app.router.add_post("/api/image", wb_api.h_image)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def _post(self, body):
        r = await self.client.post("/api/image", json=body)
        try:
            data = await r.json()
        except Exception:
            data = None
        return r.status, data

    async def test_submit_qwen_with_ref_and_lora(self):
        self._make_lora(r"qwen21\user1.safetensors")
        url, raw = _make_data_url(96, 96, (11, 22, 33))
        status, data = await self._post({
            "engine": "qwen", "prompt": "a cat", "n": 1, "seed": 100,
            "resolution": 1024, "refs": [url],
            "loras": [{"name": r"qwen21\user1.safetensors", "strength": 0.75}],
        })
        self.assertEqual(status, 202, data)
        self.assertTrue(data["ok"])
        pub = data["job"]
        jid = pub["id"]
        self.assertEqual(len(jid), 12)
        self.assertEqual(pub["state"], "queued")
        self.assertEqual(pub["engine"], "qwen21")
        self.assertEqual(pub["kind"], "image")
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        self.assertIsNone(pub["image_url"])
        self.assertEqual(pub["ref_count"], 1)
        self.assertEqual(pub["loras"], [{"name": r"qwen21\user1.safetensors", "strength": 0.75}])
        job = wb_api.JOBS[jid]
        self.assertEqual(job["steps"], 4)
        self.assertEqual(job["cfg"], 1.0)
        self.assertEqual(job["width"], 1024)
        self.assertEqual(job["height"], 1024)
        self.assertEqual(job["resolution"], 1024)
        self.assertEqual(job["seed"], 100)
        self.assertEqual(job["negative"], "")
        self.assertEqual(job["model"], media_gen.QWEN_LABEL + " + user1@0.75")
        rid = hashlib.sha256(raw).hexdigest()[:16]
        self.assertEqual(job["ref_ids"], [rid])
        self.assertEqual(len(job["ref_paths"]), 1)
        self.assertTrue(Path(job["ref_paths"][0]).is_file())
        self.assertEqual(Path(job["ref_paths"][0]).parent.resolve(),
                         (self.state / "refs").resolve())
        await asyncio.sleep(0)
        self.assertIn(jid, self.submitted, "h_image 应把任务交给 _image_runner")
        # 落库 meta
        row = jobstore.get(jid)
        self.assertIsNotNone(row)
        for k in ("engine", "kind", "loras", "ref_ids", "ref_paths", "ref_count", "resolution"):
            self.assertEqual(row["meta"].get(k), job.get(k), "DB meta[%s]" % k)
        self.assertEqual(row["meta"]["engine"], "qwen21")
        self.assertEqual(row["meta"]["kind"], "image")
        self.assertEqual(row["state"], "queued")

    async def test_submit_qwen_forces_4step_cfg1_and_rounds_resolution(self):
        status, data = await self._post({
            "engine": "qwen-image-2.1", "prompt": "x", "steps": 28, "cfg": 4.5,
            "width": 832, "height": 1216, "resolution": 1000, "negative": "ignored",
        })
        self.assertEqual(status, 202, data)
        job = wb_api.JOBS[data["job"]["id"]]
        self.assertEqual(job["engine"], "qwen21")
        self.assertEqual(job["steps"], 4)
        self.assertEqual(job["cfg"], 1.0)
        # 新包络 max_resolution=1024：1500 已改为 E_RANGE（见 test_media_validation_20261230），
        # 这里用包络内的 1000 验证按 32 对齐：1000 -> 992。
        self.assertEqual(job["resolution"], 992)
        self.assertEqual((job["width"], job["height"]), (992, 992))
        self.assertEqual(job["negative"], "")
        self.assertEqual(job["loras"], [])
        self.assertEqual(job["ref_count"], 0)
        self.assertNotIn("ref_ids", job)
        self.assertEqual(job["model"], media_gen.QWEN_LABEL)

    async def test_submit_h3_i2v_fields_and_db_meta(self):
        url, raw = _make_data_url(96, 96, (44, 55, 66))
        status, data = await self._post({
            "engine": "minimax-h3", "prompt": "walk", "h3_mode": "i2v",
            "duration": 3, "steps": 4, "width": 640, "height": 480,
            "ref": url, "seed": 5,
        })
        self.assertEqual(status, 202, data)
        pub = data["job"]
        jid = pub["id"]
        self.assertEqual(pub["engine"], "h3")
        self.assertEqual(pub["kind"], "video")
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        self.assertIsNone(pub["image_url"])
        job = wb_api.JOBS[jid]
        self.assertEqual(job["steps"], 4)
        self.assertEqual(job["cfg"], 1.0)
        self.assertEqual(job["width"], 640)
        self.assertEqual(job["height"], 480)
        self.assertEqual(job["duration"], 3)
        self.assertEqual(job["length"], 73)
        self.assertEqual(job["fps"], 24)
        self.assertEqual(job["h3_mode"], "i2v")
        self.assertEqual(job["ref_count"], 1)
        self.assertEqual(job["loras"], [])
        self.assertEqual(job["model"], "MiniMax H3 · Turbo I2V · 4步")
        self.assertEqual(job["ref_ids"], [hashlib.sha256(raw).hexdigest()[:16]])
        row = jobstore.get(jid)
        for k in ("engine", "kind", "loras", "ref_ids", "ref_paths", "ref_count",
                  "h3_mode", "duration", "fps"):
            self.assertEqual(row["meta"].get(k), job.get(k), "DB meta[%s]" % k)
        self.assertEqual(row["meta"]["engine"], "h3")
        self.assertEqual(row["meta"]["kind"], "video")
        self.assertEqual(row["meta"]["h3_mode"], "i2v")

    async def test_submit_h3_r2v_forces_4_steps_any_request(self):
        url, _ = _make_data_url(96, 96, (77, 88, 99))
        status, data = await self._post({
            "engine": "h3", "prompt": "turn", "h3_mode": "r2v",
            "duration": 4, "steps": 8, "refs": [url],
        })
        self.assertEqual(status, 202, data)
        job = wb_api.JOBS[data["job"]["id"]]
        self.assertEqual(job["h3_mode"], "r2v")
        self.assertEqual(job["steps"], 4)
        self.assertEqual(job["length"], 107)
        self.assertEqual(job["duration"], 4)
        self.assertEqual(job["model"], "MiniMax H3 · Turbo R2V · 4步")
        self.assertEqual(job["width"], 640)
        self.assertEqual(job["height"], 640)

    async def test_submit_h3_t2v_without_refs(self):
        status, data = await self._post({
            "engine": "minimax", "prompt": "sea", "h3_mode": "t2v",
            "duration": 5, "steps": 4,
        })
        self.assertEqual(status, 202, data)
        pub = data["job"]
        self.assertEqual(pub["kind"], "video")
        self.assertEqual(pub["engine"], "h3")
        self.assertEqual(pub["ref_count"], 0)
        job = wb_api.JOBS[pub["id"]]
        self.assertEqual(job["ref_count"], 0)
        self.assertNotIn("ref_ids", job)
        self.assertNotIn("ref_paths", job)
        self.assertEqual(job["length"], 124)
        self.assertEqual(job["duration"], 5)
        self.assertEqual(job["steps"], 4)

    async def test_submit_h3_validation_errors(self):
        url1, _ = _make_data_url(96, 96, (1, 1, 1))
        url2, _ = _make_data_url(96, 96, (2, 2, 2))
        cases = [
            ({"engine": "h3", "prompt": "x", "h3_mode": "r2v"}, "E_REF"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "i2v"}, "E_REF"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "r2v", "refs": [url1, url2]}, "E_REF"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "badmode"}, "E_H3"),
        ]
        for body, code in cases:
            with self.subTest(body={k: (v if k != "refs" else "<urls>") for k, v in body.items()}):
                status, data = await self._post(body)
                self.assertEqual(status, 400, data)
                self.assertFalse(data["ok"])
                self.assertEqual(data["error"], code)
        self.assertEqual(wb_api.JOBS, {})
        self.assertEqual(jobstore.stats()["total"], 0)

    async def test_submit_generic_validation_errors(self):
        bad_url = "data:image/png;base64," + base64.b64encode(b"broken").decode()
        cases = [
            ({"engine": "sdxl", "prompt": "x"}, "E_ENGINE"),
            ({"engine": "qwen", "prompt": ""}, "E_INPUT"),
            ({"engine": "qwen", "prompt": "   "}, "E_INPUT"),
            ({"engine": "qwen", "prompt": "x", "loras": [r"qwen21\a.safetensors"] * 4}, "E_LORA"),
            ({"engine": "qwen", "prompt": "x", "loras": [r"..\evil.safetensors"]}, "E_LORA"),
            ({"engine": "qwen", "prompt": "x", "loras": [r"qwen21\..\secret.safetensors"]}, "E_LORA"),
            ({"engine": "qwen", "prompt": "x", "refs": [bad_url]}, "E_REF"),
            ({"engine": "qwen", "prompt": "x", "refs": [bad_url] * 5}, "E_REF"),
        ]
        for body, code in cases:
            with self.subTest(code=code, body=str(body)[:80]):
                status, data = await self._post(body)
                self.assertEqual(status, 400, data)
                self.assertFalse(data["ok"])
                self.assertEqual(data["error"], code)
        self.assertEqual(wb_api.JOBS, {})
        self.assertEqual(jobstore.stats()["total"], 0)

    async def test_submit_moss_default_and_explicit_loras(self):
        # 无 engine / 无 loras：默认 MOSS，4 步 + CFG1（加速口径）
        status, data = await self._post({"prompt": "moss cat", "seed": 7})
        self.assertEqual(status, 202, data)
        pub = data["job"]
        self.assertEqual(pub["engine"], "moss")
        self.assertEqual(pub["kind"], "image")
        self.assertEqual(pub["loras"], [])
        self.assertFalse(pub["has_video"])
        self.assertIsNone(pub["video_url"])
        self.assertIsNone(pub["image_url"])
        job = wb_api.JOBS[pub["id"]]
        self.assertEqual(job["steps"], 4)
        self.assertEqual(job["cfg"], 1.0)
        self.assertEqual(job["width"], int(self.cfg["defaults"].get("width", 1024)))
        self.assertEqual(job["height"], int(self.cfg["defaults"].get("height", 1024)))
        self.assertEqual(job["negative"], self.cfg["defaults"].get("negative", ""))
        self.assertNotIn("loras", job)
        self.assertTrue(job["model"], "MOSS 任务应有 model 标签")
        row = jobstore.get(pub["id"])
        self.assertEqual(row["meta"].get("engine"), "moss")
        self.assertEqual(row["meta"].get("kind"), "image")
        # 显式 loras：归一后写入 job 与 DB meta
        self._make_lora(r"moss\MossM4lfoid.qkvsplit.safetensors")
        status2, data2 = await self._post({
            "prompt": "moss cat 2",
            "loras": [r"moss\MossM4lfoid.qkvsplit.safetensors"],
        })
        self.assertEqual(status2, 202, data2)
        job2 = wb_api.JOBS[data2["job"]["id"]]
        self.assertEqual(job2["loras"],
                         [{"name": r"moss\MossM4lfoid.qkvsplit.safetensors", "strength": 1.0}])
        self.assertIn("loras", jobstore.get(data2["job"]["id"])["meta"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

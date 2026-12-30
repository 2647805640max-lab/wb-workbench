# -*- coding: utf-8 -*-
"""影像修复验收测试（2026-12-30）：normalizer 包络 / LoRA 白名单 / refs / H3 生命周期。

约束：
  * 纯离线：不碰 GPU / ComfyUI / 生产端口；网络只用 aiohttp TestServer 的 loopback 随机端口，
    或测试内 Fake session；
  * CFG/state/refs 全部指向临时目录（tempfile.mkdtemp），不写生产 state/refs/jobs.db；
  * 覆盖 FIX-CONTRACT 验收清单：
      - 恶意 loras、resolution=16384、length=100000、客户端 ref_paths 拒绝（normalizer 与 /api/tasks）；
      - 合法 MOSS/Qwen/H3 归一不变、包络边界 E_RANGE vs 通过；
      - 大小写/尾随点 LoRA 被拒、_lora_public 只列实际存在；
      - _wait_h3 中 WS 关闭后转 history 并成功（本地 ws 桩）；
      - cancel_prompt 调用顺序桩；
      - decode_refs 先查尺寸（load 未被调用）、像素预算、并发写同 ref；
      - build_qwen/build_h3 二次校验；
      - run_h3：vram_gate 拒绝、超时 cancel+free 顺序、取消后 re-raise、自动拉起单次/无脚本/启动失败。

运行：
    python -m pytest tests\\test_media_validation_20261230.py -q
"""
import asyncio
import base64
import copy
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb_api  # noqa: E402
import media_gen  # noqa: E402
import tasks  # noqa: E402

from PIL import Image  # noqa: E402
from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

REAL_CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 工具

def _png_bytes(w, h, color=(120, 60, 200), mode="RGB", fmt="PNG"):
    im = Image.new(mode, (w, h), color)
    buf = io.BytesIO()
    im.save(buf, fmt)
    return buf.getvalue()


def _data_url(w=96, h=96, color=(120, 60, 200), mode="RGB"):
    raw = _png_bytes(w, h, color, mode)
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii"), raw


class MediaEnvMixin:
    """临时 CFG / state / refs / loras 根；只读真实 config.json。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wb_media_val_"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self._old_cfg = wb_api.CFG
        cfg = copy.deepcopy(REAL_CFG)
        st = self.tmp / "state"
        (st / "images").mkdir(parents=True, exist_ok=True)
        (st / "refs").mkdir(parents=True, exist_ok=True)
        cfg["_state"] = str(st)
        cfg["_images"] = str(st / "images")
        cfg["comfy"] = dict(cfg.get("comfy") or {})
        cfg["comfy"]["workflow"] = str((ROOT / REAL_CFG["comfy"]["workflow"]).resolve())
        lr = self.tmp / "loras"
        for eng in ("moss", "qwen21", "h3"):
            (lr / eng).mkdir(parents=True, exist_ok=True)
        media = dict(cfg.get("media") or {})
        media["loras_roots"] = {k: [str(lr)] for k in ("moss", "qwen21", "h3")}
        for sec in ("qwen", "h3", "moss"):
            media[sec] = dict(media.get(sec) or {})
        cfg["media"] = media
        wb_api.CFG = cfg
        self.addCleanup(lambda: setattr(wb_api, "CFG", self._old_cfg))
        self.cfg = cfg
        self.state = st
        self.loras_root = lr

    def _lora(self, rel):
        p = self.loras_root / rel.replace("\\", "/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"stub-lora")
        return p

    def _ref_file(self, rid, data=b"stub-ref"):
        p = self.state / "refs" / (rid + ".png")
        p.write_bytes(data)
        return p

    def _patch(self, obj, name, value):
        old = getattr(obj, name)
        setattr(obj, name, value)
        self.addCleanup(lambda: setattr(obj, name, old))

    def _norm(self, body):
        return media_gen.normalize_image_request(wb_api, body)

    def _assert_media_error(self, fn, code, status=400):
        with self.assertRaises(media_gen.MediaError) as cm:
            fn()
        self.assertEqual(cm.exception.code, code, cm.exception.message)
        self.assertEqual(cm.exception.status, status, cm.exception.message)
        return cm.exception


# ---------------------------------------------------------------- normalizer：合法请求 / 幂等 / 配置覆盖

class NormalizeValidTests(MediaEnvMixin, unittest.TestCase):
    def test_moss_defaults(self):
        n = self._norm({"prompt": "  a cat  "})
        self.assertEqual(n["engine"], "moss")
        self.assertEqual(n["kind"], "image")
        self.assertEqual(n["prompt"], "a cat")
        self.assertEqual(n["negative"], REAL_CFG["defaults"].get("negative", ""))
        self.assertEqual((n["width"], n["height"]), (1024, 1024))
        self.assertEqual(n["steps"], 4)
        self.assertEqual(n["cfg"], 1.0)
        self.assertFalse(n["draft"])
        self.assertIsNone(n["loras"])
        self.assertEqual((n["ref_ids"], n["ref_paths"], n["ref_count"]), ([], [], 0))
        self.assertIsNone(n["h3_mode"])
        self.assertIsNone(n["duration"])
        self.assertIsNone(n["fps"])
        self.assertIsNone(n["length"])
        self.assertIsNone(n["resolution"])
        self.assertTrue(n["model"], "MOSS 应带 model 标签")
        self.assertEqual(n["n"], 1)

    def test_moss_valid_custom_grid_and_effective_params(self):
        n = self._norm({"prompt": "x", "width": 1003, "height": 777, "steps": 6, "cfg": 2.5})
        self.assertEqual((n["width"], n["height"]), (1000, 776), "1003/777 应按 8 圆整")
        self.assertEqual(n["steps"], 6, "1..12 的请求步数在加速口径下照用")
        self.assertEqual(n["cfg"], 1.0, "加速 LoRA 开启时有效 CFG 强制 1.0")
        # draft：强制 3 步
        nd = self._norm({"prompt": "x", "draft": True, "steps": 28})
        self.assertTrue(nd["draft"])
        self.assertEqual(nd["steps"], 3)

    def test_qwen_valid_rounds_to_32(self):
        n = self._norm({"engine": "qwen", "prompt": "x", "resolution": 1000, "steps": 28,
                        "cfg": 4.5, "negative": "ignored", "width": 832, "height": 1216})
        self.assertEqual(n["engine"], "qwen21")
        self.assertEqual(n["kind"], "image")
        self.assertEqual(n["resolution"], 992)
        self.assertEqual((n["width"], n["height"]), (992, 992))
        self.assertEqual((n["steps"], n["cfg"]), (4, 1.0))
        self.assertEqual(n["negative"], "")
        self.assertEqual(n["loras"], [])
        self.assertEqual(n["ref_count"], 0)
        self.assertTrue(n["model"].startswith(media_gen.QWEN_LABEL))
        n2 = self._norm({"engine": "qwen21", "prompt": "x", "resolution": 1010})
        self.assertEqual(n2["resolution"], 1024)

    def test_h3_valid_i2v_with_ref_id(self):
        rid = "a" * 16
        p = self._ref_file(rid)
        n = self._norm({"engine": "h3", "prompt": "walk", "h3_mode": "i2v",
                        "duration": 4, "steps": 8, "width": 640, "height": 480,
                        "ref_ids": [rid]})
        self.assertEqual(n["engine"], "h3")
        self.assertEqual(n["kind"], "video")
        self.assertEqual(n["h3_mode"], "i2v")
        self.assertEqual((n["width"], n["height"]), (640, 480))
        self.assertEqual(n["duration"], 4.0)
        self.assertEqual(n["length"], 107)
        self.assertEqual(n["fps"], 24)
        self.assertEqual((n["steps"], n["cfg"]), (8, 1.0))
        self.assertEqual(n["ref_ids"], [rid])
        self.assertEqual(n["ref_paths"], [str(p)])
        self.assertEqual(n["ref_count"], 1)
        self.assertEqual(n["n"], 1)
        self.assertIn("I2V", n["model"])
        self.assertIn("8步", n["model"])

    def test_h3_valid_t2v_and_r2v_steps(self):
        n = self._norm({"engine": "h3", "prompt": "sea", "h3_mode": "t2v",
                        "duration": 5, "steps": 4})
        self.assertEqual((n["duration"], n["length"]), (5.0, 124))
        self.assertEqual(n["ref_count"], 0)
        n2 = self._norm({"engine": "h3", "prompt": "turn", "h3_mode": "r2v", "steps": 8,
                        "ref_ids": ["b" * 16]}) if self._ref_file("b" * 16) else None
        self.assertEqual(n2["steps"], 4, "r2v 恒 4 步")
        # 非 h3_frames(duration) 的 length 不接受（不信任客户端）
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "t2v",
                                "duration": 4, "length": 55}), "E_RANGE")

    def test_normalized_dict_is_idempotent(self):
        # Qwen + data URL 参照图 + 用户 LoRA
        self._lora(r"qwen21\ok.safetensors")
        url, raw = _data_url(96, 96)
        n1 = self._norm({"engine": "qwen", "prompt": "x", "refs": [url],
                         "loras": [{"name": r"qwen21\ok.safetensors", "strength": 0.75}]})
        n2 = self._norm(copy.deepcopy(n1))
        self.assertEqual(n1, n2)
        self.assertFalse(self._norm({"engine": "qwen", "prompt": "x"})["ref_ids"])
        self.assertEqual(len(list((self.state / "refs").glob("*.png"))), 1)
        self.assertEqual(n1["ref_ids"], [hashlib.sha256(raw).hexdigest()[:16]])
        # H3 ref_ids + ref_paths
        rid = "c" * 16
        self._ref_file(rid)
        h1 = self._norm({"engine": "h3", "prompt": "x", "h3_mode": "i2v",
                         "duration": 4, "ref_ids": [rid]})
        self.assertEqual(h1, self._norm(copy.deepcopy(h1)))
        # MOSS
        m1 = self._norm({"prompt": "x"})
        self.assertEqual(m1, self._norm(copy.deepcopy(m1)))

    def test_envelope_config_override(self):
        self.cfg["media"]["qwen"]["max_resolution"] = 512
        self.cfg["media"]["moss"]["max_side"] = 512
        self.cfg["media"]["h3"]["max_side"] = 512
        self.cfg["media"]["h3"]["max_duration"] = 4
        self.assertEqual(self._norm({"engine": "qwen", "prompt": "x", "resolution": 512})["resolution"], 512)
        self._assert_media_error(
            lambda: self._norm({"engine": "qwen", "prompt": "x", "resolution": 1024}), "E_RANGE")
        self.assertEqual(self._norm({"prompt": "x", "width": 512, "height": 512})["width"], 512)
        self._assert_media_error(
            lambda: self._norm({"prompt": "x", "width": 1024}), "E_RANGE")
        self.assertEqual(self._norm({"engine": "h3", "prompt": "x", "h3_mode": "t2v",
                                     "width": 512, "height": 512, "duration": 4})["duration"], 4.0)
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "t2v",
                                "width": 640, "height": 512}), "E_RANGE")
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "t2v",
                                "duration": 5}), "E_RANGE")
        models = media_gen.image_models(wb_api)
        by_key = {e["key"]: e for e in models["engines"]}
        self.assertEqual(by_key["qwen21"]["max_resolution"], 512)
        self.assertEqual(by_key["h3"]["durations"], [3, 4])
        self.assertEqual(by_key["h3"]["max_side"], 512)
        self.assertEqual(by_key["moss"]["max_side"], 512)
        for e in models["engines"]:
            hi = e.get("max_side")
            if hi is not None:
                for w, h in e.get("ratios") or []:
                    self.assertLessEqual(w, hi, e["key"])
                    self.assertLessEqual(h, hi, e["key"])
                self.assertTrue(e.get("ratios"), e["key"])

    def test_image_models_default_envelope(self):
        by_key = {e["key"]: e for e in media_gen.image_models(wb_api)["engines"]}
        self.assertEqual(by_key["qwen21"]["max_resolution"], 1024)
        self.assertEqual(by_key["h3"]["durations"], [3, 4, 5])
        self.assertEqual(by_key["h3"]["max_side"], 640)
        self.assertEqual(by_key["h3"]["steps"], 4)
        self.assertEqual(by_key["moss"]["max_side"], 1280)
        # n 由调用方处理（normalizer 只给兼容旧行为的建议值：1..4，H3 恒 1）
        self.assertEqual(self._norm({"prompt": "x", "n": 0})["n"], 1)
        self.assertEqual(self._norm({"prompt": "x", "n": 5})["n"], 4)
        self.assertEqual(self._norm({"prompt": "x", "n": "abc"})["n"], 1)
        self.assertEqual(
            self._norm({"engine": "h3", "prompt": "x", "h3_mode": "t2v", "n": 3})["n"], 1)
        # 其余数值参数类型非法在 normalizer 即 E_INPUT，不 500
        self._assert_media_error(lambda: self._norm({"prompt": "x", "width": "abc"}), "E_INPUT")
        self._assert_media_error(lambda: self._norm({"prompt": "x", "width": 256.5}), "E_INPUT")
        self._assert_media_error(lambda: self._norm({"engine": "nope", "prompt": "x"}), "E_ENGINE")
        self._assert_media_error(lambda: self._norm({"prompt": "   "}), "E_INPUT")


# ---------------------------------------------------------------- normalizer：包络拒绝

class EnvelopeRejectTests(MediaEnvMixin, unittest.TestCase):
    def _q(self, **kw):
        b = {"engine": "qwen", "prompt": "x"}
        b.update(kw)
        return b

    def _h3(self, **kw):
        b = {"engine": "h3", "prompt": "x", "h3_mode": "t2v"}
        b.update(kw)
        return b

    def _moss(self, **kw):
        b = {"prompt": "x"}
        b.update(kw)
        return b

    def test_qwen_resolution_envelope(self):
        for bad in (511, 1025, 1280, 1500, 1536, 16384, -1, 0):
            with self.subTest(resolution=bad):
                self._assert_media_error(lambda b=bad: self._norm(self._q(resolution=b)), "E_RANGE")
        for ok in (512, 544, 1000, 1024):
            with self.subTest(ok=ok):
                self._norm(self._q(resolution=ok))
        self._assert_media_error(lambda: self._norm(self._q(resolution="abc")), "E_INPUT")

    def test_h3_envelope(self):
        for w in (224, 255, 641, 672, 1280):
            with self.subTest(width=w):
                self._assert_media_error(lambda b=w: self._norm(self._h3(width=b)), "E_RANGE")
        for hh in (224, 672, 1280):
            with self.subTest(height=hh):
                self._assert_media_error(lambda b=hh: self._norm(self._h3(height=b)), "E_RANGE")
        for d in (0, 2.9, 5.01, 6, 10):
            with self.subTest(duration=d):
                self._assert_media_error(lambda b=d: self._norm(self._h3(duration=b)), "E_RANGE")
        for ok in ((256, 256), (640, 640), (256, 640)):
            with self.subTest(ok=ok):
                self._norm(self._h3(width=ok[0], height=ok[1]))
        self._assert_media_error(lambda: self._norm(self._h3(length=100000)), "E_RANGE")
        self._assert_media_error(lambda: self._norm(self._h3(duration=5, length=55)), "E_RANGE")
        self._assert_media_error(lambda: self._norm(self._h3(width="abc")), "E_INPUT")
        self._assert_media_error(lambda: self._norm(self._h3(duration="abc")), "E_INPUT")
        self._assert_media_error(
            lambda: self._norm(self._h3(duration=float("nan"))), "E_INPUT")
        # 合法的 length 与 duration 推导一致时接受（幂等）
        self.assertEqual(self._norm(self._h3(duration=4, length=107))["length"], 107)

    def test_moss_envelope(self):
        for w in (0, 255, 1281, 16384, -8):
            with self.subTest(width=w):
                self._assert_media_error(lambda b=w: self._norm(self._moss(width=b)), "E_RANGE")
        for ok in (256, 264, 1280):
            with self.subTest(ok=ok):
                self._norm(self._moss(width=ok, height=ok))
        for st in (0, 41, -1):
            with self.subTest(steps=st):
                self._assert_media_error(lambda b=st: self._norm(self._moss(steps=b)), "E_RANGE")
        for cf in (-0.1, 20.1, 100):
            with self.subTest(cfg=cf):
                self._assert_media_error(lambda b=cf: self._norm(self._moss(cfg=b)), "E_RANGE")
        for st in (1, 40):
            self._norm(self._moss(steps=st))
        for cf in (0, 20):
            self._norm(self._moss(cfg=cf))
        self._assert_media_error(lambda: self._norm(self._moss(steps="abc")), "E_INPUT")
        self._assert_media_error(lambda: self._norm(self._moss(cfg="abc")), "E_INPUT")

    def test_ref_paths_from_client_rejected(self):
        # Qwen：任意 ref_paths（即便指向真实存在的 config.json）都 E_INPUT
        secret = str(ROOT / "config.json")
        self._ref_file("a" * 16)
        self._assert_media_error(
            lambda: self._norm(self._q(ref_paths=[secret])), "E_INPUT")
        self._assert_media_error(
            lambda: self._norm(self._q(ref_paths=[secret], ref_ids=["a" * 16])), "E_INPUT")
        url, _ = _data_url(64, 64)
        self._assert_media_error(
            lambda: self._norm(self._q(refs=[url], ref_paths=[secret])), "E_INPUT")
        # H3
        self._assert_media_error(
            lambda: self._norm(self._h3(ref_paths=[secret], ref_ids=["a" * 16])), "E_INPUT")
        # MOSS：旧行为忽略 refs，但不接受客户端 ref_paths
        self._assert_media_error(
            lambda: self._norm(self._moss(ref_paths=[secret])), "E_INPUT")
        # 坏 ref_ids / 不存在归档
        self._assert_media_error(
            lambda: self._norm(self._q(ref_ids=["../../etc/passwd"])), "E_REF")
        self._assert_media_error(
            lambda: self._norm(self._q(ref_ids=["A" * 16])), "E_REF")
        self._assert_media_error(
            lambda: self._norm(self._q(ref_ids=["d" * 16])), "E_REF")
        # H3 i2v 必须有 ref
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "i2v"}), "E_REF")
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "r2v"}), "E_REF")
        # Qwen ref_ids 上限 4；H3 上限 1
        for i in range(5):
            self._ref_file(("%016x" % i))
        self._assert_media_error(
            lambda: self._norm(self._q(ref_ids=[("%016x" % i) for i in range(5)])), "E_REF")
        self._assert_media_error(
            lambda: self._norm({"engine": "h3", "prompt": "x", "h3_mode": "r2v",
                                "ref_ids": ["%016x" % 0, "%016x" % 1]}), "E_REF")


# ---------------------------------------------------------------- LoRA 白名单

class LoraWhitelistTests(MediaEnvMixin, unittest.TestCase):
    def test_case_and_trailing_variants_rejected(self):
        accel = media_gen._qcfg(wb_api)["accel"]
        h = media_gen._hcfg(wb_api)
        self._lora(accel)
        self._lora(r"qwen21\ok.safetensors")
        self._lora(r"qwen21_nsfw\ok2.safetensors")
        for a in media_gen.MOSS_ACCEL_NAMES:
            self._lora(a)
        self._lora(r"moss\MossM4lfoid.safetensors")          # 旧坏件（82 键）
        self._lora(r"moss\MossM4lfoid.qkvsplit.safetensors")  # 唯一允许的 MOSS 默认
        self._lora(r"moss\user.safetensors")
        for key in ("lora_4", "lora_8", "lora_r2v"):
            self._lora(h[key])
        self._lora(r"h3\u.safetensors")

        # 合法（规范名逐字一致）
        self.assertEqual(
            media_gen.normalize_loras(wb_api, "qwen21", [r"qwen21\ok.safetensors"]),
            [{"name": r"qwen21\ok.safetensors", "strength": 1.0}])
        self.assertEqual(
            media_gen.normalize_loras(wb_api, "moss", [r"moss\MossM4lfoid.qkvsplit.safetensors", r"moss\user.safetensors"]),
            [{"name": r"moss\MossM4lfoid.qkvsplit.safetensors", "strength": 1.0},
             {"name": r"moss\user.safetensors", "strength": 1.0}])
        self.assertEqual(
            media_gen.normalize_loras(wb_api, "h3", [r"h3\u.safetensors"]),
            [{"name": r"h3\u.safetensors", "strength": 1.0}])

        # 用户 LoRA 大小写变体 / 尾随点 / 尾随空格 / 双点段 全部拒绝
        bad_qwen = [
            r"QWEN21\ok.safetensors", r"qwen21\OK.safetensors", r"qwen21\OK.SAFETENSORS",
            r"qwen21\ok.safetensors.", r"qwen21\ok.safetensors ",
            r"qwen21\ok..safetensors", r"qwen21\..\ok.safetensors",
            r"qwen21\ok.safetensors::$DATA", r"C:\qwen21\ok.safetensors",
            r"\qwen21\ok.safetensors", r"qwen21/ok.safetensors ", r"qwen21\ok.safetensors\ ",
        ]
        for bad in bad_qwen:
            with self.subTest(qwen=bad):
                self._assert_media_error(
                    lambda b=bad: media_gen.normalize_loras(wb_api, "qwen21", [b]), "E_LORA")

        # 加速 LoRA：原名 / 大小写变体 / 尾随点 均不能当用户 LoRA
        for bad in (accel, accel.upper(), accel + ".", accel.replace("qwen21", "qwen21".upper())):
            with self.subTest(qwen_accel=bad):
                self._assert_media_error(
                    lambda b=bad: media_gen.normalize_loras(wb_api, "qwen21", [b]), "E_LORA")

        # MOSS 加速 / 旧坏件（含大小写变体）
        for a in media_gen.MOSS_ACCEL_NAMES:
            for bad in (a, a.upper(), a + "."):
                with self.subTest(moss=bad):
                    self._assert_media_error(
                        lambda b=bad: media_gen.normalize_loras(wb_api, "moss", [b]), "E_LORA")
        for bad in (r"moss\MossM4lfoid.safetensors", r"moss\mossm4lfoid.safetensors",
                    r"moss\MossM4lfoid.qkvsplit.safetensors.", r"moss\user.SAFETENSORS"):
            with self.subTest(moss_bad=bad):
                self._assert_media_error(
                    lambda b=bad: media_gen.normalize_loras(wb_api, "moss", [b]), "E_LORA")

        # H3 内置 3 个（含大小写变体）+ 用户大小写变体
        for key in ("lora_4", "lora_8", "lora_r2v"):
            n = h[key]
            for bad in (n, n.upper(), n + "."):
                with self.subTest(h3=bad):
                    self._assert_media_error(
                        lambda b=bad: media_gen.normalize_loras(wb_api, "h3", [b]), "E_LORA")
        for bad in (r"H3\u.safetensors", r"h3\U.SAFETENSORS", r"h3\u.safetensors."):
            with self.subTest(h3_user_bad=bad):
                self._assert_media_error(
                    lambda b=bad: media_gen.normalize_loras(wb_api, "h3", [b]), "E_LORA")

        # 引擎前缀隔离（共享 LoRA 根）
        self._assert_media_error(
            lambda: media_gen.normalize_loras(wb_api, "qwen21", [r"moss\user.safetensors"]), "E_LORA")
        self._assert_media_error(
            lambda: media_gen.normalize_loras(wb_api, "moss", [r"qwen21\ok.safetensors"]), "E_LORA")
        self._assert_media_error(
            lambda: media_gen.normalize_loras(wb_api, "h3", [r"qwen21\ok.safetensors"]), "E_LORA")

    def test_allowed_list_and_public_only_existing(self):
        # 空目录：列表为空，不硬编码
        self.assertEqual(media_gen._lora_public(wb_api, "qwen21"), [])
        self.assertEqual(media_gen._lora_public(wb_api, "moss"), [])
        self.assertEqual(media_gen._allowed_lora_list(wb_api, "qwen21"), [])
        # 填入文件后：已排除项不进列表；公开列表只含实际存在的已知项
        self._lora(media_gen._qcfg(wb_api)["accel"])
        for a in media_gen.MOSS_ACCEL_NAMES:
            self._lora(a)
        self._lora(r"moss\MossM4lfoid.safetensors")
        self._lora(r"moss\MossM4lfoid.qkvsplit.safetensors")
        self._lora(r"moss\user.safetensors")
        self._lora(media_gen.QWEN21_LORAS[0])
        self._lora(media_gen.QWEN21_LORAS[2])
        self._lora(r"qwen21\extra_user.safetensors")
        qp = media_gen._lora_public(wb_api, "qwen21")
        self.assertEqual([x["name"] for x in qp], [media_gen.QWEN21_LORAS[0], media_gen.QWEN21_LORAS[2]])
        self.assertTrue(all(x["name"] in media_gen.QWEN21_LORAS for x in qp))
        mp = media_gen._lora_public(wb_api, "moss")
        self.assertEqual(len(mp), 1)
        self.assertEqual(mp[0]["name"], r"moss\MossM4lfoid.qkvsplit.safetensors")
        self.assertEqual(mp[0]["default"], 0.6)
        self.assertEqual(media_gen._lora_public(wb_api, "h3"), [])
        qlist = media_gen._allowed_lora_list(wb_api, "qwen21")
        self.assertNotIn(media_gen._qcfg(wb_api)["accel"], qlist)
        self.assertIn(r"qwen21\extra_user.safetensors", qlist)
        self.assertIn(media_gen.QWEN21_LORAS[0], qlist)
        mlist = media_gen._allowed_lora_list(wb_api, "moss")
        self.assertEqual(mlist[0], r"moss\MossM4lfoid.qkvsplit.safetensors")
        self.assertIn(r"moss\user.safetensors", mlist)
        self.assertNotIn(r"moss\MossM4lfoid.safetensors", mlist)
        for a in media_gen.MOSS_ACCEL_NAMES:
            self.assertNotIn(a, mlist)

    def test_lora_in_normalize_image_request(self):
        accel = media_gen._qcfg(wb_api)["accel"]
        self._lora(accel)
        self._lora(r"qwen21\ok.safetensors")
        self._assert_media_error(
            lambda: self._norm({"engine": "qwen", "prompt": "x", "loras": [accel]}), "E_LORA")
        self._assert_media_error(
            lambda: self._norm({"engine": "qwen", "prompt": "x",
                                "loras": [r"qwen21\OK.safetensors"]}), "E_LORA")
        self._assert_media_error(
            lambda: self._norm({"engine": "qwen", "prompt": "x",
                                "loras": [r"..\..\Windows\System32\evil", ]}), "E_LORA")
        n = self._norm({"engine": "qwen", "prompt": "x",
                        "loras": [{"name": r"qwen21\ok.safetensors", "strength": 9}]})
        self.assertEqual(n["loras"], [{"name": r"qwen21\ok.safetensors", "strength": 1.5}])


# ---------------------------------------------------------------- decode_refs

class DecodeRefsTests(MediaEnvMixin, unittest.TestCase):
    def test_size_checked_before_load(self):
        calls = {"open": 0, "load": 0}

        class _FakeIm:
            size = (9000, 9000)

            def load(self):
                calls["load"] += 1
                raise AssertionError("load() 必须在尺寸/像素校验之后才调用")

        class _FakeImage:
            @staticmethod
            def open(_b):
                calls["open"] += 1
                return _FakeIm()

        old = media_gen.Image
        media_gen.Image = _FakeImage
        try:
            url = "data:image/png;base64," + base64.b64encode(b"fake-bytes").decode()
            with self.assertRaises(media_gen.MediaError) as cm:
                media_gen.decode_refs(wb_api, {"refs": [url]})
        finally:
            media_gen.Image = old
        self.assertEqual(cm.exception.code, "E_REF")
        self.assertEqual(cm.exception.status, 400)
        self.assertEqual(calls["open"], 1)
        self.assertEqual(calls["load"], 0, "尺寸非法时不应 load() 解码像素")

    def test_pixel_budget_rejects_20mp_before_load(self):
        # 5000x4000 = 20MP > 16MP：solid 灰度图 PNG 很小、生成快；应在 load 前被拒。
        url, _ = _data_url(5000, 4000, color=0, mode="L")
        self._assert_media_error(
            lambda: media_gen.decode_refs(wb_api, {"refs": [url]}, max_refs=4), "E_REF")
        self.assertEqual(list((self.state / "refs").glob("*.png")), [])

    def test_concurrent_same_ref_single_file_no_tmp(self):
        url, raw = _data_url(320, 240, (1, 2, 3))
        rid = hashlib.sha256(raw).hexdigest()[:16]

        def work(_i):
            refs = media_gen.decode_refs(wb_api, {"refs": [url]}, max_refs=4)
            return [(r["id"], r["path"]) for r in refs]

        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(work, range(8)))
        for res in results:
            self.assertEqual(res, [(rid, str(self.state / "refs" / (rid + ".png")))])
        pngs = list((self.state / "refs").glob("*.png"))
        self.assertEqual([p.name for p in pngs], [rid + ".png"])
        self.assertEqual(list((self.state / "refs").glob("*.tmp")), [],
                         "uuid 临时文件不应残留")
        with Image.open(pngs[0]) as im:
            self.assertEqual(im.size, (320, 240))
            self.assertEqual(im.mode, "RGB")


# ---------------------------------------------------------------- cancel_prompt / _wait_h3

class CancelPromptTests(MediaEnvMixin, unittest.IsolatedAsyncioTestCase):
    async def _serve(self, app):
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return str(client.make_url("/")).rstrip("/")

    async def _order_app(self, events, history_success=True, queue_running=None):
        async def h_queue(request):
            if request.method == "POST":
                events.append(("POST /queue", await request.json()))
                return web.json_response({})
            events.append(("GET /queue", None))
            return web.json_response({"queue_running": queue_running or [], "queue_pending": []})

        async def h_interrupt(request):
            events.append(("POST /interrupt", await request.json()))
            return web.json_response({})

        async def h_history(request):
            pid = request.match_info["pid"]
            events.append(("GET /history", pid))
            if history_success:
                return web.json_response({pid: {"status": {"status_str": "success",
                                                           "completed": True}, "outputs": {}}})
            return web.json_response({})

        app = web.Application()
        app.router.add_post("/queue", h_queue)
        app.router.add_get("/queue", h_queue)
        app.router.add_post("/interrupt", h_interrupt)
        app.router.add_get("/history/{pid}", h_history)
        return app

    async def test_delete_then_interrupt_then_confirm(self):
        events = []
        base = await self._serve(await self._order_app(events, history_success=True))
        ok = await media_gen.cancel_prompt(wb_api, base, "pid-1", timeout=2)
        self.assertTrue(ok)
        self.assertEqual([e[0] for e in events[:3]],
                         ["POST /queue", "POST /interrupt", "GET /history"])
        self.assertEqual(events[0][1], {"delete": ["pid-1"]})
        self.assertEqual(events[1][1].get("prompt_id"), "pid-1")

    async def test_queue_empty_confirms(self):
        events = []
        base = await self._serve(await self._order_app(events, history_success=False,
                                                       queue_running=[]))
        ok = await media_gen.cancel_prompt(wb_api, base, "pid-2", timeout=2)
        self.assertTrue(ok)
        self.assertEqual([e[0] for e in events[:2]], ["POST /queue", "POST /interrupt"])
        self.assertIn("GET /queue", [e[0] for e in events])

    async def test_timeout_on_still_running_returns_false(self):
        events = []
        running = [[0, "pid-3", {}, {}, []]]
        base = await self._serve(await self._order_app(events, history_success=False,
                                                       queue_running=running))
        t0 = time.time()
        ok = await media_gen.cancel_prompt(wb_api, base, "pid-3", timeout=0.4)
        self.assertFalse(ok)
        self.assertLess(time.time() - t0, 5.0)
        self.assertEqual([e[0] for e in events[:2]], ["POST /queue", "POST /interrupt"])

    async def test_unreachable_returns_false_without_raising(self):
        ok = await media_gen.cancel_prompt(wb_api, "http://127.0.0.1:1", "pid-x", timeout=0.5)
        self.assertFalse(ok)


class WaitH3WsCloseTests(MediaEnvMixin, unittest.IsolatedAsyncioTestCase):
    async def test_ws_closed_midway_switches_to_history_and_succeeds(self):
        events = {"ws_closed": 0, "history": 0}
        entry_payload = {"status": {"status_str": "success", "completed": True},
                         "outputs": {"12": {"videos": [{"filename": "out.mp4"}]}}}

        async def h_ws(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_str(json.dumps({"type": "progress", "data": {"value": 1, "max": 4}}))
            await asyncio.sleep(0.05)
            await ws.close()
            events["ws_closed"] += 1
            return ws

        async def h_history(request):
            events["history"] += 1
            return web.json_response({request.match_info["pid"]: entry_payload})

        app = web.Application()
        app.router.add_get("/ws", h_ws)
        app.router.add_get("/history/{pid}", h_history)
        client = TestClient(TestServer(app))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        base = str(client.make_url("/")).rstrip("/")
        job = {"id": "abcdef012345", "progress": 0, "message": ""}
        wf = {"1": {"class_type": "UNETLoader"}, "12": {"class_type": "SaveVideo"}}
        import aiohttp
        t0 = time.time()
        async with aiohttp.ClientSession() as s:
            entry, err = await media_gen._wait_h3(
                wb_api, job, s, base, "pid-ws", wf, time.time() + 8)
        elapsed = time.time() - t0
        self.assertIsNotNone(entry, "WS 关闭后应轮询 history 拿到结果")
        self.assertFalse(err)
        self.assertEqual(entry["status"]["status_str"], "success")
        self.assertLess(elapsed, 3.0, "应立即转 history 轮询，而不是空转到 deadline")
        self.assertGreaterEqual(events["history"], 1)
        self.assertGreaterEqual(events["ws_closed"], 1)
        self.assertGreaterEqual(job["progress"], 21, "关闭前的 progress 消息应已处理")


# ---------------------------------------------------------------- build_* 二次校验

class BuildValidationTests(MediaEnvMixin, unittest.TestCase):
    def test_qwen_build_second_check(self):
        self._lora(r"qwen21\ok.safetensors")
        base = {"id": "0123456789ab", "prompt": "a cat", "seed": 42,
                "resolution": 1024, "ref_names": [], "loras": []}
        media_gen.build_qwen_workflow(wb_api, base)  # 合法
        cases = [
            (dict(loras=[{"name": r"..\evil.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(loras=[{"name": r"qwen21\missing.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(loras=[{"name": r"qwen21\OK.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(loras=[{"name": r"qwen21\ok.safetensors", "strength": 9.0}]), "E_LORA"),
            (dict(resolution=16384), "E_RANGE"),
            (dict(resolution=1500), "E_RANGE"),
            (dict(resolution=1000), "E_RANGE"),  # 非 32 倍数：二次校验不再静默圆整
            (dict(resolution="abc"), "E_INPUT"),
            (dict(steps=8), "E_RANGE"),
            (dict(cfg=2.0), "E_RANGE"),
            (dict(seed="abc"), "E_INPUT"),
            (dict(ref_names=["a", "b", "c", "d", "e"]), "E_REF"),
        ]
        for patch, code in cases:
            with self.subTest(patch=patch):
                job = dict(base)
                job.update(patch)
                self._assert_media_error(
                    lambda j=job: media_gen.build_qwen_workflow(wb_api, j), code)

    def test_h3_build_second_check(self):
        self._lora(r"h3\user.safetensors")
        base = {"id": "abcdef012345", "prompt": "w", "seed": 7, "width": 640,
                "height": 640, "duration": 4, "h3_mode": "t2v", "ref_names": [],
                "loras": [], "steps": 4}
        media_gen.build_h3_workflow(wb_api, base)  # 合法
        cases = [
            (dict(width=672), "E_RANGE"),
            (dict(width=1280), "E_RANGE"),
            (dict(width=224), "E_RANGE"),
            (dict(height=641), "E_RANGE"),
            (dict(width="abc"), "E_INPUT"),
            (dict(duration=6), "E_RANGE"),
            (dict(duration=2.9), "E_RANGE"),
            (dict(duration=5, length=55), "E_RANGE"),
            (dict(length=100000), "E_RANGE"),
            (dict(steps=5), "E_RANGE"),
            (dict(steps=8, h3_mode="r2v", ref_names=["r.png"]),
             None),  # r2v 强制 4 步仍允许
            (dict(loras=[{"name": r"h3\..\evil.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(loras=[{"name": r"h3\User.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(loras=[{"name": r"qwen21\ok.safetensors", "strength": 1.0}]), "E_LORA"),
            (dict(seed="abc"), "E_INPUT"),
            (dict(ref_names=["a", "b"]), "E_REF"),
        ]
        for patch, code in cases:
            with self.subTest(patch=patch):
                job = dict(base)
                job.update(patch)
                if code is None:
                    g = media_gen.build_h3_workflow(wb_api, job)
                    self.assertEqual(g["8"]["inputs"]["steps"], 4)
                else:
                    self._assert_media_error(
                        lambda j=job: media_gen.build_h3_workflow(wb_api, j), code)


# ---------------------------------------------------------------- run_h3 生命周期（全桩，无网络）

class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def text(self):
        return self._payload if isinstance(self._payload, str) else json.dumps(self._payload)

    async def read(self):
        return self._payload if isinstance(self._payload, bytes) else b""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.posts = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def post(self, url, **kw):
        self.posts.append((url, kw))
        return _FakeResp(self.payload)


class FakeApi:
    def __init__(self, cfg, root):
        self.CFG = cfg
        self.ROOT = Path(root)
        self.logs = []
        self.persisted = []
        self.busy = set()
        self.gate = (True, "ok")
        self.gate_calls = []
        self.start_calls = []
        self.start_ret = True

    def log(self, msg):
        self.logs.append(str(msg))

    def _persist(self, job):
        self.persisted.append(dict(job))

    def _tasklist_running(self, names):
        return set(self.busy)

    def vram_gate(self, engine):
        self.gate_calls.append(engine)
        return self.gate

    def _start_detached(self, cmd):
        self.start_calls.append(cmd)
        return self.start_ret


class RunH3Tests(MediaEnvMixin, unittest.IsolatedAsyncioTestCase):
    def _api(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["comfy"]["base"] = "http://stub-8192"
        cfg["media"]["h3"]["base"] = "http://stub-h3"
        cfg["media"]["h3"]["free_base"] = "http://stub-8193"
        return FakeApi(cfg, ROOT)

    def _job(self):
        return {"id": "abcdef012345", "prompt": "sea", "h3_mode": "t2v",
                "width": 640, "height": 640, "duration": 4, "length": 107,
                "steps": 4, "loras": [], "ref_names": [], "ref_paths": [],
                "ref_ids": [], "seed": 1, "state": "queued", "progress": 0}

    def _fake_aiohttp(self, payload, sessions):
        class _CS:
            def __new__(cls):
                s = _FakeSession(payload)
                sessions.append(s)
                return s
        return types.SimpleNamespace(ClientSession=_CS, ClientTimeout=lambda **kw: None)

    async def test_vram_gate_reject_before_prompt(self):
        api = self._api()
        api.gate = (False, "空闲显存不足")
        events = []

        async def fake_free(api_, base, timeout=20):
            events.append(("free", base)); return True

        async def fake_ready(api_, base, h):
            events.append(("ready", base))

        async def fake_upload(api_, base, job):
            events.append(("upload", base))

        async def fake_cancel(api_, base, pid, timeout=20):
            events.append(("cancel", pid)); return True

        self._patch(media_gen, "free_engine", fake_free)
        self._patch(media_gen, "_ensure_h3_ready", fake_ready)
        self._patch(media_gen, "upload_refs", fake_upload)
        self._patch(media_gen, "cancel_prompt", fake_cancel)
        sessions = []
        self._patch(media_gen, "aiohttp", self._fake_aiohttp({"prompt_id": "p1"}, sessions))
        job = self._job()
        await media_gen.run_h3(api, job)
        self.assertEqual(job["state"], "error")
        self.assertIn("显存闸门", job["error"])
        self.assertEqual(api.gate_calls, ["h3"])
        self.assertEqual(sessions, [], "闸门拒绝后不应创建 HTTP session / 提交 prompt")
        self.assertNotIn(("cancel", "p1"), events)
        self.assertNotIn(("upload", "http://stub-h3"), events)

    async def test_timeout_cancels_prompt_and_frees_before_fail(self):
        api = self._api()
        events = []

        async def fake_free(api_, base, timeout=20):
            events.append(("free", base)); return True

        async def fake_ready(api_, base, h):
            events.append(("ready", base))

        async def fake_upload(api_, base, job):
            events.append(("upload", base))

        async def fake_cancel(api_, base, pid, timeout=20):
            events.append(("cancel", pid)); return True

        async def fake_wait(api_, job, session, base, pid, wf, deadline):
            events.append(("wait", pid))
            return None, "H3 超时"

        self._patch(media_gen, "free_engine", fake_free)
        self._patch(media_gen, "_ensure_h3_ready", fake_ready)
        self._patch(media_gen, "upload_refs", fake_upload)
        self._patch(media_gen, "cancel_prompt", fake_cancel)
        self._patch(media_gen, "_wait_h3", fake_wait)
        sessions = []
        self._patch(media_gen, "aiohttp", self._fake_aiohttp({"prompt_id": "p123"}, sessions))
        job = self._job()
        await media_gen.run_h3(api, job)
        self.assertEqual(job["state"], "error")
        self.assertIn("超时", job["error"])
        self.assertEqual(api.gate_calls, ["h3"])
        self.assertEqual(len(sessions), 1)
        self.assertEqual([u for u, _ in sessions[0].posts], ["http://stub-h3/prompt"])
        # 顺序：提交(等待) → cancel_prompt → /free 8191；8192/8193 在提交前释放
        idx_cancel = events.index(("cancel", "p123"))
        idx_free_h3 = events.index(("free", "http://stub-h3"))
        self.assertLess(events.index(("wait", "p123")), idx_cancel)
        self.assertLess(idx_cancel, idx_free_h3, "必须先 interrupt/确认终止，再 /free")
        self.assertEqual(events[-1], ("free", "http://stub-h3"))
        self.assertIn(("free", "http://stub-8192"), events)
        self.assertIn(("free", "http://stub-8193"), events)

    async def test_cancelled_error_propagates_after_cleanup(self):
        api = self._api()
        events = []

        async def fake_free(api_, base, timeout=20):
            events.append(("free", base)); return True

        async def fake_ready(api_, base, h):
            pass

        async def fake_upload(api_, base, job):
            pass

        async def fake_cancel(api_, base, pid, timeout=20):
            events.append(("cancel", pid)); return True

        async def fake_wait(api_, job, session, base, pid, wf, deadline):
            raise asyncio.CancelledError()

        self._patch(media_gen, "free_engine", fake_free)
        self._patch(media_gen, "_ensure_h3_ready", fake_ready)
        self._patch(media_gen, "upload_refs", fake_upload)
        self._patch(media_gen, "cancel_prompt", fake_cancel)
        self._patch(media_gen, "_wait_h3", fake_wait)
        sessions = []
        self._patch(media_gen, "aiohttp", self._fake_aiohttp({"prompt_id": "pc"}, sessions))
        job = self._job()
        with self.assertRaises(asyncio.CancelledError):
            await media_gen.run_h3(api, job)
        self.assertIn(("cancel", "pc"), events)
        self.assertEqual(events[-1], ("free", "http://stub-h3"))
        self.assertNotEqual(job.get("state"), "done")

    async def test_ensure_h3_ready_no_script_fails_immediately(self):
        api = self._api()
        api.ROOT = self.tmp  # 目录里没有启动脚本

        async def fake_probe(base, timeout=3):
            return False

        self._patch(media_gen, "_probe", fake_probe)
        t0 = time.time()
        with self.assertRaises(media_gen.MediaError) as cm:
            await media_gen._ensure_h3_ready(api, "http://stub-h3", {"start": "missing_start.cmd"})
        self.assertEqual(cm.exception.code, "E_H3")
        self.assertLess(time.time() - t0, 1.0, "无脚本应立刻失败，不能空等")
        self.assertEqual(api.start_calls, [])

    async def test_ensure_h3_ready_start_false_fails_with_message(self):
        api = self._api()
        api.ROOT = self.tmp
        (self.tmp / "start_h3.cmd").write_text("@echo off\r\n", encoding="ascii")
        api.start_ret = False

        async def fake_probe(base, timeout=3):
            return False

        self._patch(media_gen, "_probe", fake_probe)
        with self.assertRaises(media_gen.MediaError) as cm:
            await media_gen._ensure_h3_ready(api, "http://stub-h3", {"start": "start_h3.cmd"})
        self.assertEqual(cm.exception.code, "E_H3")
        self.assertIn("返回 False", cm.exception.message)
        self.assertEqual(len(api.start_calls), 1)

    async def test_ensure_h3_ready_single_start_under_concurrency(self):
        api = self._api()
        api.ROOT = self.tmp
        (self.tmp / "start_h3.cmd").write_text("@echo off\r\n", encoding="ascii")
        state = {"started": 0, "up": False}

        def fake_start(cmd):
            state["started"] += 1
            state["up"] = True
            api.start_calls.append(cmd)
            return True

        async def fake_probe(base, timeout=3):
            return state["up"]

        api._start_detached = fake_start
        self._patch(media_gen, "_probe", fake_probe)
        h = {"start": "start_h3.cmd", "start_wait_sec": 1.5}
        await asyncio.gather(
            media_gen._ensure_h3_ready(api, "http://stub-h3", h),
            media_gen._ensure_h3_ready(api, "http://stub-h3", h),
        )
        self.assertEqual(state["started"], 1, "并发调用只应拉起一次 H3")
        self.assertEqual(len(api.start_calls), 1)


# ---------------------------------------------------------------- /api/tasks 与 /api/image 入口

class _FakeHost:
    def normalize_image(self, body):
        return media_gen.normalize_image_request(wb_api, body)


class _FakeQ:
    def __init__(self):
        self.host = _FakeHost()
        self.calls = 0

    def submit_batch_once(self, *a, **k):
        self.calls += 1
        raise AssertionError("非法影像请求不应进入队列")


class TasksImageGateTests(MediaEnvMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake_q = _FakeQ()
        self._old_q = getattr(tasks, "Q", None)
        tasks.Q = self.fake_q
        self.addCleanup(lambda: setattr(tasks, "Q", self._old_q))
        app = web.Application()
        app.router.add_post("/api/tasks", tasks.h_submit)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def _post(self, params):
        r = await self.client.post("/api/tasks", json={"kind": "image", "params": params})
        try:
            data = await r.json()
        except Exception:
            data = None
        return r.status, data

    async def test_tasks_rejects_image_bypass_payloads(self):
        secret = str(ROOT / "config.json")
        cases = [
            ({"engine": "qwen", "prompt": "x",
              "loras": [{"name": r"..\..\..\Windows\System32\evil", "strength": 9.0}]}, "E_LORA"),
            ({"engine": "qwen", "prompt": "x",
              "loras": [r"qwen21\qwen_image_2.1_lightning_4step.safetensors"]}, "E_LORA"),
            ({"engine": "qwen", "prompt": "x", "resolution": 16384}, "E_RANGE"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "t2v", "length": 100000}, "E_RANGE"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "t2v", "width": 8192,
              "height": 8192, "steps": 99}, "E_RANGE"),
            ({"engine": "qwen", "prompt": "x", "ref_paths": [secret]}, "E_INPUT"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "i2v", "ref_paths": [secret]}, "E_INPUT"),
            ({"engine": "moss", "prompt": "x", "ref_paths": [secret]}, "E_INPUT"),
        ]
        for params, code in cases:
            with self.subTest(params=str(params)[:90]):
                status, data = await self._post(params)
                self.assertEqual(status, 400, data)
                self.assertFalse(data["ok"])
                self.assertEqual(data["error"], code)
        self.assertEqual(self.fake_q.calls, 0, "所有非法请求都应在入队前被拒绝")

    async def test_tasks_valid_image_reaches_queue(self):
        # 合法请求：确保 normalizer 不会把正常参数误杀（到 submit 即停，不写库）
        sent = {}

        class _Q2:
            host = _FakeHost()

            def submit_batch_once(self, *a, **k):
                sent["args"] = a
                sent["kwargs"] = k
                raise RuntimeError("STOP_AFTER_ENQUEUE")

        tasks.Q = _Q2()
        r = await self.client.post("/api/tasks", json={"kind": "image", "params": {
            "engine": "qwen", "prompt": "a cat", "resolution": 1024}})
        self.assertEqual(r.status, 500)
        self.assertIn("args", sent)
        params_list = sent["args"][2]
        self.assertEqual(params_list[0]["resolution"], 1024)
        self.assertEqual(params_list[0]["width"], 1024)
        self.assertEqual(params_list[0]["steps"], 4)


class HImageEntryTests(MediaEnvMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = web.Application()
        app.router.add_post("/api/image", wb_api.h_image)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_image_rejects_out_of_envelope_and_ref_paths(self):
        secret = str(ROOT / "config.json")
        cases = [
            ({"engine": "qwen", "prompt": "x", "resolution": 16384}, "E_RANGE"),
            ({"engine": "qwen", "prompt": "x", "resolution": 1500}, "E_RANGE"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "t2v", "duration": 10}, "E_RANGE"),
            ({"engine": "h3", "prompt": "x", "h3_mode": "t2v", "length": 100000}, "E_RANGE"),
            ({"engine": "qwen", "prompt": "x", "ref_paths": [secret]}, "E_INPUT"),
            ({"engine": "qwen", "prompt": "x",
              "loras": [{"name": r"..\..\Windows\System32\evil", "strength": 1.0}]}, "E_LORA"),
            ({"engine": "moss", "prompt": "x", "width": 8192}, "E_RANGE"),
        ]
        for body, code in cases:
            with self.subTest(body=str(body)[:90]):
                r = await self.client.post("/api/image", json=body)
                data = await r.json()
                self.assertEqual(r.status, 400, data)
                self.assertEqual(data["error"], code)


if __name__ == "__main__":
    unittest.main(verbosity=2)

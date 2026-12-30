# -*- coding: utf-8 -*-
"""红队 2026-12-30 发现的三条回归/绕过的离线回归测试。

1. `_workspace_ready("text")` 不能因为 strata.exe 在跑（文本自己）而恒 False；
2. MOSS 旧字段 `lora.name` 必须过白名单（normalize 与 build_workflow 两层）；
3. `_resident` 标记过期/目标实例没占显存时，vram_gate 不能只要求 300MB 余量。
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wb_api  # noqa: E402
import media_gen  # noqa: E402


def _load_cfg():
    c = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    c["_state"] = str(ROOT / "state")
    c["_images"] = str(ROOT / "state" / "images")
    return c


class WorkspaceReadyTextTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_ready_true_when_text_engine_running(self):
        async def fake_comfy(s):
            return False, ""

        async def fake_llm(s):
            return True, "qwen4"

        with mock.patch.object(wb_api, "comfy_alive", fake_comfy), \
             mock.patch.object(wb_api, "llm_alive", fake_llm), \
             mock.patch.object(wb_api, "_tasklist_running", lambda names: {"strata.exe"}), \
             mock.patch.object(wb_api, "_port_listening", lambda port: False):
            ok = await wb_api._workspace_ready("text")
        self.assertTrue(ok)

    async def test_text_not_ready_when_media_port_listening(self):
        async def fake_comfy(s):
            return True, ""

        async def fake_llm(s):
            return True, "qwen4"

        with mock.patch.object(wb_api, "comfy_alive", fake_comfy), \
             mock.patch.object(wb_api, "llm_alive", fake_llm), \
             mock.patch.object(wb_api, "_tasklist_running", lambda names: {"strata.exe"}), \
             mock.patch.object(wb_api, "_port_listening", lambda port: port == 8192):
            ok = await wb_api._workspace_ready("text")
        self.assertFalse(ok)


class LegacyLoraTests(unittest.TestCase):
    def setUp(self):
        self.api = SimpleNamespace(CFG=_load_cfg(), ROOT=ROOT,
                                   model_version=lambda: "MOSS v2 (SFT)")

    def test_normalizer_rejects_malicious_lora_name(self):
        for bad in ("moss\\..\\..\\..\\Windows\\System32\\evil.safetensors",
                    "moss\\MossM4lfoid.safetensors",
                    "moss\\mossm4lfoid.safetensors",
                    "..\\evil.safetensors",
                    "C:\\Windows\\evil.safetensors"):
            with self.assertRaises(media_gen.MediaError) as cm:
                media_gen.normalize_image_request(
                    self.api, {"engine": "moss", "prompt": "x",
                               "lora": {"name": bad, "strength": 0.8}})
            self.assertEqual(cm.exception.code, "E_LORA", bad)

    def test_normalizer_allows_default_lora_name_and_strength_dict(self):
        n = media_gen.normalize_image_request(
            self.api, {"engine": "moss", "prompt": "x", "lora": {"strength": 0.7}})
        self.assertEqual(n["lora"], {"strength": 0.7})
        d = (self.api.CFG.get("defaults") or {}).get("lora") or {}
        if d.get("name"):
            n2 = media_gen.normalize_image_request(
                self.api, {"engine": "moss", "prompt": "x",
                           "lora": {"name": d["name"], "strength": 0.5}})
            self.assertEqual(n2["lora"]["name"], d["name"])

    def test_build_workflow_rejects_unlisted_lora(self):
        with mock.patch.object(wb_api, "CFG", self.api.CFG), mock.patch.object(wb_api, "ROOT", ROOT):
            job = {"engine": "moss", "prompt": "x", "negative": "", "width": 1024,
                   "height": 1024, "seed": 1, "steps": 4, "cfg": 1.0,
                   "lora": {"name": "moss\\..\\..\\evil.safetensors", "strength": 0.6}}
            with self.assertRaises(media_gen.MediaError) as cm:
                wb_api.build_workflow(job)
            self.assertEqual(cm.exception.code, "E_LORA")


class ResidentFreshnessTests(unittest.TestCase):
    def _gate(self, used, total, holders, resident):
        cfg = {"comfy": {"base": "http://127.0.0.1:8192", "block_llm_process": True},
               "media": {"vram_budget": {}}}
        with mock.patch.object(wb_api, "CFG", cfg), \
             mock.patch.object(wb_api, "_tasklist_running", lambda names: set()), \
             mock.patch.object(wb_api, "_port_pid", lambda port: 100), \
             mock.patch.object(wb_api, "ARBITER", SimpleNamespace(_resident=resident)), \
             mock.patch.object(wb_api, "gpu_state", lambda fresh=False: (used, total, holders)):
            return wb_api.vram_gate("moss")

    def test_stale_resident_does_not_grant_300mb_shortcut(self):
        # 标记说 moss 已驻留，但 8192 只占 500MB（崩了/被外部 /free）；另有 6GB 别的 CUDA 占用
        holders = [(100, "python.exe", 500), (300, "other.exe", 6000)]
        ok, msg = self._gate(6900, 8188, holders, resident="moss")
        self.assertFalse(ok, msg)

    def test_real_resident_gets_shortcut(self):
        holders = [(100, "python.exe", 6200)]
        ok, msg = self._gate(6700, 8188, holders, resident="moss")
        self.assertTrue(ok, msg)


if __name__ == "__main__":
    unittest.main()

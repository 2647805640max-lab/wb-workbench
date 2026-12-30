# -*- coding: utf-8 -*-
"""GpuArbiter 编排路径离线单测（RT-10 补缺口）。

覆盖 ensure_engine(moss/h3) 成功、预算拒绝、文本进程停不掉、switch("text") 在文本已驻留时
不再要求整卡预算（SW-05/RT-05），以及 _workspace_ready 的引擎感知（H3 不依赖 8192）。
不触 GPU、不起服务、不写生产 state。
"""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gpu_arbiter  # noqa: E402
import wb_api  # noqa: E402


class FakeMediaGen(object):
    def __init__(self):
        self.probe_up = set()
        self.freed = []
        self.stopped = []

    async def free_engine(self, api, base, timeout=20):
        self.freed.append(base)
        return True

    async def free_all_media(self, api):
        return True

    async def _probe(self, base, timeout=3):
        return base in self.probe_up

    def _stop_py_on_port(self, api, port, label="x"):
        self.stopped.append(port)
        return True


class FakeApi(object):
    def __init__(self, tmp):
        self.ROOT = Path(tmp)
        (self.ROOT / "start_comfy.cmd").write_text("@echo off\n", encoding="ascii")
        (self.ROOT / "start_h3.cmd").write_text("@echo off\n", encoding="ascii")
        self.CFG = {
            "_state": str(Path(tmp) / "state"),
            "comfy": {"base": "http://127.0.0.1:8192", "block_llm_process": True},
            "modes": {"text": {"wait_sec": 5, "min_free_ram_mb": 0, "start": "start_llm_gpu_strata.cmd"},
                      "image": {"wait_sec": 5, "start": "start_comfy.cmd"}},
            "media": {"h3": {"base": "http://127.0.0.1:8191", "start": "start_h3.cmd"}},
        }
        self.MODE_STATE = {"mode": "text", "target": None, "phase": "", "progress": 0, "detail": "",
                           "started_at": 0.0, "finished_at": 0.0, "error": None, "error_code": "",
                           "last_stopped": []}
        self._IDLE = {"last_image_at": 0.0, "watch_task": None, "hold_until": 0.0}
        self.media_gen = FakeMediaGen()
        self.logs = []
        self.started = []
        self.prestop = []
        self.gpu = (500, 8188, [])
        self.gate = lambda engine: (True, "fake budget ok")
        self.text_busy = set()
        self.llm_up = (False, "")
        self.ports = set()
        self.pids = {}
        self.probe_after_start = "http://127.0.0.1:8192"

    def log(self, m):
        self.logs.append(str(m))

    def _phase(self, text, pct=None, detail=None):
        self.MODE_STATE["phase"] = text

    def _mutex_acquire(self):
        return ("h", 1)

    def _mutex_release(self, handle):
        pass

    def _port_listening(self, port):
        return int(port) in self.ports

    def _port_pid(self, port):
        return self.pids.get(int(port))

    def _tasklist_running(self, names):
        return set(self.text_busy)

    def _blocking_prestop(self, spec):
        self.prestop.append(spec)
        return []

    def gpu_state(self, fresh=False):
        return self.gpu

    def vram_gate(self, engine):
        return self.gate(engine)

    def ram_free_mb(self):
        return 999999

    def start_detached(self, cmd):
        self.started.append(cmd)
        if self.probe_after_start:
            self.media_gen.probe_up.add(self.probe_after_start)
        return True

    def _start_detached(self, cmd):
        return self.start_detached(cmd)

    def env_int(self, name, default):
        return default

    async def llm_alive(self, session):
        return self.llm_up


class EnsureEngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = FakeApi(self.tmp.name)
        self.arb = gpu_arbiter.GpuArbiter(self.api)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_ensure_moss_stops_side_instances_starts_8192(self):
        self.api.probe_after_start = "http://127.0.0.1:8192"
        ok = await self.arb.ensure_engine("moss")
        self.assertTrue(ok)
        self.assertEqual(self.arb._active, "moss")
        # 停文本 + 释放 H3/8193/8188
        self.assertTrue(self.api.prestop)
        for base in ("http://127.0.0.1:8191", "http://127.0.0.1:8193", "http://127.0.0.1:8188"):
            self.assertIn(base, self.api.media_gen.freed)
        for port in (8191, 8193, 8188):
            self.assertIn(port, self.api.media_gen.stopped)
        self.assertEqual(self.api.started[-1], str(self.api.ROOT / "start_comfy.cmd"))
        self.assertEqual(self.api.MODE_STATE["phase"], "就绪")

    async def test_ensure_moss_reuses_running_8192(self):
        self.api.media_gen.probe_up.add("http://127.0.0.1:8192")
        self.api.ports.add(8192)
        ok = await self.arb.ensure_engine("moss")
        self.assertTrue(ok)
        self.assertEqual(self.api.started, [])       # 已在跑，不重复启动

    async def test_ensure_h3_stops_8192_and_starts_8191(self):
        self.api.probe_after_start = "http://127.0.0.1:8191"
        ok = await self.arb.ensure_engine("h3")
        self.assertTrue(ok)
        self.assertEqual(self.arb._active, "h3")
        self.assertIn("http://127.0.0.1:8192", self.api.media_gen.freed)
        for port in (8192, 8193, 8188):
            self.assertIn(port, self.api.media_gen.stopped)
        self.assertEqual(self.api.started[-1], str(self.api.ROOT / "start_h3.cmd"))

    async def test_ensure_budget_rejection_does_not_start(self):
        self.api.gate = lambda engine: (False, "显存预算不足：fake")
        with self.assertRaises(gpu_arbiter.GpuError) as cm:
            await self.arb.ensure_engine("h3")
        self.assertEqual(cm.exception.code, "E_VRAM")
        self.assertIsNone(self.arb._active)
        self.assertFalse(any("start_h3" in x for x in self.api.started))

    async def test_ensure_text_process_stuck_fails_busy(self):
        self.api.text_busy = {"strata.exe"}
        with self.assertRaises(gpu_arbiter.GpuError) as cm:
            await self.arb.ensure_engine("moss")
        self.assertEqual(cm.exception.code, "E_BUSY")
        self.assertEqual(self.api.started, [])

    async def test_switch_text_when_text_already_resident(self):
        # SW-05/RT-05：llama 已在跑（且 8192 上残留模型也已被释放）→ 不再要求整卡预算/重启
        self.api.llm_up = (True, "qwen4")
        self.api.gpu = (7000, 8188, [("555", "strata.exe", 7000)])
        self.api.pids[18102] = 555
        self.api.gate = lambda engine: (_ for _ in ()).throw(AssertionError("text already up: must not check budget"))
        res = await self.arb.switch("text")
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(self.api.MODE_STATE["mode"], "text")
        self.assertEqual(self.api.started, [])


class WorkspaceReadyEngineTests(unittest.IsolatedAsyncioTestCase):
    async def _call(self, ws, engine, ports_up, llm=False, comfy=False, busy=None):
        async def fake_comfy(s):
            return comfy, ""

        async def fake_llm(s):
            return llm, ""

        async def fake_probe(base, timeout=3):
            return ("8191" in str(base)) and (8191 in ports_up)

        with mock.patch.object(wb_api, "comfy_alive", fake_comfy), \
             mock.patch.object(wb_api, "llm_alive", fake_llm), \
             mock.patch.object(wb_api.media_gen, "_probe", fake_probe), \
             mock.patch.object(wb_api, "_tasklist_running", lambda names: set(busy or ())), \
             mock.patch.object(wb_api, "_port_listening", lambda p: p in ports_up):
            task = {"params": {"engine": engine}} if engine else None
            return await wb_api._workspace_ready(ws, task)

    async def test_h3_ready_without_8192(self):
        self.assertTrue(await self._call("image", "h3", {8191}, comfy=False))
        # 8192 也在监听（不该出现）→ 不就绪
        self.assertFalse(await self._call("image", "h3", {8191, 8192}, comfy=True))
        # 文本还在 → 不就绪
        self.assertFalse(await self._call("image", "h3", {8191}, busy={"strata.exe"}))

    async def test_moss_ready_requires_8192_and_no_side_ports(self):
        self.assertTrue(await self._call("image", "moss", {8192}, comfy=True))
        self.assertFalse(await self._call("image", "moss", {8192, 8191}, comfy=True))
        self.assertFalse(await self._call("image", "moss", {8192}, comfy=True, busy={"strata.exe"}))

    async def test_text_ready(self):
        self.assertTrue(await self._call("text", "", set(), llm=True, busy={"strata.exe"}))
        self.assertFalse(await self._call("text", "", {8192}, llm=True))


if __name__ == "__main__":
    unittest.main()

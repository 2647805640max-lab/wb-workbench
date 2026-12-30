# -*- coding: utf-8 -*-
"""GpuArbiter / vram_gate 离线单元测试（2026-12-30）。

不触 GPU、不连任何生产端口：FakeApi 只提供内存桩；vram_gate 用 mock 的 gpu_state 等。
"""
import asyncio
import json
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gpu_arbiter  # noqa: E402


class FakeMediaGen(object):
    def __init__(self):
        self.freed = []
        self.stopped = []
        self.probe_up = set()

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
    def __init__(self, state_dir):
        self.ROOT = Path(state_dir)
        self.CFG = {
            "_state": str(Path(state_dir) / "state"),
            "comfy": {"base": "http://127.0.0.1:8192", "block_llm_process": True},
            "modes": {"text": {"wait_sec": 5, "min_free_ram_mb": 0, "start": "x.cmd"},
                      "image": {"wait_sec": 5, "start": "y.cmd"}},
            "media": {"h3": {"base": "http://127.0.0.1:8191", "start": "zz.cmd"}},
        }
        self.MODE_STATE = {
            "mode": "text", "target": None, "phase": "", "progress": 0, "detail": "",
            "started_at": 0.0, "finished_at": 0.0, "error": None, "error_code": "",
            "last_stopped": [],
        }
        self._IDLE = {"last_image_at": 0.0, "watch_task": None, "hold_until": 0.0}
        self.media_gen = FakeMediaGen()
        self.logs = []
        self.mutex_free = True
        self.mutex_held = 0
        self.ports_up = set()
        self.port_pids = {}
        self.gpu = (500, 8188, [])
        self.release_calls = 0

    # --- wb_api 风格桩
    def log(self, m):
        self.logs.append(str(m))

    def _phase(self, text, pct=None, detail=None):
        self.MODE_STATE["phase"] = text

    def _mutex_acquire(self):
        if not self.mutex_free:
            return None
        self.mutex_held += 1
        return ("h", self.mutex_held)

    def _mutex_release(self, handle):
        self.mutex_held = max(0, self.mutex_held - 1)
        self.release_calls += 1

    def _port_listening(self, port):
        return int(port) in self.ports_up

    def _port_pid(self, port):
        return self.port_pids.get(int(port))

    def _tasklist_running(self, names):
        return set()

    def _blocking_prestop(self, spec):
        return []

    def gpu_state(self, fresh=False):
        return self.gpu

    def ram_free_mb(self):
        return 99999

    def env_int(self, name, default):
        return default

    def _start_detached(self, p):
        return False


class ArbiterLeaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = FakeApi(self.tmp.name)
        self.arb = gpu_arbiter.GpuArbiter(self.api)

    def tearDown(self):
        self.tmp.cleanup()

    async def test_text_leases_are_shared(self):
        async with self.arb.text_lease("a"):
            async with self.arb.text_lease("b"):
                self.assertEqual(self.arb.text_active(), 2)
            self.assertEqual(self.arb.text_active(), 1)
        self.assertEqual(self.arb.text_active(), 0)
        self.assertFalse(self.arb.has_lease())

    async def test_exclusive_waits_for_text_and_blocks_new_text(self):
        await self.arb._acquire_text("a")
        t = asyncio.create_task(self.arb._acquire_exclusive("moss", "job1"))
        await asyncio.sleep(0.05)
        self.assertFalse(t.done())          # 有文本租约 → 独占等待
        await self.arb._release_text(next(iter(list(self.arb._text.keys()))))
        await asyncio.wait_for(t, 2)
        self.assertEqual(self.arb.exclusive_engine(), "moss")
        self.assertTrue(self.arb.has_lease())
        # 独占期间新文本租约必须等
        t2 = asyncio.create_task(self.arb._acquire_text("b"))
        await asyncio.sleep(0.05)
        self.assertFalse(t2.done())
        await self.arb._release_exclusive("moss", "job1")
        await asyncio.wait_for(t2, 2)
        await self.arb._release_text(next(iter(list(self.arb._text.keys()))))
        self.assertEqual(self.api.mutex_held, 0)

    async def test_exclusive_is_exclusive(self):
        await self.arb._acquire_exclusive("moss", "j1")
        t = asyncio.create_task(self.arb._acquire_exclusive("h3", "j2"))
        await asyncio.sleep(0.05)
        self.assertFalse(t.done())
        await self.arb._release_exclusive("moss", "j1")
        await asyncio.wait_for(t, 2)
        self.assertEqual(self.arb.exclusive_engine(), "h3")
        await self.arb._release_exclusive("h3", "j2")

    async def test_mutex_busy_does_not_leak_exclusive_state(self):
        self.api.mutex_free = False
        with self.assertRaises(gpu_arbiter.GpuBusy):
            async with self.arb.media_lease("moss", "j1"):
                pass
        self.assertFalse(self.arb.has_lease())
        self.api.mutex_free = True
        async with self.arb.media_lease("moss", "j1"):
            self.assertEqual(self.arb.exclusive_engine(), "moss")
        self.assertFalse(self.arb.has_lease())
        self.assertEqual(self.api.mutex_held, 0)

    async def test_busy_reason_reports_holder(self):
        async with self.arb.media_lease("h3", "job-9"):
            r = self.arb.busy_reason()
            self.assertIn("视频", r)
            self.assertIn("job-9", r)

    async def test_hold_persists_across_instances(self):
        self.arb.set_hold(120)
        self.assertGreater(self.arb.hold_until(), time.time() + 60)
        api2 = FakeApi(self.tmp.name)
        arb2 = gpu_arbiter.GpuArbiter(api2)
        self.assertGreater(arb2.hold_until(), time.time() + 60)
        self.assertGreater(api2._IDLE["hold_until"], time.time() + 60)

    async def test_switch_serializes_and_updates_generation(self):
        active = {"n": 0, "max": 0}

        async def fake_transition(target, engine, reason, gen, prev):
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
            await asyncio.sleep(0.1)
            active["n"] -= 1
            return {"ok": True, "mode": target, "message": "fake"}

        self.arb._transition = fake_transition
        r1, r2 = await asyncio.gather(self.arb.switch("image"), self.arb.switch("image"))
        self.assertEqual(active["max"], 1)      # 串行，永不并发
        self.assertTrue(r1.get("ok"))
        self.assertTrue(r2.get("ok"))
        self.assertEqual(self.api.MODE_STATE["mode"], "image")
        self.assertGreaterEqual(self.arb.status()["generation"], 2)
        self.assertEqual(self.api.mutex_held, 0)

    async def test_switch_refuses_busy_when_lease_held_and_times_out(self):
        await self.arb._acquire_exclusive("moss", "j1")
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(self.arb._acquire_exclusive("h3", "j2"), 0.2)
        res = await self.arb.switch("text", drain_timeout=0.2)
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("error"), "E_BUSY")
        self.assertEqual(self.api.MODE_STATE["mode"], "error")
        self.assertFalse(self.arb._switching)       # 失败后不卡在 switching
        await self.arb._release_exclusive("moss", "j1")

    async def test_switch_image_h3_full_transition_succeeds(self):
        # 回归：_budget 曾返回 None，_transition 里 ok, det = await _budget(...) 解包炸掉，
        # 导致所有 H3 视频工作区切换失败（live 矩阵 L4 抓到）。
        self.api.media_gen.probe_up.add("http://127.0.0.1:8191")
        self.api.vram_gate = lambda engine: (True, "fake budget ok")
        res = await self.arb.switch("image", engine="h3")
        self.assertTrue(res.get("ok"), res)
        self.assertEqual(self.api.MODE_STATE["mode"], "image")
        self.assertEqual(self.arb._active, "h3")
        self.assertFalse(self.arb._switching)
        self.assertEqual(self.api.mutex_held, 0)

    async def test_failed_switch_clears_active_and_resident(self):
        self.arb._active = "moss"
        self.arb._resident = "moss"

        async def failing_transition(target, engine, reason, gen, prev):
            return {"ok": False, "error": "E_FREE", "message": "fake free failure"}

        self.arb._transition = failing_transition
        res = await self.arb.switch("image", engine="h3")
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("error"), "E_FREE")
        self.assertIsNone(self.arb._active)
        self.assertIsNone(self.arb._resident)
        self.assertEqual(self.api.MODE_STATE["mode"], "error")
        self.assertFalse(self.arb._switching)


class VramGateTests(unittest.TestCase):
    def setUp(self):
        import wb_api
        self.wb = wb_api
        self.cfg = {
            "comfy": {"base": "http://127.0.0.1:8192", "block_llm_process": True,
                      "min_free_vram_mb": 2000, "block_other_comfy_port": 8191},
            "media": {"vram_budget": {}},
        }
        self.patches = [
            mock.patch.object(wb_api, "CFG", self.cfg),
            mock.patch.object(wb_api, "_tasklist_running", lambda names: set()),
            mock.patch.object(wb_api, "_port_pid", lambda port: 100),
        ]
        for p in self.patches:
            p.start()
        self.arb = types.SimpleNamespace(_resident="moss")
        self.p2 = mock.patch.object(wb_api, "ARBITER", self.arb)
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        for p in self.patches:
            p.stop()

    def _gate(self, used, total, holders, engine="moss", resident="moss"):
        self.arb._resident = resident
        with mock.patch.object(self.wb, "gpu_state", lambda fresh=False: (used, total, holders)):
            return self.wb.vram_gate(engine)

    def test_nvidia_smi_failure_is_fail_closed(self):
        self.arb._resident = None
        with mock.patch.object(self.wb, "gpu_state", lambda fresh=False: None):
            ok, msg = self.wb.vram_gate("h3")
        self.assertFalse(ok)
        self.assertIn("nvidia-smi", msg)

    def test_foreign_holder_blocks_even_if_own_comfy_pid_present(self):
        # 8192 自己 500MB（白名单），另有 8191 残留 6500MB，桌面 500MB
        holders = [(100, "python.exe", 500), (200, "python.exe", 6500)]
        ok, msg = self._gate(7500, 8188, holders, engine="moss", resident=None)
        self.assertFalse(ok)
        self.assertIn("显存预算不足", msg)

    def test_resident_same_engine_passes_with_headroom(self):
        holders = [(100, "python.exe", 6200)]
        ok, msg = self._gate(6700, 8188, holders, engine="moss", resident="moss")
        self.assertTrue(ok, msg)

    def test_non_resident_target_still_holding_old_model_is_rejected(self):
        # 8192 上驻留的是 qwen（6GB），现在要跑 MOSS：/free 未生效
        holders = [(100, "python.exe", 6000)]
        ok, msg = self._gate(6500, 8188, holders, engine="moss", resident="qwen21")
        self.assertFalse(ok)
        self.assertIn("/free", msg)

    def test_fresh_target_needs_full_budget(self):
        # 目标实例空载 300MB，桌面 500MB：可支配 8188-500=7688 >= 6300+500
        ok, msg = self._gate(800, 8188, [(100, "python.exe", 300)], engine="moss", resident=None)
        self.assertTrue(ok, msg)
        # 但另一程序占了 4GB → 可支配不足
        holders = [(100, "python.exe", 300), (300, "python.exe", 4000)]
        ok, msg = self._gate(4800, 8188, holders, engine="moss", resident=None)
        self.assertFalse(ok)

    def test_idle_h3_instance_about_1gb_is_allowed_to_load(self):
        # 8191 空载约 1GB：不是「旧模型还在」；预算仍按完整峰值检查
        holders = [(100, "python.exe", 1000)]
        ok, msg = self._gate(1500, 8188, holders, engine="h3", resident=None)
        self.assertTrue(ok, msg)
        # 8191 上还压着上一个 H3 模型（约 6GB）→ 拒绝
        holders = [(100, "python.exe", 6000)]
        ok, msg = self._gate(6500, 8188, holders, engine="h3", resident=None)
        self.assertFalse(ok)

    def test_after_free_962mb_on_8192_is_not_treated_as_old_model(self):
        # 实测 /free 后 8192 仍占 ~962MB：应放行（按完整预算）
        holders = [(100, "python.exe", 962)]
        ok, msg = self._gate(1462, 8188, holders, engine="moss", resident=None)
        self.assertTrue(ok, msg)

    def test_text_process_blocks_media(self):
        with mock.patch.object(self.wb, "_tasklist_running", lambda names: {"strata.exe"}):
            ok, msg = self._gate(500, 8188, [], engine="h3", resident=None)
        self.assertFalse(ok)
        self.assertIn("文本模型", msg)

    def test_text_budget(self):
        with mock.patch.object(self.wb, "gpu_state", lambda fresh=False: (500, 8188, [])):
            ok, _ = self.wb.vram_gate("text")
        self.assertTrue(ok)
        with mock.patch.object(self.wb, "gpu_state", lambda fresh=False: (3000, 8188, [])):
            ok, msg = self.wb.vram_gate("text")
        self.assertFalse(ok)
        self.assertIn("文本模型", msg)


class MutexAbandonedTests(unittest.TestCase):
    def test_wait_abandoned_is_treated_as_acquired_and_released(self):
        import ctypes as real_ctypes
        import wb_api

        state = {"released": 0, "closed": 0}

        def _create(*a):
            return 1234

        def _wait(h, ms):
            return 0x80                # WAIT_ABANDONED

        def _release(h):
            state["released"] += 1
            return 1

        def _close(h):
            state["closed"] += 1
            return 1

        k32 = types.SimpleNamespace(CreateMutexW=_create, WaitForSingleObject=_wait,
                                    ReleaseMutex=_release, CloseHandle=_close)
        with mock.patch.object(real_ctypes, "WinDLL", lambda *a, **k: k32):
            h = wb_api._mutex_acquire()
            self.assertIsNotNone(h)
            wb_api._mutex_release(h)
        self.assertEqual(state["released"], 1)
        self.assertEqual(state["closed"], 1)


if __name__ == "__main__":
    unittest.main()

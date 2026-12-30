# -*- coding: utf-8 -*-
"""/api/tasks kind=image 的校验闸门离线单测（MA-01）。

证明：kind=image 不再“只查 prompt 非空、params 原样入队”，而是先经宿主
normalize_image（与 /api/image 同一个 media_gen.normalize_image_request）。
"""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tasks  # noqa: E402


class _MediaErrorLike(Exception):
    def __init__(self, code, message, status=400):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.status = status


class FakeRequest(object):
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return self._body


class FakeQ(object):
    def __init__(self, host, made=True):
        self.host = host
        self.made = made
        self.submitted = None
        self.waiting_order = lambda: []
        self.public = lambda t, **k: {"id": t.get("id"), "state": t.get("state")}

    def submit_batch_once(self, kind, engine, params_list, **kw):
        self.submitted = {"kind": kind, "engine": engine, "params_list": params_list, "kw": kw}
        if not self.made:
            raise AssertionError("非法参数不应进入入队")
        out = []
        for p in params_list:
            out.append({"id": "t-%d" % len(out), "state": "waiting", "params": p,
                        "kind": kind, "title": kw.get("title")})
        return out, "new"


class ImageTaskGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_malicious_params_rejected_before_queue(self):
        class Host(object):
            def normalize_image(self, body):
                raise _MediaErrorLike("E_LORA", "LoRA 名称非法")

        class Q(FakeQ):
            def submit_batch_once(self, *a, **k):
                raise AssertionError("must not submit")

        q = Q(Host(), made=False)
        body = {"kind": "image", "params": {"prompt": "x", "loras": [{"name": "..\\..\\evil"}]}}
        with mock.patch.object(tasks, "Q", q):
            resp = await tasks.h_submit(FakeRequest(body))
        self.assertEqual(resp.status, 400)
        data = json.loads(resp.text)
        self.assertEqual(data["error"], "E_LORA")
        self.assertFalse(data["ok"])

    async def test_range_error_from_normalizer_is_4xx(self):
        class Host(object):
            def normalize_image(self, body):
                raise _MediaErrorLike("E_RANGE", "resolution 超出允许范围 512..1024", 400)

        q = FakeQ(Host())
        body = {"kind": "image", "params": {"prompt": "x", "resolution": 16384}}
        with mock.patch.object(tasks, "Q", q):
            resp = await tasks.h_submit(FakeRequest(body))
        self.assertEqual(resp.status, 400)
        self.assertIsNone(q.submitted)
        self.assertEqual(json.loads(resp.text)["error"], "E_RANGE")

    async def test_normalized_params_are_what_gets_enqueued(self):
        seen = {}

        class Host(object):
            def normalize_image(self, body):
                seen["called_with"] = body
                return {"engine": "h3", "kind": "video", "prompt": "cat", "negative": "",
                        "width": 640, "height": 640, "steps": 4, "cfg": 1.0, "draft": False,
                        "model": "MiniMax H3 · Turbo I2V · 4步", "loras": [],
                        "ref_ids": [], "ref_paths": [], "ref_count": 0, "h3_mode": "i2v",
                        "duration": 4.0, "fps": 24, "length": 107, "resolution": None, "n": 1}

            def make_image_job(self, task):
                return {"id": "job-1"}

        q = FakeQ(Host())
        body = {"kind": "image", "params": {"prompt": "cat", "engine": "h3", "length": 100000,
                                           "ref_paths": ["C:/Windows/win.ini"], "n": 3}}
        with mock.patch.object(tasks, "Q", q), \
             mock.patch.object(tasks, "save", lambda t: None), \
             mock.patch.object(tasks, "public", lambda t, **k: {"id": t.get("id"), "state": "waiting"}):
            resp = await tasks.h_submit(FakeRequest(body))
        self.assertEqual(resp.status, 202, resp.text)
        self.assertIn("called_with", seen)
        sub = q.submitted
        self.assertIsNotNone(sub)
        # H3 视频 n 被归一到 1，且 length/ref_paths 等只保留归一值
        self.assertEqual(len(sub["params_list"]), 1)
        p = sub["params_list"][0]
        self.assertEqual(p["engine"], "h3")
        self.assertEqual(p["length"], 107)
        self.assertEqual(p["duration"], 4.0)
        self.assertTrue(p["normalized"])
        self.assertEqual(p["n"], 1)
        self.assertEqual(p["batch_n"], 1)

    async def test_n_images_for_image_engine(self):
        class Host(object):
            def normalize_image(self, body):
                return {"engine": "moss", "kind": "image", "prompt": "cat", "negative": "",
                        "width": 1024, "height": 1024, "steps": 4, "cfg": 1.0, "draft": False,
                        "model": "MOSS", "loras": None, "ref_ids": [], "ref_paths": [],
                        "ref_count": 0, "h3_mode": None, "duration": None, "fps": None,
                        "length": None, "resolution": None, "n": 2}

            def make_image_job(self, task):
                return {"id": "job-x"}

        q = FakeQ(Host())
        body = {"kind": "image", "params": {"prompt": "cat", "engine": "moss", "n": 2}}
        with mock.patch.object(tasks, "Q", q), \
             mock.patch.object(tasks, "save", lambda t: None), \
             mock.patch.object(tasks, "public", lambda t, **k: {"id": t.get("id"), "state": "waiting"}):
            resp = await tasks.h_submit(FakeRequest(body))
        self.assertEqual(resp.status, 202, resp.text)
        ps = q.submitted["params_list"]
        self.assertEqual(len(ps), 2)
        self.assertEqual([p["index"] for p in ps], [0, 1])
        self.assertEqual([p["batch_n"] for p in ps], [2, 2])


if __name__ == "__main__":
    unittest.main()

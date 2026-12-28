# -*- coding: utf-8 -*-
"""下载 ONNX 版 bge-small-zh-v1.5（int8 量化，约 24MB）并验证编码质量。

路线选择依据（实测）：
  · sentence_transformers → 段错误 -1073741819
  · transformers.AutoTokenizer → 段错误 3221225477（Rust tokenizer 封装层崩）
  · tokenizers 库单独用 → OK（0.22.2，vocab 21128）
  · onnxruntime 1.20.1 → OK（CPUExecutionProvider）
  ⇒ 用 tokenizers + onnxruntime 手工组装，完全绕开 transformers/sentence_transformers。
"""
import os
import time
import urllib.request
from pathlib import Path

MIRROR = "https://hf-mirror.com"
REPO = "Xenova/bge-small-zh-v1.5"
DEST = Path(r"<WB_ROOT>\models\bge-onnx")
FILES = ["tokenizer.json", "config.json", "onnx/model_int8.onnx"]


def fetch(name, timeout=300):
    dst = DEST / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 0:
        return dst, "cached"
    url = "%s/%s/resolve/main/%s" % (MIRROR, REPO, name)
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 直连，不走代理
    with op.open(req, timeout=timeout) as r, dst.open("wb") as f:
        while True:
            c = r.read(1 << 20)
            if not c:
                break
            f.write(c)
    return dst, "downloaded"


for name in FILES:
    p, how = fetch(name)
    print("  %-24s %9d  %s" % (name, p.stat().st_size, how))

# ---------------- 编码验证 ----------------
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

tk = Tokenizer.from_file(str(DEST / "tokenizer.json"))
tk.enable_truncation(max_length=512)
tk.enable_padding(pad_id=0, pad_token="[PAD]")

so = ort.SessionOptions()
so.intra_op_num_threads = 4
sess = ort.InferenceSession(str(DEST / "onnx/model_int8.onnx"),
                            sess_options=so, providers=["CPUExecutionProvider"])
inp_names = [i.name for i in sess.get_inputs()]
print("ONNX 输入:", inp_names)


def encode(texts):
    encs = tk.encode_batch(texts)
    ids = np.array([e.ids for e in encs], dtype=np.int64)
    mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
    feed = {"input_ids": ids, "attention_mask": mask}
    if "token_type_ids" in inp_names:
        feed["token_type_ids"] = np.zeros_like(ids)
    hidden = sess.run(None, feed)[0]                 # [B, L, H]
    m = mask[..., None].astype(np.float32)
    pooled = (hidden * m).sum(1) / np.clip(m.sum(1), 1e-6, None)
    return pooled / np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9, None)


q = "MOSS 生图模型有没有版权限制"
texts = [q,
         "MOSS-Image-Base 采用 Apache 2.0 许可证，允许商用。",
         "多个插件共享一份向量索引，用于插件间通信。",
         "无交易带的下限是 8%，定义上限 22%。"]
t0 = time.time()
E = encode(texts)
dt = time.time() - t0
print("维度:", E.shape, "耗时 %.2fs" % dt)
sim = lambda a, b: float(np.dot(E[a], E[b]))
print("相关 vs 许可证: %.3f" % sim(0, 1))
print("相关 vs 向量索引: %.3f" % sim(0, 2))
print("相关 vs 无交易带: %.3f" % sim(0, 3))
ok = sim(0, 1) > sim(0, 2) and sim(0, 1) > sim(0, 3) and E.shape[1] == 512
print("RESULT:", "PASS" if ok else "FAIL")

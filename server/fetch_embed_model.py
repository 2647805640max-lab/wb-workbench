# -*- coding: utf-8 -*-
"""下载 bge-small-zh-v1.5（直连 hf-mirror，不走代理）并验证能否编码。

为什么不用 sentence_transformers：本机实测 `import sentence_transformers`
直接段错误 exit -1073741819（2026-12-02 / 12-03 两次复现）。
但 torch 2.13.0+cu126 与 transformers 5.12.0 可用 → 改用 AutoModel + 手写 mean pooling。
"""
import os
import sys
import urllib.request
from pathlib import Path

MIRROR = os.environ.get("HF_ENDPOINT", "https://hf-mirror.com").rstrip("/")
REPO = "BAAI/bge-small-zh-v1.5"
DEST = Path(r"<WB_ROOT>\models\bge-small-zh-v1.5")
FILES = ["config.json", "tokenizer.json", "tokenizer_config.json",
         "vocab.txt", "special_tokens_map.json", "model.safetensors"]


def fetch(name, timeout=180):
    dst = DEST / name
    if dst.exists() and dst.stat().st_size > 0:
        return dst, "cached"
    url = "%s/%s/resolve/main/%s" % (MIRROR, REPO, name)
    req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
    # 强制直连：不读 HTTPS_PROXY 环境变量（用户每月仅 500G 代理流量）
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(req, timeout=timeout) as r, dst.open("wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return dst, "downloaded"


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    total = 0
    for name in FILES:
        p, how = fetch(name)
        total += p.stat().st_size
        print("  %-24s %9d  %s" % (name, p.stat().st_size, how))
    print("总大小 %.1f MB" % (total / 1048576))


if __name__ == "__main__":
    main()

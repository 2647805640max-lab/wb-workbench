#!/usr/bin/env python3
# -*- coding: ascii -*-
"""Offline split of a fused-qkv MOSS-Image LoRA into the per-module layout that
the installed moss-image plugin (<COMFYUI_DIR> ComfyUI 0.37.0) exposes.

Why: MossM4lfoid.safetensors stores attention adapters as
    diffusion_model.layers.N.proj.qkv.lora_A.weight   [rank, in]
    diffusion_model.layers.N.proj.qkv.lora_B.weight   [3*out, rank]
but the 0.37.0 plugin builds proj["q"], proj["k"], proj["v"] as three separate
Linear modules (no fused qkv), so ComfyUI drops those 82 tensors per load
("lora key not loaded").  Splitting B along its output rows into q/k/v and
replicating A for q/k/v is mathematically identical to the fused layer:
    (B_j) @ (A)   for j in {q,k,v},  rows [0:out], [out:2out], [2out:3out].
Row order q,k,v matches Ostris nodes.py _qkv() -> block.proj["qkv"](y).chunk(3, -1)
and the existing split-key LoRAs (moss_image_charref_v2 / ohara_*).

Read-only with respect to the source file. The candidate is written under a NEW
name next to it (never overwrites unless --force is given) and is NOT activated:
config.json defaults.lora is intentionally left untouched.

Usage:
  python scripts\\split_qkv_lora_20261228.py              # dry-run + full audit
  python scripts\\split_qkv_lora_20261228.py --write      # write candidate + re-audit from disk

Exit codes: 0 = audit PASS (and file written when --write), 1 = audit FAIL,
2 = usage/input error, 3 = output already exists (use --force), 4 = write/reload failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

DEFAULT_SRC = Path(r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras\moss\MossM4lfoid.safetensors")
# Known-good split-key LoRAs already on this machine (used only as a schema oracle).
DEFAULT_REFS = [
    Path(r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras\moss_image_charref_v2.safetensors"),
    Path(r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI\models\loras\ohara_s1200.safetensors"),
]
# Modules the installed plugin's _Block.proj (ModuleDict) exposes (moss-image/model.py L84-91).
PLUGIN_PROJ = ("q", "k", "v", "o", "ffn_up_gate", "ffn_down")
KEY_RE = re.compile(r"^diffusion_model\.layers\.(\d+)\.proj\.(qkv|q|k|v|o|ffn_up_gate|ffn_down)\.lora_([AB])\.weight$")
EXPECTED_SUFFIXES = frozenset("proj.%s.lora_%s.weight" % (m, ab) for m in PLUGIN_PROJ for ab in ("A", "B"))


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def header_keys(path: Path):
    """Read only the safetensors JSON header (no tensor data)."""
    with open(path, "rb") as f:
        n = int.from_bytes(f.read(8), "little")
        hdr = json.loads(f.read(n).decode("utf-8"))
    keys = [k for k in hdr if k != "__metadata__"]
    return keys, hdr


def load_tensors(path: Path):
    import torch  # noqa: F401  (framework for safetensors)
    from safetensors import safe_open
    from safetensors.torch import load_file

    with safe_open(str(path), framework="pt", device="cpu") as f:
        meta = f.metadata() or {}
    return load_file(str(path), device="cpu"), meta


class Audit:
    def __init__(self):
        self.lines = []
        self.fails = 0

    def check(self, ok: bool, code: str, msg: str):
        self.lines.append("[%s] %-16s %s" % ("PASS" if ok else "FAIL", code, msg))
        if not ok:
            self.fails += 1
        return ok

    def info(self, code: str, msg: str):
        self.lines.append("[INFO] %-16s %s" % (code, msg))

    def dump(self):
        for line in self.lines:
            print(line)


def build(src, splits, issues):
    """Return new tensor dict from source tensors; record structural problems in issues."""
    import torch

    out = {}
    layer_parts = {}
    for k, v in src.items():
        m = KEY_RE.match(k)
        if not m:
            issues.append("unknown key (not in plugin schema): %s" % k)
            continue
        layer, module, ab = m.group(1), m.group(2), m.group(3)
        if module != "qkv":
            if k in out:
                issues.append("duplicate other key: %s" % k)
            out[k] = v
            continue
        layer_parts.setdefault(layer, {})[ab] = v

    for layer in sorted(layer_parts, key=int):
        parts = layer_parts[layer]
        if set(parts) != {"A", "B"}:
            issues.append("layer %s qkv has parts %s (need A and B)" % (layer, sorted(parts)))
            continue
        A, B = parts["A"], parts["B"]
        if A.dim() != 2 or B.dim() != 2:
            issues.append("layer %s qkv expects 2-D A/B, got %s/%s" % (layer, tuple(A.shape), tuple(B.shape)))
            continue
        if B.shape[1] != A.shape[0]:
            issues.append("layer %s rank mismatch A%s B%s" % (layer, tuple(A.shape), tuple(B.shape)))
            continue
        if B.shape[0] % 3:
            issues.append("layer %s B rows %d not divisible by 3" % (layer, B.shape[0]))
            continue
        Bq, Bk, Bv = B.chunk(3, dim=0)
        for part, Bp in (("q", Bq), ("k", Bk), ("v", Bv)):
            ka = "diffusion_model.layers.%s.proj.%s.lora_A.weight" % (layer, part)
            kb = "diffusion_model.layers.%s.proj.%s.lora_B.weight" % (layer, part)
            if ka in out or kb in out:
                issues.append("layer %s %s key collision" % (layer, part))
                continue
            out[ka] = A.contiguous().clone()
            out[kb] = Bp.contiguous().clone()
        # exact reversible partition: cat(q,k,v) must reproduce the fused B
        got = torch.cat((out["diffusion_model.layers.%s.proj.q.lora_B.weight" % layer],
                         out["diffusion_model.layers.%s.proj.k.lora_B.weight" % layer],
                         out["diffusion_model.layers.%s.proj.v.lora_B.weight" % layer]), dim=0)
        if not torch.equal(got, B):
            issues.append("layer %s B is not an exact q|k|v concatenation" % layer)
    return out, layer_parts


def main(argv=None):
    ap = argparse.ArgumentParser(description="Split fused-qkv MOSS LoRA into q/k/v keys (offline, auditable)")
    ap.add_argument("--input", default=str(DEFAULT_SRC))
    ap.add_argument("--output", default=None, help="default: <input stem>.qkvsplit.safetensors next to input")
    ap.add_argument("--reference", action="append", default=None, help="known-good split-key LoRA(s) used as schema oracle")
    ap.add_argument("--write", action="store_true", help="actually write the candidate (default: dry-run)")
    ap.add_argument("--force", action="store_true", help="allow overwriting an existing candidate")
    args = ap.parse_args(argv)

    import torch

    src_path = Path(args.input)
    if not src_path.is_file():
        sys.stderr.write("ERROR: input not found: %s\n" % src_path)
        return 2
    out_path = Path(args.output) if args.output else src_path.with_name(src_path.stem + ".qkvsplit.safetensors")
    if out_path.resolve() == src_path.resolve():
        sys.stderr.write("ERROR: output would overwrite the source file; choose a new file name\n")
        return 2
    if args.write and out_path.exists() and not args.force:
        sys.stderr.write("ERROR: candidate already exists (use --force to replace): %s\n" % out_path)
        return 3
    refs = [Path(r) for r in (args.reference if args.reference else [str(x) for x in DEFAULT_REFS])]

    au = Audit()
    src_tensors, src_meta = load_tensors(src_path)
    src_keys = list(src_tensors.keys())
    src_sha = sha256_file(src_path)
    au.info("source", "%s | %d tensors | %d bytes | sha256=%s" % (src_path, len(src_keys), src_path.stat().st_size, src_sha))

    # ---- source key census ----
    qkv_A = [k for k in src_keys if KEY_RE.match(k) and KEY_RE.match(k).group(2) == "qkv" and KEY_RE.match(k).group(3) == "A"]
    qkv_B = [k for k in src_keys if KEY_RE.match(k) and KEY_RE.match(k).group(2) == "qkv" and KEY_RE.match(k).group(3) == "B"]
    bad = [k for k in src_keys if not KEY_RE.match(k)]
    layers_qkv = sorted({int(KEY_RE.match(k).group(1)) for k in qkv_A + qkv_B})
    au.check(not bad, "src_schema", "all %d source keys match the MOSS LoRA key grammar (unknown=%d)" % (len(src_keys), len(bad)))
    au.check(len(qkv_A) == len(qkv_B) == len(layers_qkv) and len(layers_qkv) > 0, "src_qkv_pairs",
             "fused qkv: A=%d B=%d layers=%d -> %d layer pairs (layers %s..%s)" %
             (len(qkv_A), len(qkv_B), len(layers_qkv), len(layers_qkv), layers_qkv[0] if layers_qkv else "-", layers_qkv[-1] if layers_qkv else "-"))
    if qkv_B:
        b0 = src_tensors[qkv_B[0]]
        a0 = src_tensors[qkv_A[0]]
        au.info("src_shapes", "layer %d: A%s B%s dtype=%s" % (int(KEY_RE.match(qkv_A[0]).group(1)), tuple(a0.shape), tuple(b0.shape), a0.dtype))

    # ---- build candidate in memory ----
    issues = []
    out, layer_parts = build(src_tensors, set(layers_qkv), issues)
    au.check(not issues, "build", "candidate built with 0 structural problems" if not issues else "problems: %s" % "; ".join(issues[:5]))

    # ---- reference schema oracle (known-good split-key LoRAs) ----
    oracle_ok = True
    for rp in refs:
        if not rp.is_file():
            au.info("oracle", "reference missing, skipped: %s" % rp)
            continue
        rk, _hdr = header_keys(rp)
        ref_layers = sorted({int(KEY_RE.match(k).group(1)) for k in rk if KEY_RE.match(k)})
        ref_suffixes = set()
        bad_ref = 0
        for k in rk:
            m = KEY_RE.match(k)
            if not m:
                bad_ref += 1
                continue
            ref_suffixes.add(k.split(".layers.", 1)[1].split(".", 1)[1])
        au.check(bad_ref == 0 and ref_suffixes == set(EXPECTED_SUFFIXES), "oracle_schema",
                 "%s: %d tensors, %d layers, %d suffixes match plugin layout (q/k/v/o/ffn_up_gate/ffn_down x A/B)"
                 % (rp.name, len(rk), len(ref_layers), len(ref_suffixes)))
        if ref_suffixes != set(EXPECTED_SUFFIXES):
            oracle_ok = False

    # ---- candidate key audit ----
    out_keys = set(out.keys())
    out_layers = sorted({int(KEY_RE.match(k).group(1)) for k in out_keys if KEY_RE.match(k)})
    out_suffixes = {k.split(".layers.", 1)[1].split(".", 1)[1] for k in out_keys if KEY_RE.match(k)}
    qkv_left = [k for k in out_keys if ".qkv." in k]
    au.check(not qkv_left, "no_qkv_left", "candidate has 0 fused '.qkv.' keys")
    au.check(out_suffixes == set(EXPECTED_SUFFIXES), "out_schema",
             "candidate per-layer suffixes = %d == plugin layout (%s)" % (len(out_suffixes), ",".join(sorted(out_suffixes))))
    au.check(out_layers == layers_qkv, "out_layers", "candidate layers %s..%s (%d) == source fused layers" %
             (out_layers[0] if out_layers else "-", out_layers[-1] if out_layers else "-", len(out_layers)))
    au.check(len(out) == len(src_keys) - len(qkv_A) - len(qkv_B) + 6 * len(layers_qkv), "out_count",
             "candidate tensors %d = source %d - fused %d + split %d" %
             (len(out), len(src_keys), len(qkv_A) + len(qkv_B), 6 * len(layers_qkv)))

    # every source tensor accounted for exactly once: 246 copied + 82 fused -> 41 layers x 6 split keys
    src_others = [k for k in src_keys if not (KEY_RE.match(k) and KEY_RE.match(k).group(2) == "qkv")]
    others_ok = all(torch.equal(out[k], src_tensors[k]) and out[k].dtype == src_tensors[k].dtype for k in src_others)
    au.check(others_ok and len(src_others) == 246, "others_payload",
             "non-qkv tensors copied bit-exact: %d (o/ffn_up_gate/ffn_down x A/B x 41 layers)" % len(src_others))

    shapes = {}
    for k in sorted(out):
        shapes.setdefault(tuple(out[k].shape), []).append(k)
    au.info("out_shapes", " | ".join("%dx%d x%d" % (s[0], s[1], len(v)) for s, v in sorted(shapes.items(), key=lambda kv: (-kv[0][0], -kv[0][1]))))

    split_payload_ok = True
    for layer in layers_qkv:
        L = str(layer)
        A_src = src_tensors["diffusion_model.layers.%s.proj.qkv.lora_A.weight" % L]
        B_src = src_tensors["diffusion_model.layers.%s.proj.qkv.lora_B.weight" % L]
        Bq, Bk, Bv = B_src.chunk(3, dim=0)
        for part, Bp in (("q", Bq), ("k", Bk), ("v", Bv)):
            ka = "diffusion_model.layers.%s.proj.%s.lora_A.weight" % (L, part)
            kb = "diffusion_model.layers.%s.proj.%s.lora_B.weight" % (L, part)
            if not (torch.equal(out[ka], A_src) and out[ka].dtype == A_src.dtype and
                    torch.equal(out[kb], Bp) and out[kb].dtype == B_src.dtype):
                split_payload_ok = False
                break
        rec = torch.cat([out["diffusion_model.layers.%s.proj.%s.lora_B.weight" % (L, p)] for p in ("q", "k", "v")], dim=0)
        if not torch.equal(rec, B_src):
            split_payload_ok = False
    au.check(split_payload_ok, "split_payload",
             "all %d layers: A copied to q/k/v, B rows partitioned q|k|v, cat(q,k,v)==source B bit-exact (payload conserved)" % len(layers_qkv))

    # dropped / extra accounting: source -> output mapping
    mapped_src = set(src_others) | set(qkv_A) | set(qkv_B)
    dropped = sorted(set(src_keys) - mapped_src)
    extra_new = len(out) - len(src_others) - 6 * len(layers_qkv)
    au.check(not dropped and extra_new == 0, "accounting",
             "source keys mapped=%d dropped=%d; new split keys=%d unexplained_extra=%d" %
             (len(mapped_src), len(dropped), 6 * len(layers_qkv), extra_new))
    total_missing = sum(1 for k in out_keys if not (out.get(k) is not None))
    au.check(total_missing == 0, "out_tensors", "candidate holds %d tensors (expected %d)" % (len(out), len(out_keys)))

    # ---- write + reload audit ----
    written = False
    if args.write and au.fails == 0:
        try:
            from safetensors.torch import save_file
            tmp = out_path.with_name(out_path.name + ".tmp")
            save_file(out, str(tmp), metadata=src_meta or None)
            tmp.replace(out_path)
            written = True
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("ERROR: write failed: %r\n" % (e,))
            return 4
        re_tensors, re_meta = load_tensors(out_path)
        re_ok = set(re_tensors) == out_keys and all(torch.equal(re_tensors[k], out[k]) for k in out_keys)
        au.check(re_ok, "reload", "reloaded candidate: %d tensors bit-identical to in-memory candidate; metadata keys=%s"
                 % (len(re_tensors), ",".join(sorted((re_meta or {}).keys()))[:80]))
        au.info("candidate", "%s | %d bytes | sha256=%s" % (out_path, out_path.stat().st_size, sha256_file(out_path)))
        src_after = sha256_file(src_path)
        au.check(src_after == src_sha, "source_untouched", "source sha256 unchanged after write (%s)" % src_after[:16])
    elif not args.write:
        au.info("dry_run", "no file written; re-run with --write to create %s" % out_path)

    print("== split_qkv_lora_20261228 :: %s ==" % ("WRITE" if args.write else "DRY-RUN"))
    au.dump()
    print("RESULT: %s (fails=%d)%s" % ("PASS" if au.fails == 0 else "FAIL", au.fails,
                                       "" if not written else " | candidate written"))
    return 0 if au.fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

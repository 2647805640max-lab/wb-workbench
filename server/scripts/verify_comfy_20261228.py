#!/usr/bin/env python3
# -*- coding: ascii -*-
"""Offline static validator for wb_pcapi -> ComfyUI (MOSS-Image) API workflows.

Read-only. It only parses files: workflow JSON, ComfyUI Python sources,
extra_model_paths.yaml and the model directory listing. It never imports
ComfyUI, never opens a socket, never starts/stops an engine and never touches
/api/mode. Safe to run while the phone is using the text model.

Usage (Windows dev python 3.10):
    python scripts/verify_comfy_20261228.py
    python scripts/verify_comfy_20261228.py --workflow workflows/moss_txt2img.json
    python scripts/verify_comfy_20261228.py --workflow <SANDBOX>/workspace\\moss-image-8gb-ref.json
    python scripts/verify_comfy_20261228.py --comfy-root <COMFYUI_DIR>\\ComfyUI_windows_portable\\ComfyUI --json

Checks per workflow:
  * JSON parses; top-level is a node map (keys starting with "_" are ignored,
    they are workflow comments / stripped before submit)
  * every class_type exists in the installed ComfyUI (static source scan of
    nodes.py + comfy_extras + custom_nodes; no import)
  * every [node_id, output_index] link resolves to an existing node
  * at least one SaveImage; every node should be reachable from SaveImage
  * model files named by MOSSImageUNETLoader / MOSSImageCLIPLoader / VAELoader /
    LoraLoaderModelOnly / LoadImage exist on disk (respects
    extra_model_paths.yaml); size is reported
  * sampler / size / batch_size sanity for the 8 GB RTX 4060 Laptop
  * wb_api.build_workflow template contract (for files under workflows/):
    node 4=CLIPTextEncode "{{PROMPT}}", 5=CLIPTextEncode "{{NEGATIVE}}",
    6=EmptyFlux2LatentImage width/height, 7=ModelSamplingSD3 shift,
    9=KSampler seed/steps/cfg/sampler_name/scheduler, 11=SaveImage
    filename_prefix, plus MOSSImageUNETLoader (model_version()/_apply_lora())
  * known-broken node families on this install: Ostris reference/edit nodes
    (TextEncodeMOSSImageOstrisEdit / MOSSImageOstrisEditModelPatch) need the
    native comfy.ldm.moss_image core introduced in ComfyUI >= 0.42; this
    install is 0.37.0 and the moss-image plugin has no pe_embedder, so any
    workflow using them fails at KSampler time
    ("'MOSSImageTransformer' object has no attribute 'pe_embedder'").

Exit codes: 0 = all workflows PASS (warnings allowed), 1 = at least one FAIL,
2 = usage / environment error (e.g. comfy root not found).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

try:  # keep Windows cp936 consoles from blowing up on any stray non-ASCII path
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_COMFY_ROOT = Path(os.environ.get("COMFY_ROOT", r"<COMFYUI_DIR>\ComfyUI_windows_portable\ComfyUI"))

# Nodes that are known not to work on this install (see module docstring).
BROKEN_NODE_REASONS = {
    "TextEncodeMOSSImageOstrisEdit": "needs native comfy.ldm.moss_image core (ComfyUI >= 0.42); Ostris nodes call dit.pe_embedder/dit.text_embedder(3 args)/block.fused_qkv which the 0.37.0 moss-image plugin model lacks",
    "MOSSImageOstrisEditModelPatch": "needs native comfy.ldm.moss_image core (ComfyUI >= 0.42); fails at KSampler: 'MOSSImageTransformer' object has no attribute 'pe_embedder' (comfy.log L2138/L2239, 2026-12-27 15:41)",
}
# Nodes from the ShenDuMao edit package: the package fails to import at startup
# on this install (comfy.log L61-L75), so none of its nodes exist in the graph.
SHENDUMAO_HINT = "ComfyUI-ShenDuMao-MOSS-Edit fails to import on startup (comfy.log L61-L75: No module named 'comfy.ldm.moss_image')"

SAMPLERS = {
    "euler", "euler_ancestral", "heun", "heunpp2", "dpm_2", "dpm_2_ancestral", "lms",
    "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_sde_gpu",
    "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_2m_sde_gpu", "dpmpp_3m_sde", "dpmpp_3m_sde_gpu",
    "ddpm", "lcm", "ipndm", "ipndm_v", "deis", "ddim", "uni_pc", "uni_pc_bh2",
}
SCHEDULERS = {"normal", "karras", "exponential", "sgm_uniform", "simple", "ddim_uniform",
              "beta", "linear_quadratic", "kl_optimal"}

MODEL_LOADER_INPUTS = {
    # class_type: (input key, folder kind)
    "MOSSImageUNETLoader": ("unet_name", "diffusion_models"),
    "MOSSImageCLIPLoader": ("clip_name", "text_encoders"),
    "VAELoader": ("vae_name", "vae"),
    "LoraLoaderModelOnly": ("lora_name", "loras"),
    "CheckpointLoaderSimple": ("ckpt_name", "checkpoints"),
}

MODEL_KINDS = ("checkpoints", "loras", "vae", "text_encoders", "diffusion_models",
               "clip", "clip_vision", "ipadapter", "controlnet", "upscale_models",
               "embeddings", "facerestore_models", "style_models", "ultralytics")


# --------------------------------------------------------------------------
# Environment scanning (offline)
# --------------------------------------------------------------------------
class ComfyEnv:
    def __init__(self, root: Path):
        self.root = root
        self.version = self._read_version()
        self.has_native_moss = (root / "comfy" / "ldm" / "moss_image" / "model.py").is_file()
        self.node_names = self._scan_node_names()
        self.model_dirs = self._model_dirs()
        self.plugin_has_pe = self._plugin_has("self.pe_embedder")
        self.plugin_has_fused = self._plugin_has("fused_qkv")

    def _read_version(self) -> str:
        p = self.root / "comfyui_version.py"
        try:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', p.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1)
        except OSError:
            pass
        return "unknown"

    def _plugin_has(self, needle: str) -> bool:
        p = self.root / "custom_nodes" / "moss-image" / "model.py"
        try:
            return needle in p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    def _iter_py(self):
        yield self.root / "nodes.py"
        ex = self.root / "comfy_extras"
        if ex.is_dir():
            yield from sorted(ex.glob("*.py"))
        cn = self.root / "custom_nodes"
        if cn.is_dir():
            for p in sorted(cn.rglob("*.py")):
                parts = {x.lower() for x in p.parts}
                if "__pycache__" in parts or "tests" in parts or "test" in parts:
                    continue
                yield p

    def _scan_node_names(self) -> set:
        names = set()
        cls_re = re.compile(r"^\s*class\s+([A-Za-z_]\w*)\s*\(", re.M)
        nid_re = re.compile(r"""node_id\s*=\s*["']([\w.\-]+)["']""")
        map_re = re.compile(r"NODE_CLASS_MAPPINGS\s*=\s*\{(.*?)\}", re.S)
        key_re = re.compile(r"""["']([\w.\-]+)["']\s*:""")
        for p in self._iter_py():
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            names.update(cls_re.findall(text))
            names.update(nid_re.findall(text))
            for body in map_re.findall(text):
                names.update(key_re.findall(body))
        return names

    def _model_dirs(self) -> dict:
        dirs = {k: [self.root / "models" / k] for k in MODEL_KINDS}
        yml = self.root / "extra_model_paths.yaml"
        try:
            lines = yml.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        base = None
        mapping = {}
        section_open = False

        def flush():
            for k, v in mapping.items():
                if k not in dirs:
                    continue
                if base:
                    d = Path(base) / v
                else:
                    d = self.root / v
                if d not in dirs[k]:
                    dirs[k].append(d)

        for raw in lines:
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip())
            body = line.strip()
            if indent == 0 and body.endswith(":"):
                if section_open:
                    flush()
                base = None
                mapping = {}
                section_open = True
                continue
            if not section_open or ":" not in body:
                continue
            k, v = body.split(":", 1)
            k, v = k.strip(), v.strip().strip("'\"")
            if k == "base_path":
                base = v
            else:
                mapping[k] = v
        if section_open:
            flush()
        return dirs

    def find_model(self, kind: str, name: str, allow_subdir: bool = True):
        if not name:
            return None
        for d in self.model_dirs.get(kind, []):
            try:
                if allow_subdir:
                    p = d / name
                else:
                    p = d / Path(name).name
                if p.is_file():
                    return p
                # some installs store files flat under models/<kind>
                if not allow_subdir:
                    p2 = d / Path(name).name
                    if p2.is_file():
                        return p2
            except OSError:
                continue
        return None


# --------------------------------------------------------------------------
# Workflow checks
# --------------------------------------------------------------------------
class Report:
    def __init__(self, label: str):
        self.label = label
        self.items = []  # (level, code, msg)

    def add(self, level, code, msg):
        self.items.append((level, code, msg))

    def ok(self, code, msg):
        self.add("PASS", code, msg)

    def fail(self, code, msg):
        self.add("FAIL", code, msg)

    def warn(self, code, msg):
        self.add("WARN", code, msg)

    def info(self, code, msg):
        self.add("INFO", code, msg)

    def counts(self):
        c = {"PASS": 0, "FAIL": 0, "WARN": 0, "INFO": 0}
        for lvl, _, _ in self.items:
            c[lvl] = c.get(lvl, 0) + 1
        return c


def _is_link(v):
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], (str, int)) and isinstance(v[1], int) \
        and not isinstance(v[0], bool) and isinstance(v[1], int)


def check_workflow(path: Path, env: ComfyEnv, production: bool) -> Report:
    rep = Report(str(path))
    try:
        raw = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except Exception as e:  # noqa: BLE001
        rep.fail("json", "JSON parse failed: %r" % (e,))
        return rep
    if not isinstance(data, dict) or not data:
        rep.fail("shape", "top-level must be a non-empty JSON object (API format)")
        return rep
    nodes = {str(k): v for k, v in data.items() if not str(k).startswith("_")}
    stray = [k for k in data if str(k).startswith("_")]
    if stray:
        rep.info("meta", "ignored top-level non-node keys: %s" % ", ".join(stray))
    if not all(isinstance(v, dict) and isinstance(v.get("class_type"), str) for v in nodes.values()):
        rep.fail("shape", "every node needs a string class_type")
        return rep
    rep.ok("json", "JSON parses (%d nodes)" % len(nodes))

    # ---- class_type availability ----
    unknown = sorted({v["class_type"] for v in nodes.values() if v["class_type"] not in env.node_names})
    if unknown:
        rep.fail("class_type", "class_type not found in installed ComfyUI (static scan): %s" % ", ".join(unknown))
    else:
        rep.ok("class_type", "all %d node classes exist in ComfyUI %s" % (len({v["class_type"] for v in nodes.values()}), env.version))

    # ---- links ----
    bad_links = []
    refs = {nid: set() for nid in nodes}
    for nid, node in nodes.items():
        for k, v in (node.get("inputs") or {}).items():
            if _is_link(v):
                src = str(v[0])
                if src not in nodes:
                    bad_links.append("%s.%s -> missing node %s" % (nid, k, src))
                else:
                    refs[nid].add(src)
    if bad_links:
        rep.fail("links", "broken links: %s" % "; ".join(bad_links[:8]))
    else:
        rep.ok("links", "all node links resolve")

    # ---- outputs / reachability ----
    save_like = {nid for nid, n in nodes.items() if n["class_type"] in ("SaveImage", "PreviewImage", "SaveAnimatedWEBP")}
    if not save_like:
        rep.fail("output", "no SaveImage/PreviewImage node")
    else:
        seen, stack = set(), list(save_like)
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(refs.get(cur, ()))
        orphan = sorted(set(nodes) - seen, key=lambda x: (len(x), x))
        if orphan:
            rep.warn("unreachable", "nodes not feeding any SaveImage/PreviewImage: %s" % ", ".join(orphan))
        else:
            rep.ok("output", "%d SaveImage-like node(s); every node feeds an output" % len(save_like))
        # a sampler must feed an output
        if not any(nodes[n]["class_type"].startswith("KSampler") for n in seen):
            rep.warn("sampler", "no KSampler feeds an output node")
        if not any(nodes[n]["class_type"].startswith(("VAEDecode", "VAEDecodeTiled")) for n in seen):
            rep.warn("vae", "no VAEDecode feeds an output node")

    # ---- models ----
    missing, found = [], []
    for nid, node in nodes.items():
        ct = node["class_type"]
        inp = node.get("inputs") or {}
        if ct in MODEL_LOADER_INPUTS:
            key, kind = MODEL_LOADER_INPUTS[ct]
            name = inp.get(key)
            if not name:
                missing.append("%s.%s empty" % (nid, key))
                continue
            p = env.find_model(kind, str(name))
            if p:
                found.append("%s %s -> %s (%.1f MB)" % (kind, name, p, p.stat().st_size / 1e6))
            else:
                missing.append("%s %s (kind=%s) not found in %s" % (nid, name, kind,
                             ", ".join(str(d) for d in env.model_dirs.get(kind, []))))
        elif ct == "LoadImage":
            name = inp.get("image")
            if name and not (env.root / "input" / str(name)).is_file():
                missing.append("%s LoadImage %s not in %s" % (nid, name, env.root / "input"))
    if missing:
        rep.fail("model_files", "missing model/image files: %s" % "; ".join(missing[:8]))
    else:
        rep.ok("model_files", "%d loader file(s) exist: %s" % (len(found), " | ".join(found[:5])))

    # ---- sampler / size / batch sanity ----
    issues, warns = [], []
    for nid, node in nodes.items():
        ct, inp = node["class_type"], node.get("inputs") or {}
        if ct in ("KSampler", "KSamplerAdvanced"):
            if ct == "KSampler" and not isinstance(inp.get("seed"), int):
                issues.append("%s.seed not int (%r)" % (nid, inp.get("seed")))
            steps = inp.get("steps")
            if not isinstance(steps, int) or not (1 <= steps <= 100):
                issues.append("%s.steps out of 1..100 (%r)" % (nid, steps))
            cfg = inp.get("cfg")
            if not isinstance(cfg, (int, float)) or not (0.0 <= float(cfg) <= 20.0):
                issues.append("%s.cfg out of 0..20 (%r)" % (nid, cfg))
            if inp.get("sampler_name") not in SAMPLERS:
                issues.append("%s.sampler_name unknown (%r)" % (nid, inp.get("sampler_name")))
            if inp.get("scheduler") not in SCHEDULERS:
                issues.append("%s.scheduler unknown (%r)" % (nid, inp.get("scheduler")))
            if not isinstance(inp.get("denoise"), (int, float)) or not (0.0 < float(inp["denoise"]) <= 1.0):
                issues.append("%s.denoise out of (0,1] (%r)" % (nid, inp.get("denoise")))
            for req in ("model", "positive", "negative", "latent_image"):
                if not _is_link(inp.get(req)):
                    issues.append("%s.%s not linked" % (nid, req))
        if ct in ("EmptyFlux2LatentImage", "EmptyLatentImage", "EmptySD3LatentImage"):
            for key in ("width", "height"):
                val = inp.get(key)
                if not isinstance(val, int) or val < 256 or val > 2048 or val % 16:
                    issues.append("%s.%s invalid for MOSS (%r; int 256..2048, multiple of 16)" % (nid, key, val))
            bs = inp.get("batch_size", 1)
            if not isinstance(bs, int) or bs != 1:
                msg = "%s.batch_size=%r: recommend 1 on 8GB (queue n jobs serially instead of true batch)" % (nid, bs)
                (issues if production else warns).append(msg)
    if issues:
        rep.fail("params", "param problems: %s" % "; ".join(issues[:8]))
    else:
        rep.ok("params", "sampler / size / batch_size sanity OK")
    for w in warns:
        rep.warn("params", w)

    # ---- wb_api.build_workflow template contract ----
    contract = {
        "4": ("CLIPTextEncode", "text", "{{PROMPT}}"),
        "5": ("CLIPTextEncode", "text", "{{NEGATIVE}}"),
        "6": ("EmptyFlux2LatentImage", "width", None),
        "7": ("ModelSamplingSD3", "shift", None),
        "9": ("KSampler", "seed", None),
        "11": ("SaveImage", "filename_prefix", None),
    }
    cbad = []
    for nid, (cls, key, placeholder) in contract.items():
        node = nodes.get(nid)
        if not node:
            cbad.append("node %s missing" % nid)
            continue
        if node["class_type"] != cls:
            cbad.append("node %s is %s (expected %s)" % (nid, node["class_type"], cls))
        inp = node.get("inputs") or {}
        if key not in inp:
            cbad.append("node %s lacks inputs.%s" % (nid, key))
        elif placeholder is not None and inp.get(key) != placeholder:
            cbad.append("node %s.inputs.%s=%r (expected %r)" % (nid, key, inp.get(key), placeholder))
    k9 = nodes.get("9", {}).get("inputs") or {}
    for key in ("seed", "steps", "cfg", "sampler_name", "scheduler", "denoise"):
        if key not in k9:
            cbad.append("node 9 KSampler lacks inputs.%s" % key)
    if not any(n["class_type"] == "MOSSImageUNETLoader" for n in nodes.values()):
        cbad.append("no MOSSImageUNETLoader (wb_api.model_version()/_apply_lora need it)")
    if cbad:
        (rep.fail if production else rep.warn)("wb_api_contract",
            "wb_api.build_workflow contract mismatch: %s" % "; ".join(cbad))
    else:
        rep.ok("wb_api_contract", "template contract matches wb_api.build_workflow (ids 4/5/6/7/9/11 + MOSSImageUNETLoader)")

    # ---- known-broken experimental nodes on this install ----
    used_broken = sorted({ct for ct in (n["class_type"] for n in nodes.values()) if ct in BROKEN_NODE_REASONS})
    if used_broken:
        if env.has_native_moss:
            rep.warn("experimental", "uses Ostris edit nodes %s; native comfy.ldm.moss_image exists here, verify with a real run" % ", ".join(used_broken))
        else:
            rep.fail("experimental",
                     "uses %s but this install has NO comfy.ldm.moss_image core (ComfyUI %s). %s. Replace with the production text2img template or use ComfyUI >= 0.42."
                     % (", ".join(used_broken), env.version, BROKEN_NODE_REASONS[used_broken[0]]))
    if any("ShenDuMao" in ct for ct in (n["class_type"] for n in nodes.values())):
        rep.fail("experimental", SHENDUMAO_HINT)
    return rep


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="Offline static validator for MOSS-Image ComfyUI workflows")
    ap.add_argument("--workflow", action="append", default=[], help="workflow JSON (repeatable). Default: workflows/*.json under wb_pcapi")
    ap.add_argument("--comfy-root", default=str(DEFAULT_COMFY_ROOT), help="ComfyUI install root (default: %(default)s)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    env_root = Path(args.comfy_root)
    if not (env_root / "nodes.py").is_file():
        sys.stderr.write("ERROR: comfy root not found (no nodes.py): %s\n" % env_root)
        return 2
    env = ComfyEnv(env_root)

    prod_files = sorted((ROOT / "workflows").glob("*.json"))
    configured = None
    default_lora = None
    try:
        # Read-only: only the non-secret comfy.workflow pointer / defaults.lora are used.
        cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        configured = (cfg.get("comfy") or {}).get("workflow")
        default_lora = (cfg.get("defaults") or {}).get("lora")
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("WARN: cannot read comfy.workflow from config.json: %r\n" % (e,))
    if args.workflow:
        paths = []
        for w in args.workflow:
            p = Path(w)
            if not p.is_absolute():
                p = (ROOT / p) if (ROOT / p).exists() else (Path.cwd() / p)
            paths.append(p.resolve())
    else:
        paths = list(prod_files)
        if configured:
            cp = (ROOT / configured).resolve()
            if cp not in {p.resolve() for p in paths}:
                paths.append(cp)
    if not paths:
        sys.stderr.write("ERROR: no workflow files given/found\n")
        return 2

    prod_set = {p.resolve() for p in prod_files}
    if configured and not args.workflow:
        cp = (ROOT / configured).resolve()
        prod_set.add(cp)  # the template wb_api really serves is held to the production contract
    repports = []
    for p in paths:
        if not p.is_file():
            r = Report(str(p))
            r.fail("exists", "workflow file not found")
            repports.append(r)
            continue
        repports.append(check_workflow(p, env, production=(p.resolve() in prod_set)))

    # wb_api injects defaults.lora into the cloned template at submit time
    # (_apply_lora), so the LoRA file is not part of the workflow JSON itself.
    if not args.workflow and isinstance(default_lora, dict):
        r = Report("config.json defaults.lora (injected by wb_api at submit time)")
        if default_lora.get("enabled"):
            name = str(default_lora.get("name") or "")
            lp = env.find_model("loras", name)
            if name and lp:
                r.ok("default_lora", "enabled: %s strength=%s trigger=%r -> %s (%.1f MB)"
                     % (name, default_lora.get("strength"), default_lora.get("trigger"), lp, lp.stat().st_size / 1e6))
            else:
                r.fail("default_lora", "enabled but lora file not found in loras dirs: %r" % name)
        else:
            r.info("default_lora", "disabled in config.json; template is used as-is")
        repports.append(r)

    tot = {"PASS": 0, "FAIL": 0, "WARN": 0, "INFO": 0}
    for r in repports:
        for k, v in r.counts().items():
            tot[k] += v

    if args.json:
        out = {
            "comfy_root": str(env.root), "comfyui_version": env.version,
            "has_native_moss_core": env.has_native_moss,
            "moss_plugin_has_pe_embedder": env.plugin_has_pe,
            "moss_plugin_has_fused_qkv": env.plugin_has_fused,
            "results": [{"workflow": r.label, "items": [{"level": l, "code": c, "msg": m} for l, c, m in r.items]} for r in repports],
            "totals": tot, "exit_code": 0 if tot["FAIL"] == 0 else 1,
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=True, indent=2) + "\n")
    else:
        print("== MOSS-Image workflow static check (offline, read-only) ==")
        print("comfy_root : %s" % env.root)
        print("configured : %s" % (configured or "(config.json comfy.workflow not readable; checking workflows/*.json only)"))
        print("core       : ComfyUI %s | native comfy.ldm.moss_image=%s | plugin pe_embedder=%s fused_qkv=%s"
              % (env.version, env.has_native_moss, env.plugin_has_pe, env.plugin_has_fused))
        for r in repports:
            print("\n[%s]" % r.label)
            for lvl, code, msg in r.items:
                print("  [%s] %-15s %s" % (lvl, code, msg))
            c = r.counts()
            print("  -> %s (pass=%d fail=%d warn=%d)" % ("PASS" if c["FAIL"] == 0 else "FAIL", c["PASS"], c["FAIL"], c["WARN"]))
        print("\nTOTAL: %d check group(s) | pass=%d fail=%d warn=%d" % (len(repports), tot["PASS"], tot["FAIL"], tot["WARN"]))
        print("RESULT: %s" % ("PASS" if tot["FAIL"] == 0 else "FAIL"))
    return 0 if tot["FAIL"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

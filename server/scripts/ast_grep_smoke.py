#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ast_grep_smoke.py - ast-grep（MIT，Rust）结构化搜索冒烟自检。

只读：全部样本/输出都在临时目录生成，不读也不改项目或用户文件。

用法：
  python scripts\\ast_grep_smoke.py
  python scripts\\ast_grep_smoke.py --json
  python scripts\\ast_grep_smoke.py --keep      # 保留临时样本供人工查看
  ... --ast-grep <PYTHON_DIR>\\Scripts\\ast-grep.exe

自检内容（任一断言失败 -> 退出码 1；全部通过 -> 0；找不到 ast-grep -> 2）：
  1. pattern `def $F($$$ARGS): $$$BODY` + `--lang python --json`
     样本有 4 个真实 def（alpha/beta/method/nested）和 3 个注释/docstring/字符串里的伪 def。
     断言 ast-grep 恰好命中 4 个且名字正确、退出码 0；对照正则 \\bdef 会误报 7 个。
  2. YAML 规则 scripts/ast_grep_rules/python-bare-except.yml + `scan --json`
     样本有 1 个裸 except（第 5 行）、1 个 except ValueError、2 处注释/字符串里的 "except:"。
     断言 ast-grep 恰好命中 1 条、命中节点从第 3 行 try 开始且匹配文本含裸 "except:"；
     对照正则（只看字面）误报 3 行（第 1/5/15 行）。
  3. 无命中时 ast-grep 退出码 1、JSON 为 []。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RULE_FILE = HERE / "ast_grep_rules" / "python-bare-except.yml"
DEF_PATTERN = "def $F($$$ARGS): $$$BODY"
NO_MATCH_PATTERN = "def zzz_never_matches($$$A): $$$B"
EXPECTED_DEF_NAMES = ["alpha", "beta", "method", "nested"]
EXPECTED_RULE_MATCH_LINE_1BASED = 3   # ast-grep 命中整个 try 语句节点（裸 except 在节点内第 5 行）
BARE_EXCEPT_LINE_1BASED = 5
TIMEOUT_SEC = 60

SAMPLE_PY = '''# def fake_comment(x): only a comment, not code
def alpha(a, b):
    """def fake_docstring(): only a docstring, not code"""
    s = "def fake_string(y): pass"
    return a + b

def beta():
    return 1

class Worker:
    def method(self, z=1):
        def nested(q):
            return q
        return nested(z)
'''

SAMPLE_RULES_PY = '''# except: inside a comment, not an exception handler
def risky():
    try:
        return 1
    except:
        return 0

def safe():
    try:
        return 1
    except ValueError:
        return 0

def decoy():
    text = "except: inside a string, not an exception handler"
    return text
'''


def find_binary(explicit: str | None) -> str | None:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("AST_GREP_BIN")
    if env:
        candidates.append(env)
    for name in ("ast-grep", "ast-grep.exe", "sg"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    exe_dir = Path(sys.executable).resolve().parent
    for name in ("ast-grep.exe", "ast-grep", "sg.exe", "sg"):
        cand = exe_dir / name
        if cand.is_file():
            candidates.append(str(cand))
    for cand in candidates:
        path = Path(cand).expanduser()
        if path.is_file():
            return str(path.resolve())
    return None


def run_ag(binary: str, args: list[str]) -> dict:
    cmd = [binary] + args
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return {"cmd": cmd, "returncode": None, "stdout": "", "stderr": "timeout"}
    except OSError as exc:
        return {"cmd": cmd, "returncode": None, "stdout": "", "stderr": type(exc).__name__}
    return {
        "cmd": cmd,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": (proc.stderr or "").strip(),
    }


def json_array(stdout: str):
    try:
        data = json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, list) else None


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(
        prog="ast_grep_smoke.py",
        description="Self-check ast-grep structural search on temporary Python fixtures.",
    )
    parser.add_argument("--ast-grep", metavar="PATH", help="path to ast-grep/sg binary")
    parser.add_argument("--json", action="store_true", help="emit one machine-readable JSON summary")
    parser.add_argument("--keep", action="store_true", help="keep the temporary workdir")
    args = parser.parse_args(argv)

    binary = find_binary(args.ast_grep)
    if binary is None:
        print(
            "ast_grep_smoke: ast-grep/sg binary not found (pip install ast-grep-cli, "
            "or npm install -g @ast-grep/cli, or pass --ast-grep PATH)",
            file=sys.stderr,
        )
        return 2
    if not RULE_FILE.is_file():
        print(f"ast_grep_smoke: rule file missing: {RULE_FILE}", file=sys.stderr)
        return 2

    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str) -> bool:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        return bool(ok)

    workdir = Path(tempfile.mkdtemp(prefix="ast_grep_smoke_"))
    try:
        sample_py = workdir / "sample.py"
        sample_rules_py = workdir / "rules_sample.py"
        sample_py.write_text(SAMPLE_PY, encoding="utf-8", newline="\n")
        sample_rules_py.write_text(SAMPLE_RULES_PY, encoding="utf-8", newline="\n")

        # --- 1. structural pattern: real defs only ---------------------------------
        version_run = run_ag(binary, ["--version"])
        version_text = (version_run["stdout"] or "").strip() or "(no stdout)"
        check(
            "ast-grep executable & --version",
            version_run["returncode"] == 0 and "ast-grep" in version_text.lower(),
            f"rc={version_run['returncode']} version={version_text!r}",
        )

        pattern_run = run_ag(
            binary, ["run", "--pattern", DEF_PATTERN, "--lang", "python", "--json", str(sample_py)]
        )
        pattern_json = json_array(pattern_run["stdout"])
        matched_names: list[str] = []
        if pattern_json:
            for item in pattern_json:
                try:
                    matched_names.append(
                        item["metaVariables"]["single"]["F"]["text"]
                    )
                except (KeyError, TypeError):
                    matched_names.append("<unparsed>")
        check(
            "pattern: Python def via --json",
            pattern_run["returncode"] == 0
            and pattern_json is not None
            and sorted(matched_names) == sorted(EXPECTED_DEF_NAMES),
            f"rc={pattern_run['returncode']} count={len(pattern_json or [])} "
            f"names={sorted(matched_names)} expected={EXPECTED_DEF_NAMES}",
        )
        regex_defs = re.findall(r"\bdef\s+([A-Za-z_]\w*)\s*\(", SAMPLE_PY)
        check(
            "regex baseline has false positives on comment/docstring/string",
            len(regex_defs) == 7 and len(regex_defs) > len(EXPECTED_DEF_NAMES),
            f"regex matches={len(regex_defs)} {sorted(regex_defs)} vs ast-grep={len(EXPECTED_DEF_NAMES)}",
        )

        # --- 2. YAML rule: bare except only ---------------------------------------
        rule_run = run_ag(
            binary, ["scan", "--rule", str(RULE_FILE), "--json", str(sample_rules_py)]
        )
        rule_json = json_array(rule_run["stdout"])
        rule_lines = []
        rule_ids = []
        rule_text = ""
        if rule_json:
            for item in rule_json:
                try:
                    rule_lines.append(item["range"]["start"]["line"] + 1)
                    rule_ids.append(item.get("ruleId"))
                    rule_text += item.get("text", "")
                except (KeyError, TypeError):
                    rule_lines.append(-1)
        # 命中的是整个 try 语句节点：应从第 3 行 try 开始，节点文本覆盖到第 5 行裸 except:
        bare_except_in_node = bool(re.search(r"(?m)^\s*except\s*:", rule_text))
        check(
            "rule python-bare-except: exactly one hit, try-block node contains bare except",
            rule_json is not None
            and len(rule_json) == 1
            and rule_lines == [EXPECTED_RULE_MATCH_LINE_1BASED]
            and rule_ids == ["python-bare-except"]
            and bare_except_in_node
            and "except ValueError" not in rule_text,
            f"rc={rule_run['returncode']} count={len(rule_json or [])} "
            f"lines={rule_lines} ruleIds={rule_ids} bare_except_in_node={bare_except_in_node}",
        )
        regex_except_lines = [
            1 + SAMPLE_RULES_PY.count("\n", 0, m.start())
            for m in re.finditer(r"except\s*:", SAMPLE_RULES_PY)
        ]
        check(
            "regex baseline flags comment/string 'except:'",
            len(regex_except_lines) == 3,
            f"regex lines(1-based)={regex_except_lines} vs ast-grep lines={rule_lines}",
        )

        # --- 3. no match -> exit 1, JSON [] ---------------------------------------
        nomatch_run = run_ag(
            binary,
            ["run", "--pattern", NO_MATCH_PATTERN, "--lang", "python", "--json", str(sample_py)],
        )
        nomatch_json = json_array(nomatch_run["stdout"])
        check(
            "no-match: rc=1 and JSON []",
            nomatch_run["returncode"] == 1 and nomatch_json == [],
            f"rc={nomatch_run['returncode']} json={nomatch_run['stdout'].strip()[:40]!r}",
        )
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)

    failed = [c for c in checks if not c["ok"]]
    result = "PASS" if not failed else "FAIL"

    summary = {
        "binary": binary,
        "version": version_text,
        "rule_file": str(RULE_FILE),
        "workdir": str(workdir) if args.keep else None,
        "checks": checks,
        "result": result,
        "pattern": {
            "pattern": DEF_PATTERN,
            "returncode": pattern_run["returncode"],
            "match_count": len(pattern_json or []),
            "matched_names": sorted(matched_names),
            "expected_names": EXPECTED_DEF_NAMES,
            "regex_baseline_count": len(regex_defs),
            "regex_baseline_names": sorted(regex_defs),
            "ast_grep_json": pattern_json,
            "stderr": pattern_run["stderr"],
        },
        "rule": {
            "rule_file": str(RULE_FILE),
            "returncode": rule_run["returncode"],
            "match_count": len(rule_json or []),
            "match_lines_1based": rule_lines,
            "expected_lines_1based": [EXPECTED_RULE_MATCH_LINE_1BASED],
            "bare_except_line_1based": BARE_EXCEPT_LINE_1BASED,
            "bare_except_in_node": bare_except_in_node,
            "regex_baseline_lines_1based": regex_except_lines,
            "ast_grep_json": rule_json,
            "stderr": rule_run["stderr"],
        },
        "no_match": {
            "pattern": NO_MATCH_PATTERN,
            "returncode": nomatch_run["returncode"],
            "match_count": len(nomatch_json or []),
            "stderr": nomatch_run["stderr"],
        },
    }

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"ast-grep: {version_text} [{binary}]")
        print(
            f"[pattern] rc={pattern_run['returncode']} matches={len(pattern_json or [])} "
            f"names={sorted(matched_names)} (regex baseline: {len(regex_defs)} matches)"
        )
        print(
            f"[rule python-bare-except] rc={rule_run['returncode']} "
            f"matches={len(rule_json or [])} lines(1-based)={rule_lines} "
            f"(regex baseline lines: {regex_except_lines})"
        )
        print(
            f"[no-match] rc={nomatch_run['returncode']} matches={len(nomatch_json or [])}"
        )
        for c in checks:
            print(f"  [{'PASS' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")
        if args.keep:
            print(f"workdir kept: {workdir}")
        print(f"RESULT {result} ({len(checks) - len(failed)}/{len(checks)} checks)")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())

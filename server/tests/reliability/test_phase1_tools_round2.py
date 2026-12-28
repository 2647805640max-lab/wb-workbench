# -*- coding: utf-8 -*-
"""v2.0 WP-04 工具治理收口（第二轮）专项：全临时目录，不发真实外发/不跑命令/不联网。

跑法：python tests\\reliability\\test_phase1_tools_round2.py
覆盖：
  E1 effect_ledger.begin 中央急停闸门：estop active 时 run_sandboxed/github_pull/edit_file
     等非 READ 工具被拒 E_EMERGENCY_STOP 且不写 tool_executions；READ 放行；解除后正常
  E2 真实 wb_coding_mcp._call_tool（子进程导入）：急停中调用 run_sandboxed →
     isError=True + E_EMERGENCY_STOP；目标命令从未执行（无副作用）；wb_mcp_server 也不放行
  C1 多文件 commit_patch 中途失败 → 已写文件自动回滚到提交前内容、无 tmp 残留、
     暂存记录仍在（可修后重试审批）
  G1 github_pull：完整 zip → 解压到目标目录且无 .partial 残留
  G2 github_pull：zip 含越界路径 → SandboxError、目标不存在、无 .partial 残留、无越界文件
  G3 github_pull：坏 zip → SandboxError、目标不存在、无 .partial 残留
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SBX_SERVER = Path(r"<SANDBOX>/server")
if str(SBX_SERVER) not in sys.path:
    sys.path.insert(0, str(SBX_SERVER))
N = 0
FAIL = []


def chk(name, cond, extra=""):
    global N
    N += 1
    ok = bool(cond)
    if not ok:
        FAIL.append(name)
    print(("[PASS] " if ok else "[FAIL] ") + name + (("  " + str(extra)) if extra else ""))
    return ok


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class _Resp:
    def __init__(self, data):
        self._data = data
    def read(self, n=-1):
        return self._data[:n] if n and n > 0 else self._data


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_tools2_"))
    old_env = {k: os.environ.get(k) for k in ("WB_TASKS_DB", "WB_ESTOP_FILE", "WB_PCAPI_ROOT")}
    os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
    os.environ["WB_ESTOP_FILE"] = str(tmp / "estop.json")
    os.environ["WB_PCAPI_ROOT"] = str(ROOT)
    import sbx
    old_sbx = {k: getattr(sbx, k) for k in (
        "BASE", "WORKSPACE", "STAGING", "DONE", "APPROVALS", "APPROVALS_USED",
        "SNAPSHOTS", "AUDIT", "LOGS", "JOBS", "TMPDIR", "WRITE_ROOTS",
        "AUTO_APPROVE_ROOTS", "AUTO_COMMIT", "webfetch")}
    try:
        import estop
        import tasks
        import effect_ledger
        tasks.DB_PATH = Path(os.environ["WB_TASKS_DB"]); tasks.init()
        effect_ledger.DB_PATH = tasks.DB_PATH
        runs = tmp / "runs"; runs.mkdir(); effect_ledger.RUNS_DIR = runs

        # ---------------- E1 ledger estop gate ----------------
        estop.activate("tools2-test", "unit")
        for nm in ("run_sandboxed", "github_pull", "edit_file", "commit_patch", "apply_patch"):
            b = effect_ledger.begin("", nm, {"x": 1})
            chk("E1 %s 急停时 ledger 拒绝 E_EMERGENCY_STOP（blocked，无执行）" % nm,
                b.get("skip") and b.get("blocked") and b.get("error") == "E_EMERGENCY_STOP", b)
        r = effect_ledger.begin("", "read_file", {"path": "x"})
        chk("E1 READ read_file 急停时仍可登记", (not r.get("skip")) and r.get("effect_class") == "READ", r)
        effect_ledger.finish(r["execution_id"], True, "data")
        import sqlite3
        c = sqlite3.connect(str(tasks.DB_PATH))
        n_nonread = c.execute("SELECT COUNT(*) FROM tool_executions WHERE effect_class!='READ'").fetchone()[0]
        c.close()
        chk("E1 急停被拒的非 READ 调用未写入 tool_executions（0 行）", n_nonread == 0, n_nonread)
        estop.clear()
        b2 = effect_ledger.begin("", "edit_file", {"path": "x"})
        chk("E1 解除急停后非 READ 工具可正常 begin", (not b2.get("skip")) and b2.get("execution_id"), b2)

        # ---------------- E2 real wb_coding_mcp._call_tool in subprocess ----------------
        code = (
            "import sys, os, json, asyncio\n"
            "root = sys.argv[1]; out = sys.argv[2]\n"
            "sys.path.insert(0, root)\n"
            "sys.path.insert(0, r'<SANDBOX>/server')\n"
            "os.environ['WB_ESTOP_FILE'] = sys.argv[3]\n"
            "os.environ['WB_TASKS_DB'] = sys.argv[4]\n"
            "os.environ['WB_PCAPI_ROOT'] = root\n"
            "import estop; estop.activate('subproc-test', 'unit')\n"
            "import wb_coding_mcp as m\n"
            "res = asyncio.run(m._call_tool('run_sandboxed', {'command': 'echo SHOULD_NOT_RUN > marker.txt'}))\n"
            "payload = {'isError': bool(getattr(res, 'isError', None)), 'text': res.content[0].text}\n"
            "open(out, 'w', encoding='utf-8').write(json.dumps(payload, ensure_ascii=False))\n"
        )
        out2 = tmp / "coding_call.json"
        sp = subprocess.run([sys.executable, "-c", code, str(ROOT), str(out2),
                             os.environ["WB_ESTOP_FILE"], os.environ["WB_TASKS_DB"]],
                            capture_output=True, text=True, timeout=90)
        res2 = json.loads(out2.read_text(encoding="utf-8")) if out2.exists() else {}
        chk("E2 wb_coding_mcp._call_tool 急停中 run_sandboxed 返回 isError=True + E_EMERGENCY_STOP",
            sp.returncode == 0 and res2.get("isError") is True and "E_EMERGENCY_STOP" in (res2.get("text") or ""),
            (sp.returncode, res2, (sp.stderr or "")[-200:]))
        chk("E2 staging 目标目录未被执行（无 marker.txt）", not (tmp / "marker.txt").exists())
        # 子进程的 estop.activate 写的是同一个 WB_ESTOP_FILE；父进程后续测试前清除
        estop.clear()

        # ---------------- C1 multi-file commit rollback ----------------
        ws = tmp / "ws"; other = tmp / "other"; ws.mkdir(); other.mkdir()
        sbx.BASE = str(tmp); sbx.WORKSPACE = str(ws)
        sbx.STAGING = str(tmp / "sbx" / "staging"); sbx.DONE = str(tmp / "sbx" / "staging" / "done")
        sbx.APPROVALS = str(tmp / "sbx" / "approvals"); sbx.APPROVALS_USED = str(tmp / "sbx" / "approvals" / "used")
        sbx.SNAPSHOTS = str(tmp / "sbx" / "snapshots"); sbx.AUDIT = str(tmp / "sbx" / "audit")
        sbx.LOGS = str(tmp / "sbx" / "logs"); sbx.JOBS = str(tmp / "sbx" / "jobs"); sbx.TMPDIR = str(tmp / "sbx" / "tmp")
        sbx.WRITE_ROOTS = (str(ws), str(other)); sbx.AUTO_APPROVE_ROOTS = (str(ws),); sbx.AUTO_COMMIT = False
        sbx._ensure_dirs()
        fa = ws / "a.txt"; fb = ws / "b.txt"
        fa.write_bytes(b"A0\n"); fb.write_bytes(b"B0\n")
        rec = sbx._stage_files("apply_patch", [
            {"rel": "a.txt", "abs": str(fa), "before": "A0\n", "after": "A1\n",
             "diff": "--- a/a.txt\n+++ b/a.txt\n"},
            {"rel": "b.txt", "abs": str(fb), "before": "B0\n", "after": "B1\n",
             "diff": "--- a/b.txt\n+++ b/b.txt\n"}], summary="rollback test")
        aid = rec["id"]
        sbx.approve(aid, "test", "rollback")
        real_os = os
        class _OsProxy:
            def __getattr__(self, n):
                return getattr(real_os, n)
            def replace(self, src, dst):
                if real_os.path.normcase(real_os.path.abspath(str(dst))) == real_os.path.normcase(real_os.path.abspath(str(fb))):
                    raise OSError("injected replace failure on b.txt")
                return real_os.replace(src, dst)
        sbx.os = _OsProxy()
        err5 = ""
        try:
            sbx.commit_patch(aid, confirm=True)
        except Exception as e:
            err5 = "%s: %s" % (type(e).__name__, e)
        finally:
            sbx.os = real_os
        chk("C1a 第二文件写入失败 → 抛 SandboxError 且说明已自动回滚", err5.startswith("SandboxError") and "已自动回滚" in err5, err5)
        chk("C1b 第一文件已回滚为 A0（不是半成品 A1）", fa.read_text(encoding="utf-8") == "A0\n", repr(fa.read_text(encoding="utf-8")))
        chk("C1c 第二文件保持 B0", fb.read_text(encoding="utf-8") == "B0\n", repr(fb.read_text(encoding="utf-8")))
        chk("C1d 工作区无 .tmp-/.rb- 残留", not list(ws.glob("*.tmp-*")) and not list(ws.glob("*.rb-*")), [p.name for p in ws.iterdir()])
        chk("C1e 暂存记录仍在（未消费），审批文件仍在，可修正后重试", (Path(sbx.STAGING) / (aid + ".json")).exists() and (Path(sbx.APPROVALS) / (aid + ".json")).exists())
        # 重试应成功（故障已解除，approval 未丢）
        out6 = sbx.commit_patch(aid, confirm=True)
        chk("C1f 故障解除后同一审批重试成功，两文件均为新内容", out6.get("ok") and fa.read_text(encoding="utf-8") == "A1\n" and fb.read_text(encoding="utf-8") == "B1\n")

        # ---------------- G1/G2/G3 github_pull ----------------
        gw = tmp / "gws"; gw.mkdir()
        sbx.WORKSPACE = str(gw); sbx.WRITE_ROOTS = (str(gw),)
        # check_path 的默认参数在定义时绑定原 WORKSPACE；测试里替换全局后需让默认跟随
        _orig_check = sbx.check_path
        def _cp(raw, allow_root=None, must_exist=False):
            if allow_root is None or "pi-sandbox" in str(allow_root).lower():
                allow_root = sbx.WORKSPACE
            return _orig_check(raw, allow_root=allow_root, must_exist=must_exist)
        sbx.check_path = _cp
        class _WF:
            def __init__(self, data): self.data = data; self.calls = 0
            def _open(self, url, timeout):
                self.calls += 1
                return _Resp(self.data)
        # G1 success
        sbx.webfetch = _WF(make_zip({"repo-main/README.md": b"# hi\n", "repo-main/src/app.py": b"print(1)\n"}))
        r1 = sbx.github_pull("owner/repo")
        dest = gw / "repo"
        chk("G1a github_pull 成功并报告 2 个文件", r1.get("ok") and r1.get("files") == 2, r1)
        chk("G1b 目标目录含完整文件树", (dest / "README.md").read_text(encoding="utf-8") == "# hi\n" and (dest / "src" / "app.py").exists(), list(dest.rglob("*")))
        chk("G1c 无 .partial 暂存残留", not list(gw.glob("*.partial-*")), [p.name for p in gw.iterdir()])
        # G2 traversal
        sbx.webfetch = _WF(make_zip({"repo-main/ok.txt": b"ok", "repo-main/../../evil.txt": b"evil"}))
        err2 = ""
        try:
            sbx.github_pull("owner/evil")
        except Exception as e:
            err2 = "%s: %s" % (type(e).__name__, e)
        chk("G2a 越界路径 → SandboxError 拒绝", err2.startswith("SandboxError") and "越界" in err2, err2)
        chk("G2b 目标目录未创建、无 .partial 残留、越界文件未写出", (not (gw / "evil").exists()) and (not (tmp / "evil.txt").exists()) and not list(gw.glob("*.partial-*")) and (not (gw / "evil").exists()), (list(gw.iterdir()), (tmp / "evil.txt").exists()))
        # G3 corrupt zip
        sbx.webfetch = _WF(b"this is not a zip")
        err3 = ""
        try:
            sbx.github_pull("owner/bad")
        except Exception as e:
            err3 = "%s: %s" % (type(e).__name__, e)
        chk("G3a 坏 zip → SandboxError，目标不存在，无 .partial 残留",
            err3.startswith("SandboxError") and "不是 zip" in err3 and not (gw / "bad").exists() and not list(gw.glob("*.partial-*")), (err3, list(gw.iterdir())))
        sbx.check_path = _orig_check

    finally:
        for k, v in old_sbx.items():
            try:
                setattr(sbx, k, v)
            except Exception:
                pass
        try:
            import estop as _es
            _es.clear()
        except Exception:
            pass
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

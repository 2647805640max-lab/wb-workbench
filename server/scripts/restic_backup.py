#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wb PC daily encrypted backup to the VPS with restic (Windows, stdlib only).

What it backs up (one restic snapshot per run, tag ``wb-pc-daily``, host ``wb-pc``):
  * <repo>\\state\\                 (RAG index / local old backups / temp / lock files excluded)
  * <repo>\\config.json
  * <repo>\\.pc-bridge.md
  * %USERPROFILE%\\.dsh\\memcore\\memcore.jsonl   (read-only)

Flow:
  acquire lock -> restic backup --json -> restic forget --keep-daily 7 --keep-weekly 4
  [--prune] -> write heartbeat atomically to
  /root/wb-monitor/backup_heartbeat.json on the VPS (tmp -> mv).

Exit codes: 0 = backup + retention + heartbeat OK (or another run holds the lock),
            1 = any step failed (a heartbeat with "ok": false is pushed when possible).

The repository password is never printed or logged: it lives in
<BACKUP_DIR> (ACL: user / SYSTEM / Administrators)
and, for bare-metal recovery, on the VPS in /root/.wb-backup-restic-password (root 600).
All restic/ssh error text is passed through _redact() before it reaches any log.

Usage:
  python restic_backup.py [--scheduled] [--dry-run] [--no-prune]
                          [--backup-timeout SECONDS] [--forget-timeout SECONDS]
Log: <repo>\\logs\\restic_backup.log (rotated to .1 at 5 MB).
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time

# --------------------------------------------------------------------------- paths / constants

BASE_DIR = r"C:\ProgramData\wb-backup"
RESTIC = os.path.join(BASE_DIR, "bin", "restic.exe")
PASSWORD_FILE = os.path.join(BASE_DIR, "restic-password.txt")
LOCK_PATH = os.path.join(BASE_DIR, "restic_backup.lock")
LOCAL_HEARTBEAT = os.path.join(BASE_DIR, "last_heartbeat.json")
OPENSSH_DIR = r"C:\Windows\System32\OpenSSH"
SSH_EXE = os.path.join(OPENSSH_DIR, "ssh.exe")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USER_HOME = os.path.expanduser("~")
STATE_DIR = os.path.join(REPO_ROOT, "state")
SOURCES = [
    STATE_DIR,
    os.path.join(REPO_ROOT, "config.json"),
    os.path.join(REPO_ROOT, ".pc-bridge.md"),
    os.path.join(USER_HOME, ".dsh", "memcore", "memcore.jsonl"),
]
LOG_PATH = os.path.join(REPO_ROOT, "logs", "restic_backup.log")
LOG_ROTATE_BYTES = 5 * 1024 * 1024

REPO = "sftp:root@203.0.113.10:/root/wb-restic-repo"
SSH_HOST = "root@203.0.113.10"
# restic's sftp backend runs "ssh" from PATH. We pin the full path plus the options that
# make it non-interactive under Task Scheduler (BatchMode: never prompt for a password;
# the key in %USERPROFILE%\.ssh\id_ed25519 + known_hosts does the authentication).
SFTP_COMMAND = (
    "C:/Windows/System32/OpenSSH/ssh.exe -o BatchMode=yes -o ConnectTimeout=20 "
    "-o ServerAliveInterval=15 -o ServerAliveCountMax=4 -l root 203.0.113.10 -s sftp"
)
TAG = "wb-pc-daily"
HOST_TAG = "wb-pc"
KEEP_DAILY = 7
KEEP_WEEKLY = 4

# Excluded relative to the snapshot root. Verified on Windows restic 0.19.0-dev:
# "state/rag", "state/backup", "*.tmp*", "*.lock" are matched before upload.
EXCLUDES = [
    "state/rag",      # 1.1 GB rebuildable RAG index; excluded to keep the repo small/fast
    "state/backup",   # ~90 MB local pre-change copies; superseded by restic history
    "*.tmp*",         # in-flight temp files (not consistent anyway)
    "*.lock",         # runtime lock/PID artefacts
]
HEARTBEAT_REMOTE = "/root/wb-monitor/backup_heartbeat.json"
HEARTBEAT_REMOTE_CMD = (
    "umask 022; tmp=$(mktemp /root/wb-monitor/.backup_heartbeat.json.tmp.XXXXXX) || exit 1; "
    "if cat > \"$tmp\" && chmod 644 \"$tmp\" && mv -f \"$tmp\" " + HEARTBEAT_REMOTE + "; "
    "then exit 0; else rm -f \"$tmp\"; exit 1; fi"
)

# Injected only for the duration of a run; never logged.
_PASSWORD_CACHE = None


# --------------------------------------------------------------------------- small helpers

def _now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _secret():
    """Repository password, read from the ACL-protected file; used only for redaction."""
    global _PASSWORD_CACHE
    if _PASSWORD_CACHE is None:
        try:
            with open(PASSWORD_FILE, "r", encoding="utf-8") as f:
                _PASSWORD_CACHE = f.read().strip()
        except Exception:
            _PASSWORD_CACHE = ""
    return _PASSWORD_CACHE


def _redact(text):
    """Never let the repository password (or anything password-like) reach a log."""
    if text is None:
        return ""
    s = str(text)
    secret = _secret()
    if secret:
        s = s.replace(secret, "***")
    s = re.sub(r"(?i)(password|passwd|token|secret)\s*[=:]\s*\S+", r"\1=***", s)
    return s


def _short(value, limit=300):
    s = _redact(value)
    s = s.replace("\r", " ").replace("\n", " | ").strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def log_line(message):
    """Append one line to logs/restic_backup.log; rotate at 5 MB. Never raises."""
    line = "%s %s\n" % (_now_iso(), _redact(message).replace("\r", " ").replace("\n", " | "))
    try:
        d = os.path.dirname(LOG_PATH)
        if d:
            os.makedirs(d, exist_ok=True)
        try:
            if os.path.getsize(LOG_PATH) > LOG_ROTATE_BYTES:
                os.replace(LOG_PATH, LOG_PATH + ".1")
        except OSError:
            pass
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _atomic_write_local(path, text):
    tmp = path + ".tmp.%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def _acquire_lock():
    """Non-blocking exclusive lock on LOCK_PATH. Returns the open file or None."""
    try:
        os.makedirs(BASE_DIR, exist_ok=True)
        f = open(LOCK_PATH, "a+b")
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            f.close()
        except OSError:
            pass
        return None
    try:
        f.seek(0)
        f.truncate()
        f.write(("%d %s\n" % (os.getpid(), _now_iso())).encode("ascii", "replace"))
        f.flush()
    except OSError:
        pass
    return f


def _release_lock(f):
    if f is None:
        return
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        f.close()
    except OSError:
        pass


def _child_env():
    env = os.environ.copy()
    for k in ("RESTIC_PASSWORD", "RESTIC_PASSWORD_FILE", "RESTIC_PASSWORD_COMMAND",
              "RESTIC_REPOSITORY", "RESTIC_REPOSITORY_FILE", "RESTIC_RSH"):
        env.pop(k, None)
    env["PATH"] = OPENSSH_DIR + os.pathsep + env.get("PATH", "")
    # keep output deterministic and avoid any inherited proxy surprises for ssh
    env.setdefault("LC_ALL", "C")
    return env


# --------------------------------------------------------------------------- restic / ssh runners

def _run(cmd, timeout, stdin_bytes=None):
    """Run a command; returns (rc, stdout, stderr, elapsed_seconds). Never raises."""
    t0 = time.time()
    try:
        p = subprocess.run(cmd, input=stdin_bytes, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=timeout, env=_child_env(),
                           cwd=BASE_DIR)
        return (p.returncode, p.stdout.decode("utf-8", "replace"),
                p.stderr.decode("utf-8", "replace"), time.time() - t0)
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else ""
        return 124, out, "timeout after %ss" % timeout, time.time() - t0
    except OSError as exc:
        return 127, "", "%s: %s" % (type(exc).__name__, exc), time.time() - t0


def run_restic(args, timeout):
    cmd = [RESTIC, "-r", REPO, "--password-file", PASSWORD_FILE,
           "-o", "sftp.command=" + SFTP_COMMAND] + list(args)
    return _run(cmd, timeout)


def _json_lines(text):
    items = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            items.append(json.loads(line))
        except ValueError:
            pass
    return items


def push_heartbeat(hb, attempts=3, timeout=30):
    """Atomically write the heartbeat on the VPS (tmp -> mv). Returns (ok, rc, err)."""
    payload = (json.dumps(hb, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    try:
        _atomic_write_local(LOCAL_HEARTBEAT, payload.decode("utf-8"))
    except OSError:
        pass
    cmd = [SSH_EXE, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
           "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3",
           "-o", "LogLevel=ERROR", SSH_HOST, HEARTBEAT_REMOTE_CMD]
    last = (-1, "")
    for attempt in range(1, attempts + 1):
        rc, _out, err, _el = _run(cmd, timeout, stdin_bytes=payload)
        last = (rc, err)
        if rc == 0:
            return True, 0, "", attempt
        if attempt < attempts:
            time.sleep(5)
    return False, last[0], _short(last[1], 200), attempts


# --------------------------------------------------------------------------- main flow

def _sources_ok():
    missing = [p for p in SOURCES if not os.path.exists(p)]
    return missing


def run(args, t_start):
    mode = "scheduled" if args.scheduled else "manual"
    log_line("START mode=%s dry_run=%s no_prune=%s pid=%d" % (mode, args.dry_run, args.no_prune, os.getpid()))

    state = {
        "ok": False, "snapshot_id": None, "short_id": None, "files": 0, "bytes": 0,
        "data_added": 0, "backup_dur": 0.0, "error": "", "never_ok": True,
    }

    def fail(reason):
        state["ok"] = False
        state["error"] = _short(reason, 300)
        return 1

    missing = _sources_ok()
    if missing:
        log_line("SOURCE_MISSING %s" % ", ".join(missing))
        return fail("source missing: " + ", ".join(os.path.basename(p) for p in missing))

    # ---- 1) backup -------------------------------------------------------
    backup_args = ["backup", "--json", "--tag", TAG, "--host", HOST_TAG,
                   "--exclude-caches"]
    for pat in EXCLUDES:
        backup_args += ["--iexclude", pat]
    if args.dry_run:
        backup_args.append("--dry-run")
    backup_args += SOURCES
    rc, out, err, dur = run_restic(backup_args, args.backup_timeout)
    state["backup_dur"] = dur
    summaries = [m for m in _json_lines(out) if m.get("message_type") == "summary"]
    summary = summaries[-1] if summaries else None
    if rc != 0 or summary is None:
        reason = "backup rc=%s%s" % (rc, (": " + _short(err or out)) if (err or out) else "")
        log_line("BACKUP FAIL rc=%s duration=%.1fs err=\"%s\"" % (rc, dur, _short(err or out)))
        return fail(reason)
    sid = str(summary.get("snapshot_id") or "")
    files = int(summary.get("total_files_processed") or 0)
    nbytes = int(summary.get("total_bytes_processed") or 0)
    data_added = int(summary.get("data_added") or 0)
    state.update({"files": files, "bytes": nbytes, "data_added": data_added, "snapshot_id": sid or None,
                  "short_id": sid[:8] if sid else None})
    log_line("BACKUP OK rc=0 snapshot=%s files=%d bytes=%d data_added=%d duration=%.1fs dry_run=%s" % (
        sid[:8] if sid else "-", files, nbytes, data_added, dur, args.dry_run))
    if args.dry_run:
        log_line("DRY-RUN no snapshot written, no forget/prune, heartbeat untouched")
        state["ok"] = True
        return 0
    if not sid:
        return fail("backup summary has no snapshot_id")

    # ---- 2) forget / prune ----------------------------------------------
    f_args = ["forget", "--json", "--tag", TAG, "--host", HOST_TAG,
              "--keep-daily", str(KEEP_DAILY), "--keep-weekly", str(KEEP_WEEKLY)]
    if not args.no_prune:
        f_args.append("--prune")
    frc, fout, ferr, fdur = run_restic(f_args, args.forget_timeout)
    removed = None
    groups = 0
    if frc == 0:
        removed = 0
        for m in _json_lines(fout):
            if isinstance(m.get("remove"), list):
                groups += 1
                removed += len(m["remove"])
        log_line("FORGET OK rc=0 prune=%s removed=%s groups=%d duration=%.1fs snapshot=%s" % (
            not args.no_prune, removed, groups, fdur, sid[:8]))
    else:
        log_line("FORGET FAIL rc=%s prune=%s duration=%.1fs err=\"%s\"" % (
            frc, not args.no_prune, fdur, _short(ferr or fout)))
        hb = {"ts": time.time(), "ok": False, "snapshot_id": sid, "bytes": nbytes, "files": files,
              "error": _short("forget/prune failed rc=%s" % frc, 200), "mode": mode}
        ok_hb, hrc, herr, hatt = push_heartbeat(hb)
        log_line("HEARTBEAT ok=False sent=%s rc=%s attempts=%d" % (ok_hb, hrc, hatt))
        return fail("forget/prune failed rc=%s" % frc)

    # ---- 3) heartbeat ----------------------------------------------------
    hb = {"ts": time.time(), "ok": True, "snapshot_id": sid, "bytes": nbytes, "files": files,
          "data_added": data_added, "duration_s": round(dur, 1), "restic_rc": 0,
          "mode": mode, "host": HOST_TAG, "tag": TAG}
    ok_hb, hrc, herr, hatt = push_heartbeat(hb)
    log_line("HEARTBEAT ok=True sent=%s rc=%s attempts=%d err=\"%s\"" % (ok_hb, hrc, hatt, herr))
    if not ok_hb:
        return fail("heartbeat upload failed rc=%s" % hrc)
    state["ok"] = True
    return 0


def main(argv=None):
    # pythonw.exe (Task Scheduler) has no console: sys.stdout/stderr are None.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(os.devnull, "w"))
            except OSError:
                pass
    ap = argparse.ArgumentParser(description="wb PC -> VPS restic backup")
    ap.add_argument("--scheduled", action="store_true", help="tag the log as Task Scheduler run")
    ap.add_argument("--dry-run", action="store_true", help="let restic scan only; no snapshot/forget/heartbeat")
    ap.add_argument("--no-prune", action="store_true", help="forget snapshots but do not prune packs")
    ap.add_argument("--backup-timeout", type=int, default=4 * 3600, help="seconds, default 4h")
    ap.add_argument("--forget-timeout", type=int, default=3600, help="seconds, default 1h")
    ap.add_argument("--quiet", action="store_true", help="do not mirror the log line to stdout")
    args = ap.parse_args(argv)

    t0 = time.time()
    lock = _acquire_lock()
    if lock is None:
        log_line("SKIP another restic_backup run holds the lock")
        return 0
    try:
        if not os.path.exists(RESTIC):
            log_line("FAIL restic binary missing: %s" % RESTIC)
            return 1
        if not os.path.exists(PASSWORD_FILE):
            log_line("FAIL password file missing: %s" % PASSWORD_FILE)
            return 1
        try:
            rc = run(args, t0)
        except Exception as exc:  # never let an unexpected error stay silent
            log_line("EXCEPTION %s: %s" % (type(exc).__name__, _short(exc)))
            rc = 1
        log_line("RESULT rc=%d elapsed=%.1fs" % (rc, time.time() - t0))
        return rc
    finally:
        _release_lock(lock)


if __name__ == "__main__":
    sys.exit(main())

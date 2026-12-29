"""把本机 wb_api(:8210) 通过 SSH 反向隧道暴露到 <VPS_PROVIDER> VPS 的公网端口。

背景（2026-12-06）：
    手机上的 Tailscale 占用了唯一的 VPN 位，和用户的代理 App 抢槽位；
    Tailscale 又只能走旧金山中继（无直连），实测 RTT 815ms（最差 1843ms）。
    改成：手机直接连 VPS 的公网 IP:端口 —— 不占 VPN 位，路径也短一截。

架构（2026-12-06 上 TLS 后已收回明文口，**文档别再照抄旧的 0.0.0.0**）：
    ssh -R 127.0.0.1:28917:127.0.0.1:8210 root@203.0.113.10
    远端只绑回环，由 VPS 上的 Caddy 在 8443 做 TLS 终结后转发进来：
    手机 → https://203.0.113.10.example.com:8443 → Caddy → 127.0.0.1:28917 → 本机 8210
    ⚠️ 照旧文档手敲 `-R 0.0.0.0:...` 会把**明文** API 挂到公网（28917 直接对外），
      这是审计明确要求修的误导，别改回去。

用法：
    python start_tunnel.py          # 幂等：已在跑就只报 pid 并退出 0
    python start_tunnel.py --status # 只查状态
    python start_tunnel.py --stop   # 停

判活靠 PID 文件 + OpenProcess（不用 os.kill，也不靠命令行匹配），
拉起走 DETACHED_PROCESS，活过 Hermes 会话与登录会话。
"""

import argparse
import ctypes
import subprocess
import sys
import time
from pathlib import Path

REMOTE = "root@203.0.113.10"
REMOTE_PORT = 28917
# 只绑 VPS 的回环：公网入口交给 Caddy（8443/TLS）转发，明文端口不放出去。
REMOTE_BIND = "127.0.0.1"
LOCAL_PORT = 8219          # 2026-12-08：不再直连 8210，改走本机 wb_pubproxy（加公网来源头）
PROXY_PORT = 8219
SSH = r"C:\Windows\System32\OpenSSH\ssh.exe"
# ★ 2026-12-11：手机真正走的那条路（TLS 终结在 VPS 的 Caddy）。
#   判活只看本机 PID 是不够的 —— 实测 12-09 09:20 起的 ssh 进程活着 2 天，
#   中间照样「时通时不通」：进程在、反向转发已死，看护却报 already running。
PUBLIC_PROBE = "https://backup.example.com/api/health?lite=1"  # 2026-12-29 关闭 plain-ip:8443 后改走 CF 备用域名（仍经 VPS 28917 → ssh -R → PC 8219）

BASE = Path(r"<WB_ROOT>")
PROXY_SCRIPT = BASE / "wb_pubproxy.py"
LOG = BASE / "logs" / "tunnel.log"
PIDF = BASE / "state" / "tunnel.pid"

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def pid_alive(pid):
    """真·判活。os.kill(pid, 0) 在 Windows 上是 TerminateProcess，会把进程杀掉。"""
    if not pid:
        return False
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong(0)
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == STILL_ACTIVE
    except Exception:
        return False


def read_pid():
    try:
        return int(PIDF.read_text().strip())
    except Exception:
        return 0


def remote_port_bound(timeout=12):
    """VPS 上这个端口是否真的在 LISTEN —— 只证明 PC 侧进程活着不够。"""
    try:
        p = subprocess.run(
            [SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", REMOTE,
             "ss -tln | grep -c ':%d '" % REMOTE_PORT],
            capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW)
        return p.stdout.strip().isdigit() and int(p.stdout.strip()) > 0
    except Exception:
        return None      # 探不了，不代表坏了


def port_listening(port, timeout=0.5):
    import socket
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        s.close()


def public_ok(timeout=8):
    """端到端判活：手机走的那条路到底通不通。

    必须绕开本机代理（实测系统代理会让探测走 7890 出去，公网挂了也显示 200）。
    """
    try:
        import ssl
        import urllib.request
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx))
        with opener.open(PUBLIC_PROBE, timeout=timeout) as r:
            return int(getattr(r, "status", 0) or 0) == 200
    except Exception:
        return False


def _kill_pid(pid):
    if not pid:
        return
    subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                   capture_output=True, creationflags=CREATE_NO_WINDOW)


def remote_free_port(timeout=20):
    """把 VPS 上残留的 28917 监听清掉。

    为什么会残留：上一次反向转发的 sshd 会话没释放端口，新连接就会报
    `remote port forwarding failed for listen port 28917`（tunnel.log 里出现 15 次）。
    只杀持有该端口的进程（就是我们自己的 sshd 会话），不碰别的。
    """
    try:
        p = subprocess.run(
            [SSH, "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", REMOTE,
             "ss -tlnp | grep ':%d ' | grep -oE 'pid=[0-9]+' | cut -d= -f2 | "
             "xargs -r kill" % REMOTE_PORT],
            capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW)
        return p.returncode == 0
    except Exception:
        return False


def ensure_proxy():
    """公网代理没在跑就拉起来（它只监听回环，挂了公网入口就断）。"""
    if port_listening(PROXY_PORT):
        return "already"
    if not PROXY_SCRIPT.exists():
        print("WARN 找不到 %s，隧道将直连 8210（公网无只读降级）" % PROXY_SCRIPT)
        return "missing"
    py = BASE.parent / "Python310" / "python.exe"
    exe = str(py) if py.exists() else "python"
    logf = open(str(BASE / "logs" / "pubproxy.log"), "a", encoding="utf-8", buffering=1)
    subprocess.Popen([exe, str(PROXY_SCRIPT)], cwd=str(BASE),
                     stdout=logf, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, close_fds=True,
                     creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW)
    for _ in range(10):
        time.sleep(0.5)
        if port_listening(PROXY_PORT):
            return "started"
    return "failed"


def start():
    print("公网代理: %s" % ensure_proxy())
    pid = read_pid()
    if pid_alive(pid):
        # ★ 2026-12-11：活着 ≠ 通。两次探测（间隔 3s）都给 200 才认。
        if public_ok():
            print("already running pid=%d public=ok" % pid)
            return 0
        time.sleep(3)
        if public_ok():
            print("already running pid=%d public=ok(第二次)" % pid)
            return 0
        print("WARN 进程活着(pid=%d)但公网不通 → 重建隧道" % pid)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write("%s 端到端探测失败（进程仍活 pid=%d），强制重建\n"
                     % (time.strftime("%Y-%m-%d %H:%M:%S"), pid))
        _kill_pid(pid)
        time.sleep(2)
        if remote_port_bound():
            print("VPS 上 %d 仍被占，清理后重试" % REMOTE_PORT)
            remote_free_port()
            time.sleep(3)
    # ★ 2026-12-18：VPS 上 28917 可能被"上一次 sshd 会话残留"占着（本地 ssh 进程已死，
    #   但远端 session 还没超时释放）。以前只在"pid 还活"的分支里清理，进程已死就走不到，
    #   结果是连续 3 次 rebuild 都报 remote port forwarding failed，白等 15 分钟
    #   （14:50→15:05 手机连不上）。现在起无论哪个分支，起隧道前都先确认远端端口空着。
    if remote_port_bound():
        print("VPS 上 %d 被占 → 清理残留会话" % REMOTE_PORT)
        remote_free_port()
        time.sleep(3)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PIDF.parent.mkdir(parents=True, exist_ok=True)
    args = [
        SSH, "-N",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "ExitOnForwardFailure=yes",
        "-R", "%s:%d:127.0.0.1:%d" % (REMOTE_BIND, REMOTE_PORT, LOCAL_PORT),
        REMOTE,
    ]
    logf = open(LOG, "a", encoding="utf-8", buffering=1)
    logf.write("\n=== %s 启动隧道 %s ===\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), args[-1]))
    p = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, close_fds=True,
                         creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW)
    PIDF.write_text(str(p.pid))
    for _ in range(10):
        time.sleep(1)
        if not pid_alive(p.pid):
            print("FAILED 隧道进程启动后立即退出，看日志：%s" % LOG)
            return 1
        if remote_port_bound(timeout=8):
            print("started pid=%d remote=%s:%d"
                  % (p.pid, REMOTE.split("@")[-1], REMOTE_PORT))
            # 端口监听 ≠ 手机能用：再打一次端到端（Caddy/TLS 那一段也要通）
            if public_ok():
                print("public=ok")
            else:
                print("WARN VPS 端口已监听但公网探测失败（Caddy/TLS 段？）")
            return 0
    print("WARN 进程活着但 VPS 端口还没监听 pid=%d（可能仍在建链）" % p.pid)
    return 0


def status():
    pid = read_pid()
    alive = pid_alive(pid)
    bound = remote_port_bound()
    pub = public_ok()
    print("pid=%s alive=%s remote_bound=%s public=%s url=%s"
          % (pid or "-", alive, bound, pub, PUBLIC_PROBE))
    return 0 if (alive and pub) else 1


def stop():
    pid = read_pid()
    if not pid_alive(pid):
        print("not running")
        return 0
    subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                   capture_output=True, creationflags=CREATE_NO_WINDOW)
    time.sleep(1)
    print("stopped" if not pid_alive(pid) else "STILL ALIVE")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--stop", action="store_true")
    a = ap.parse_args()
    sys.exit(status() if a.status else (stop() if a.stop else start()))

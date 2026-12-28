# -*- coding: utf-8 -*-
"""修 tunnel_guard.py 的一个致命 bug：健康检查走了死代理。

现象（2026-12-01 00:27）：守护启动后没有复用现有健康隧道，而是 taskkill 掉
cloudflared 重新申请，撞上 429 配额，把唯一可用的公网域名搞没了。

根因：tunnel_guard.health() 用 urllib.request.urlopen 直连请求
https://xxx.trycloudflare.com/api/health。本机环境变量里有
HTTPS_PROXY=http://127.0.0.1:7890（sing-box，本月流量已耗尽 → 走它必失败），
而 urllib 会读环境变量里的代理 → health() 返回 ERR → 守护认为隧道坏了 → 重启。

修法：所有对外探测都用 build_opener(ProxyHandler({})) 硬直连
（itunnel 是公网服务，走代理没意义；且代理额度要省）。
"""
import ast
import io

P = r'<WB_ROOT>\tunnel_guard.py'
s = io.open(P, encoding='utf-8').read()

# ① 加一个不走代理的 opener
HELPER = '''

def _direct_open(url, timeout=12):
    """直连（不用系统/环境变量里的代理）。

    ★ 必须这样：本机 HTTPS_PROXY 指向 sing-box 的 7890，本月流量已耗尽，
      走它必然失败；如果健康检查走代理，会把活隧道误判成死隧道然后反复重启，
      直接把 Cloudflare 匿名隧道配额烧光（2026-12-01 00:27 实测踩到）。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=timeout)

'''
if '_direct_open' not in s:
    s = s.replace('def health(base: str) -> str:', HELPER.lstrip('\n') + '\ndef health(base: str) -> str:', 1)
    print('patched: _direct_open helper')

# ② health 用直连
OLD_H = '''def health(base: str) -> str:
    try:
        r = urllib.request.urlopen(base + "/api/health", timeout=12)
        return r.read().decode("utf-8", "replace")[:120]
    except Exception as e:
        return "ERR %s" % e'''
NEW_H = '''def health(base: str) -> str:
    try:
        with _direct_open(base + "/api/health", timeout=15) as r:
            return r.read().decode("utf-8", "replace")[:120]
    except Exception as e:
        return "ERR %s" % e'''
if NEW_H not in s:
    assert OLD_H in s, 'health pattern not found'
    s = s.replace(OLD_H, NEW_H, 1)
    print('patched: health() uses direct opener')

# ③ metrics 也直连（localhost 不该走代理，但保持一致性）
OLD_M = '''        raw = urllib.request.urlopen("http://127.0.0.1:%d/metrics" % METRICS_PORT,
                                     timeout=6).read().decode("utf-8", "replace")'''
NEW_M = '''        with _direct_open("http://127.0.0.1:%d/metrics" % METRICS_PORT, timeout=6) as r:
            raw = r.read().decode("utf-8", "replace")'''
if NEW_M not in s and OLD_M in s:
    s = s.replace(OLD_M, NEW_M, 1)
    print('patched: metrics uses direct opener')

io.open(P, 'w', encoding='utf-8').write(s)
ast.parse(io.open(P, encoding='utf-8').read())
print('syntax OK')

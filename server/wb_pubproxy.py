# -*- coding: utf-8 -*-
"""公网入口代理（2026-12-08 安全加固）。

问题：SSH 反向隧道把 VPS 上 28917 端口接到本机 127.0.0.1:8210。
于是「从公网来的请求」和「我本机自己发的请求」在 wb_api 眼里长得**一模一样**——
都是 127.0.0.1。wb_api 没法区分，只能给所有人同一套权限，
而 agent 那套权限里有 `run_sandboxed`（能跑 python），等于令牌一泄露就能执行任意代码。

做法：隧道不再直连 8210，改连本代理 8219。代理只做一件事——
**加一个 `X-WB-Origin: public` 头**再转发给 8210。
wb_api 看到这个头就把 agent 降级成只读工具集（只有 wb-tools，没有 wb-coding）。

安全边界说明（不吹功能）：
  · 这个头不是密码。本机任何程序都能伪造它，但伪造只会**降低**自己的权限。
  · 真正的边界是「8210 只绑回环」+「公网只能经隧道进来」。
  · 所以要防的是「外面的人拿到令牌」，这条链已经补上。

SSE 必须能过：全程流式转发，不缓冲。
"""

import os
import sys

from aiohttp import ClientSession, web

LISTEN_HOST = os.environ.get("WB_PUBPROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("WB_PUBPROXY_PORT", "8219"))
UPSTREAM = os.environ.get("WB_PUBPROXY_UPSTREAM", "http://127.0.0.1:8210")
PUBLIC_HEADER = "X-WB-Origin"

# 逐跳头：不能转发（RFC 7230 §6.1）
_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length",
}


def _clean_headers(hdrs):
    return {k: v for k, v in hdrs.items() if k.lower() not in _HOP}


async def _proxy(request):
    url = UPSTREAM + request.rel_url.raw_path
    if request.rel_url.raw_query_string:
        url += "?" + request.rel_url.raw_query_string
    headers = _clean_headers(dict(request.headers))
    # ★ 审计 P0-1（真能绕过只读降级）：dict 的大小写敏感，客户端发 `x-wb-origin: local`
    #   会以另一个键留在这里；我们再置 `X-WB-Origin: public`，两个头**并存**发给上游，
    #   aiohttp 的 CIMultiDict.get() 取第一条 = 客户端那条 → wb_public=False → 拿到全权限。
    #   所以必须按大小写不敏感先剔干净，再统一置值。
    headers = {k: v for k, v in headers.items()
               if k.lower() != PUBLIC_HEADER.lower()}
    # 2026-12-29：剥掉客户端自带的 E2E 内部标记头（只有 wb_e2e 直连 8210 的内部转发才可信）
    headers = {k: v for k, v in headers.items()
               if not k.lower().startswith("x-wb-e2e")}
    headers[PUBLIC_HEADER] = "public"
    body = None
    if request.can_read_body:
        try:
            body = await request.read()
        except Exception:
            body = None
    app = request.app
    try:
        async with app["sess"].request(
                request.method, url, headers=headers, data=body,
                allow_redirects=False, timeout=None) as up:
            out = web.StreamResponse(status=up.status,
                                     headers=_clean_headers(dict(up.headers)))
            await out.prepare(request)
            async for chunk in up.content.iter_any():
                if chunk:
                    await out.write(chunk)
            await out.write_eof()
            return out
    except Exception as e:
        try:
            return web.json_response(
                {"ok": False, "error": "E_PROXY",
                 "message": "公网代理转发失败（详情见 PC 日志）"}, status=502)
        except Exception:
            return web.Response(status=502)


async def _on_startup(app):
    app["sess"] = ClientSession(auto_decompress=False)


async def _on_cleanup(app):
    await app["sess"].close()


def make_app():
    app = web.Application(client_max_size=48 * 1024 * 1024)
    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    app.router.add_route("*", "/{tail:.*}", _proxy)
    return app


def main():
    print("wb_pubproxy 监听 %s:%d -> %s（加 %s: public）"
          % (LISTEN_HOST, LISTEN_PORT, UPSTREAM, PUBLIC_HEADER), flush=True)
    web.run_app(make_app(), host=LISTEN_HOST, port=LISTEN_PORT, print=None)


if __name__ == "__main__":
    sys.exit(main())

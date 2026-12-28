# -*- coding: utf-8 -*-
"""MCP server 的常驻 HTTP 入口（Streamable HTTP，127.0.0.1 only）。

为什么（2026-12-20 实测）
-----------------------
pi 每轮会话都会新起 MCP 子进程（stdio）：
  · wb_mcp_server.py（wb-tools）：冷启动 15–19s（mcp.server.stdio 7.5s +
    agent 5.0s + onnxruntime 1.9s + numpy 1.7s + jieba 2.1s），占整轮耗时七成；
  · wb_coding_mcp.py（wb-coding）：冷启动 ~3.3s。
常驻 HTTP 后进程一直在，每轮只付建连 0.1–0.2s。工具逻辑、闸门、只读白名单
全部复用原模块（不复制代码、不放松任何门）。

用法：
  python wb_mcp_http.py --port 18210 --token-file .mcp_http_token
  python wb_mcp_http.py --port 18211 --token-file .mcp_http_token_ro
         （启动时带 WB_TOOLS_READONLY=1 即只读实例）
  python wb_mcp_http.py --port 18212 --token-file .mcp_http_token_coding \
         --module <SANDBOX>/server\\wb_coding_mcp.py

设计：
  · 只监听 127.0.0.1；要求 Authorization: Bearer ***（token 在 token 文件里）。
  · stateless + json_response：每请求独立，pi 多进程并发连互不干扰。
  · /healthz 免鉴权，返回 {ok, server, ro, n_tools}，供守护核对「端口没被占」。
"""
import argparse
import hmac
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_module(path):
    d = os.path.dirname(os.path.abspath(path))
    if d not in sys.path:
        sys.path.insert(0, d)
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _AuthMiddleware:
    """纯 ASGI 中间件：无有效 Bearer token 一律 401（/healthz 除外）。"""

    def __init__(self, app, token, server_name, ro, n_tools):
        self.app = app
        self.token = token
        self.server_name = server_name
        self.ro = ro
        self.n_tools = n_tools

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        if (scope.get("path") or "") == "/healthz":
            body = json.dumps({"ok": True, "server": self.server_name,
                               "ro": bool(self.ro), "n_tools": self.n_tools}).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        hdrs = {k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in (scope.get("headers") or [])}
        got = hdrs.get("authorization", "")
        want = "Bearer " + self.token if self.token else ""
        if not self.token or not hmac.compare_digest(got.encode(), want.encode()):
            body = json.dumps({"ok": False, "error": "E_AUTH"}).encode()
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        # v1.0：本轮 run_id（pi 每轮 mcp.json 的 X-WB-Context-Run 头）→ contextvar，
        # 工具 handler 里 context_guard.current_run() 拿它记轮内护栏账本。
        rid = (hdrs.get("x-wb-context-run") or "").strip()
        if rid:
            try:
                import context_guard as _cg
                _tok = _cg.CURRENT_RUN.set(rid)
                try:
                    return await self.app(scope, receive, send)
                finally:
                    _cg.CURRENT_RUN.reset(_tok)
            except ImportError:
                pass
        return await self.app(scope, receive, send)


def _read_token(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18210)
    ap.add_argument("--token-file", default=os.path.join(HERE, ".mcp_http_token"))
    ap.add_argument("--module", default=os.path.join(HERE, "wb_mcp_server.py"))
    args = ap.parse_args()

    token = _read_token(args.token_file)
    if not token:
        print("wb-mcp-http: 缺少 token 文件 %s，拒绝启动" % args.token_file,
              file=sys.stderr, flush=True)
        sys.exit(2)

    mod = _load_module(args.module)
    server = getattr(mod, "_server", None) or getattr(mod, "_SERVER", None)
    if server is None:
        print("wb-mcp-http: %s 里找不到 _server" % args.module, file=sys.stderr, flush=True)
        sys.exit(3)
    ro = bool(getattr(mod, "_READONLY_TOOLS", False))
    vis = getattr(mod, "_visible_tools", None)
    n_tools = len(vis()) if callable(vis) else len(getattr(mod, "TOOLS", []))
    init_ctx = getattr(mod, "_init_ctx", None)
    if callable(init_ctx):
        init_ctx()

    import contextlib
    import uvicorn
    from starlette.applications import Starlette
    from starlette.routing import Mount
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    manager = StreamableHTTPSessionManager(app=server, event_store=None,
                                           json_response=True, stateless=True)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            yield

    app = Starlette(routes=[Mount("/", app=manager.handle_request)], lifespan=lifespan)
    app = _AuthMiddleware(app, token, getattr(mod, "SERVER_NAME", "?"), ro, n_tools)
    print("wb-mcp-http: %s 监听 127.0.0.1:%d  path=/mcp  ro=%s  tools=%d"
          % (getattr(mod, "SERVER_NAME", "?"), args.port, ro, n_tools),
          file=sys.stderr, flush=True)
    cfg = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning",
                         access_log=False, lifespan="on", timeout_keep_alive=75)
    uvicorn.Server(cfg).run()


if __name__ == "__main__":
    main()

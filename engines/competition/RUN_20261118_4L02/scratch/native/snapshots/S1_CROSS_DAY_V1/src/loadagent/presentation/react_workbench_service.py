"""Serve a built React workbench with same-origin access to a loopback Python API."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from starlette.applications import Starlette
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles


def create_app(frontend_root, backend_url, *, instance_id="", transport=None):
    directory = Path(frontend_root).resolve()
    entry = directory / "platform.html"
    if not entry.is_file():
        raise ValueError("React构建缺失；请先执行build:platform，不回退到旧产物或Streamlit")
    target = urlsplit(backend_url)
    if (
        target.scheme != "http"
        or target.hostname not in {"127.0.0.1", "localhost", "::1"}
        or target.username
        or target.password
        or target.path not in {"", "/"}
        or target.query
        or target.fragment
        or target.port is None
    ):
        raise ValueError("backend_url必须是带端口的本机HTTP服务根地址")
    backend_url = backend_url.rstrip("/")
    opener = build_opener(ProxyHandler({}))

    def forward(path, query, method, body, headers):
        url = backend_url + "/" + quote(path, safe="/") + ("?" + query if query else "")
        req = Request(
            url,
            data=body if method not in {"GET", "HEAD"} else None,
            headers=headers,
            method=method,
        )
        try:
            response = opener.open(req, timeout=120)
        except HTTPError as error:
            response = error
        with response:
            keep = {
                k: v
                for k, v in response.headers.items()
                if k.lower()
                in {"content-type", "content-disposition", "content-encoding", "cache-control"}
            }
            return response.status, response.read(), keep

    async def proxy(request):
        chunks = []
        length = 0
        async for chunk in request.stream():
            length += len(chunk)
            if length > 8 * 1024 * 1024:
                return JSONResponse({"error": "输入请求超过8MiB限制"}, status_code=413)
            chunks.append(chunk)
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() in {"content-type", "accept", "if-none-match"}
        }
        try:
            status, body, response_headers = await asyncio.to_thread(
                transport or forward,
                request.path_params["path"],
                request.url.query,
                request.method,
                b"".join(chunks),
                headers,
            )
            return Response(body, status_code=status, headers=response_headers)
        except (URLError, OSError, TimeoutError):
            return JSONResponse(
                {"error": "无法连接Python业务后台；输入保留，请检查后台后重试"}, status_code=502
            )

    async def health(request):
        # StaticFiles serves the current disk contents, including rebuilds made
        # after startup. Report that same build instead of a cached startup hash.
        try:
            build_identity = sha256(entry.read_bytes()).hexdigest()
        except OSError:
            return JSONResponse(
                {"error": "React构建暂不可读，请等待构建完成后重试"}, status_code=503
            )
        return JSONResponse(
            {
                "ui_service": "loadagent-react-workbench",
                "ui_stack": "React+Three.js/R3F",
                "instance_id": instance_id,
                "build_sha256": build_identity,
                "backend_url": backend_url,
            }
        )

    async def home(request):
        return RedirectResponse("/platform.html")

    return Starlette(
        routes=[
            Route("/ui-healthz", health),
            Route("/", home),
            Route(
                "/api/{path:path}",
                proxy,
                methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
            ),
            Mount("/", StaticFiles(directory=directory)),
        ]
    )

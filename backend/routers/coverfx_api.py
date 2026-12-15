# -*- coding: utf-8 -*-
"""封面动效 API：取一次分析结果、统计、清除、标记无需动效。"""
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import coverfx
from ..simple import body, qs


def _json(d, status=200):
    return JSONResponse(d, status_code=status)


async def fx_get(request: Request):
    path = qs(request, 'path')
    if not path:
        return _json({"ok": False, "error": "path required"}, 400)
    album = qs(request, 'album', '')
    try:
        max_px = int(qs(request, 'max_px', str(coverfx.DEFAULT_PX)))
    except (TypeError, ValueError):
        max_px = coverfx.DEFAULT_PX
    peek = qs(request, 'peek', '') in ('1', 'true', 'yes')
    force = qs(request, 'force', '') in ('1', 'true', 'yes')
    out = await run_in_threadpool(coverfx.ensure, path, album, max_px,
                                  coverfx.EFFECT_VER, peek, force)
    if not out.get("ok"):
        return _json(out, 404 if out.get("error") == "no_cover" else 400)
    return _json(out)


async def fx_stats(request: Request):
    return _json(await run_in_threadpool(coverfx.stats))


async def fx_clear(request: Request):
    data = await body(request)
    scope = (data.get("scope") or "all").lower()
    out = await run_in_threadpool(coverfx.clear, scope,
                                  data.get("album") or '', data.get("hash") or '')
    return _json(out)


async def fx_skip(request: Request):
    data = await body(request)
    out = await run_in_threadpool(coverfx.mark_skip, data.get("album") or '',
                                  bool(data.get("skip", True)))
    return _json(out)


async def fx_client(request: Request):
    """前端渲染器上报 WebGL2 能力与渲染结果，供 /api/playback/diag 定位。"""
    data = await body(request)
    return _json({"ok": True, "client": coverfx.client_report(data)})


async def fx_prune(request: Request):
    return _json(await run_in_threadpool(coverfx.prune))


routes = [
    Route('/api/coverfx/get', fx_get),
    Route('/api/coverfx/stats', fx_stats),
    Route('/api/coverfx/clear', fx_clear, methods=['POST']),
    Route('/api/coverfx/skip', fx_skip, methods=['POST']),
    Route('/api/coverfx/prune', fx_prune, methods=['POST']),
    Route('/api/coverfx/client', fx_client, methods=['POST']),
]

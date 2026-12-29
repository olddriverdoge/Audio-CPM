# -*- coding: utf-8 -*-
"""统一外部依赖包中心 API（/api/deps/*）。"""
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import deps
from ..simple import body, qs


def _json(d, status=200):
    return JSONResponse(d, status_code=status)


async def deps_status(request: Request):
    force = str(qs(request, 'refresh') or '') in ('1', 'true', 'yes')
    out = await run_in_threadpool(deps.status, force)
    return _json(out)


async def deps_refresh_manifest(request: Request):
    out = await run_in_threadpool(deps.fetch_remote_manifest, True)
    st = await run_in_threadpool(deps.status)
    return _json({'ok': bool(out.get('ok')), 'manifestOk': out.get('ok'), 'source': out.get('source') or st.get('remoteSource') or '', 'manifestError': out.get('error') or '',
                  'state': st, **({'error': out.get('error')} if not out.get('ok') else {})}, 200)


async def deps_install(request: Request):
    data = await body(request)
    pid = str(data.get('id') or '')
    if not pid:
        return _json({'ok': False, 'error': '缺少依赖包 id'}, 400)
    out = await run_in_threadpool(deps.start_install, pid)
    return _json(out, 200)


async def deps_install_sync(request: Request):
    """同步安装（测试/脚本用；App 界面默认走后台 install 并轮询进度）。"""
    data = await body(request)
    pid = str(data.get('id') or '')
    if not pid:
        return _json({'ok': False, 'error': '缺少依赖包 id'}, 400)
    out = await run_in_threadpool(deps.install_sync, pid)
    return _json(out, 200)


async def deps_install_missing(request: Request):
    out = await run_in_threadpool(deps.start_install_missing)
    return _json(out, 200)


async def deps_uninstall(request: Request):
    data = await body(request)
    pid = str(data.get('id') or '')
    if not pid:
        return _json({'ok': False, 'error': '缺少依赖包 id'}, 400)
    out = await run_in_threadpool(deps.uninstall, pid)
    return _json(out, 200 if out.get('ok') else 400)


async def deps_verify(request: Request):
    data = await body(request)
    pid = str(data.get('id') or '')
    if pid:
        out = await run_in_threadpool(deps.verify_package, pid, True)
        return _json({'ok': True, 'item': out, 'state': await run_in_threadpool(deps.status, True)})
    out = await run_in_threadpool(deps.status, True)
    return _json(out)


routes = [
    Route('/api/deps/status', deps_status, methods=['GET']),
    Route('/api/deps/refresh_manifest', deps_refresh_manifest, methods=['POST']),
    Route('/api/deps/install', deps_install, methods=['POST']),
    Route('/api/deps/install_sync', deps_install_sync, methods=['POST']),
    Route('/api/deps/install_missing', deps_install_missing, methods=['POST']),
    Route('/api/deps/uninstall', deps_uninstall, methods=['POST']),
    Route('/api/deps/verify', deps_verify, methods=['POST']),
]

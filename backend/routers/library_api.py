# -*- coding: utf-8 -*-
"""曲库 API：配置目录、增量扫描、搜索、专辑聚合。"""
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..library import DEFAULT_SEARCH_FIELDS, GROUP_FIELDS, SEARCH_FIELDS, library, pending_metadata, confirm_metadata
from ..simple import body, qi, qs


def _json(d, status=200):
    return JSONResponse(d, status_code=status)


async def library_state(request: Request):
    return _json(await run_in_threadpool(library.state))


async def library_config(request: Request):
    data = await body(request)
    out = await run_in_threadpool(library.set_dirs, data.get("dirs") or [])
    if not out.get("ok"):
        return _json(out, 400)
    state = await run_in_threadpool(library.state)
    return _json({"ok": True, "dirs": out.get("dirs") or [], "state": state})


async def library_scan(request: Request):
    data = await body(request)
    out = await run_in_threadpool(library.start_scan, bool(data.get("force") or False))
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def library_cancel(request: Request):
    return _json(await run_in_threadpool(library.cancel_scan))


async def library_browse(request: Request):
    out = await run_in_threadpool(library.browse, qs(request, "path", ""))
    # 未配置/不在曲库范围内是业务状态，统一 200，前端按 ok 字段提示。
    return _json(out)


async def library_search(request: Request):
    fields_raw = qs(request, "fields", "")
    fields = [x.strip() for x in fields_raw.split(",") if x.strip()] if fields_raw else list(DEFAULT_SEARCH_FIELDS)
    fields = [x for x in fields if x in SEARCH_FIELDS]
    out = await run_in_threadpool(
        library.search, qs(request, "q", ""), fields,
        qi(request, "limit", 120), qi(request, "offset", 0)
    )
    return _json(out, 200 if out.get("ok") else 500)


async def library_groups(request: Request):
    field = qs(request, "field", "folder")
    if field not in GROUP_FIELDS:
        return _json({"ok": False, "error": "不支持的聚合维度", "field": field,
                      "groups": [], "total": 0})
    out = await run_in_threadpool(
        library.groups, field, qs(request, "q", ""),
        qi(request, "limit", 300), qi(request, "offset", 0)
    )
    return _json(out, 200 if out.get("ok") else 500)


async def library_group(request: Request):
    field = qs(request, "field", "folder")
    if field not in GROUP_FIELDS:
        return _json({"ok": False, "error": "不支持的聚合维度", "field": field, "tracks": []})
    out = await run_in_threadpool(
        library.group_tracks, field, qs(request, "key", ""),
        qs(request, "q", ""), qi(request, "limit", 500)
    )
    return _json(out, 200 if out.get("ok") else 500)


async def library_album(request: Request):
    out = await run_in_threadpool(library.album, qs(request, "path", ""))
    # “曲目不在曲库”是可预期的业务状态，不返回 HTTP 400：
    # 浮窗/播放管理会把错误当成资源失败，页面控制台会留下无意义的红字。
    return _json(out)


async def library_metadata_pending(request: Request):
    return _json({"ok": True, "tracks": await run_in_threadpool(pending_metadata, qi(request, "limit", 100))})


async def library_metadata_confirm(request: Request):
    data = await body(request)
    n = await run_in_threadpool(confirm_metadata, data.get("paths") or [])
    return _json({"ok": True, "confirmed": n})


routes = [
    Route('/api/library/state', library_state, methods=['GET']),
    Route('/api/library/config', library_config, methods=['POST']),
    Route('/api/library/scan', library_scan, methods=['POST']),
    Route('/api/library/scan/cancel', library_cancel, methods=['POST']),
    Route('/api/library/browse', library_browse, methods=['GET']),
    Route('/api/library/search', library_search, methods=['GET']),
    Route('/api/library/groups', library_groups, methods=['GET']),
    Route('/api/library/group', library_group, methods=['GET']),
    Route('/api/library/album', library_album, methods=['GET']),
    Route('/api/library/metadata/pending', library_metadata_pending, methods=['GET']),
    Route('/api/library/metadata/confirm', library_metadata_confirm, methods=['POST']),
]

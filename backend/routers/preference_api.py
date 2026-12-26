# -*- coding: utf-8 -*-
"""本地个人喜好 API：显式评价、永久封存、训练、文本反馈、文件夹分析。"""
import threading

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..preference import preference
from ..simple import body, qs


def _json(d, status=200):
    return JSONResponse(d, status_code=status)


async def pref_state(request: Request):
    out = await run_in_threadpool(preference.state)
    # 充电时且新增样本达到阈值才自动开始；训练在后台线程，不阻塞接口。
    try:
        preference.maybe_auto_train()
    except Exception:
        pass
    return _json(out)


async def pref_feedback(request: Request):
    data = await body(request)
    paths = data.get("paths") if isinstance(data.get("paths"), list) else None
    out = await run_in_threadpool(
        preference.set_feedback,
        data.get("path") or "", data.get("action") or "", data.get("rating") or 0,
        data.get("source") or "", paths,
    )
    if not out.get("ok"):
        return _json(out, 400)
    # 充电状态下达到自动训练阈值时在后台启动，不阻塞评价保存。
    try:
        threading.Thread(target=preference.maybe_auto_train, daemon=True).start()
    except Exception:
        pass
    return _json(out)


async def pref_settings(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.update_settings, data)
    return _json(out)


async def pref_train(request: Request):
    data = await body(request)
    out = await run_in_threadpool(
        preference.start_training, bool(data.get("force", True)),
        str(data.get("source") or "manual"),
    )
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_rollback(request: Request):
    out = await run_in_threadpool(preference.rollback_model)
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_train_state(request: Request):
    return _json({"ok": True, "training": preference.training_state(),
                  "state": await run_in_threadpool(preference.state)})


async def pref_analyze(request: Request):
    data = await body(request)
    include = data.get("includeSubdirs")
    if include is None:
        include = data.get("include_subdirs", True)
    out = await run_in_threadpool(
        preference.start_folder_analysis, data.get("dir") or data.get("path") or "", bool(include)
    )
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_analysis_state(request: Request):
    job = qs(request, "job", "")
    if not job:
        return _json({"ok": False, "error": "缺少分析任务编号"}, 400)
    out = await run_in_threadpool(preference.analysis_state, job)
    return _json(out, 200 if out.get("ok") else 404)


async def pref_semantic_debug(request: Request):
    out = await run_in_threadpool(preference.semantic_debug)
    return _json(out)


async def pref_analysis_cache(request: Request):
    inc_raw = qs(request, "includeSubdirs", "1")
    include = str(inc_raw).lower() not in ("0", "false", "no")
    out = await run_in_threadpool(
        preference.cached_analysis, qs(request, "dir", "") or qs(request, "path", ""), include
    )
    return _json(out)


routes = [
    Route('/api/preference/state', pref_state, methods=['GET']),
    Route('/api/preference/feedback', pref_feedback, methods=['POST']),
    Route('/api/preference/settings', pref_settings, methods=['POST']),
    Route('/api/preference/train', pref_train, methods=['POST']),
    Route('/api/preference/rollback', pref_rollback, methods=['POST']),
    Route('/api/preference/train/state', pref_train_state, methods=['GET']),
    Route('/api/preference/analyze', pref_analyze, methods=['POST']),
    Route('/api/preference/analysis_state', pref_analysis_state, methods=['GET']),
    Route('/api/preference/analysis_cache', pref_analysis_cache, methods=['GET']),
    Route('/api/preference/semantic_debug', pref_semantic_debug, methods=['GET']),
]
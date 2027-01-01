# -*- coding: utf-8 -*-
"""本地个人喜好 API：显式评价、永久封存、训练、文本反馈、文件夹分析。"""
import os
import threading

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ..preference import preference
from ..simple import body, qs


def _json(d, status=200):
    return JSONResponse(d, status_code=status)


def _biz_json(d, err_status=400):
    # 依赖不完整是「引导补全」场景，不是服务器错误：统一 HTTP 200 + code=DEPENDENCY_MISSING，
    # 确保前端 jfetch 直接拿到 missingDeps / depsAction，精准弹出「去依赖中心补全」按钮。
    if not d.get("ok") and d.get("code") == "DEPENDENCY_MISSING":
        return _json(d, 200)
    return _json(d, 200 if d.get("ok") else err_status)


async def pref_state(request: Request):
    # 状态接口只读：不探测电池、不触发自动训练（统一由 5 分钟离线调度判断）。
    out = await run_in_threadpool(preference.state)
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
    return _biz_json(out, 400)


async def pref_rollback(request: Request):
    out = await run_in_threadpool(preference.rollback_model)
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_train_state(request: Request):
    return _json({"ok": True, "training": preference.training_state(),
                  "state": await run_in_threadpool(preference.state)})


def _mid(request: Request) -> int:
    try:
        return int(request.path_params.get("model_id") or 0)
    except Exception:
        return 0


async def pref_models(request: Request):
    return _json(await run_in_threadpool(preference.list_models))


async def pref_model_create(request: Request):
    data = await body(request)
    # tracks：曲库路径/条目列表；trackFingerprints：旧格式打星池指纹，向后兼容
    tracks = data.get("tracks")
    if tracks is None:
        tracks = data.get("trackFingerprints") or []
    out = await run_in_threadpool(
        preference.create_model, data.get("name") or "", data.get("kind") or "sub", tracks,
        data.get("folders"), data.get("excludePaths") or [],
    )
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_model_rename(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.rename_model, _mid(request), data.get("name") or "")
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_model_tracks(request: Request):
    data = await body(request)
    tracks = None
    if "tracks" in data or "trackFingerprints" in data:
        tracks = data.get("tracks")
        if tracks is None:
            tracks = data.get("trackFingerprints") or []
    folders = data.get("folders") if "folders" in data else None
    exclude = None
    if "excludePaths" in data:
        exclude = data.get("excludePaths") or []
    elif "exclude_paths" in data:
        exclude = data.get("exclude_paths") or []
    # 没有任何来源字段时保持旧行为：空列表
    if tracks is None and folders is None and exclude is None:
        tracks = []
    out = await run_in_threadpool(
        preference.update_model_selection, _mid(request), tracks, folders, exclude)
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_model_sync(request: Request):
    out = await run_in_threadpool(preference.sync_model_sources, _mid(request))
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_pick_folders(request: Request):
    inc = qs(request, "includeSubdirs", "0") in ("1", "true", "True")
    out = await run_in_threadpool(preference.browse_pick_folders, qs(request, "path", "") or "", inc)
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_pick_preview(request: Request):
    data = await body(request)
    out = await run_in_threadpool(
        preference.preview_selection,
        data.get("folders") or [], data.get("tracks") or [],
        data.get("excludePaths") or [], data.get("prevPaths"),
    )
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_model_train(request: Request):
    out = await run_in_threadpool(preference.start_model_training, _mid(request))
    return _biz_json(out, 400)


async def pref_model_exclude_outliers(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.exclude_model_outliers, _mid(request), data.get("paths") or [])
    return _json(out, 200 if out.get("ok") else 400)


async def pref_model_strictness(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.set_model_strictness, _mid(request), data.get("strictness") or "")
    return _json(out, 200 if out.get("ok") else 400)


async def pref_style_rank(request: Request):
    data = await body(request)
    mid = data.get("modelId") or data.get("model_id") or 0
    try:
        lim = int(data.get("limit") or 400)
    except Exception:
        lim = 400
    inc = data.get("includeSubdirs")
    include = True if inc is None else bool(inc)
    out = await run_in_threadpool(
        preference.style_rank, mid, data.get("dir") or data.get("path") or "",
        data.get("paths"), lim, include,
        bool(data.get("onlyRecommended") or data.get("only_recommended")),
    )
    return _json(out, 200 if out.get("ok") else 400)


async def pref_model_publish(request: Request):
    data = await body(request)
    published = data.get("published")
    if published is None:
        published = data.get("publish", True)
    out = await run_in_threadpool(preference.publish_model, _mid(request), bool(published))
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_model_delete(request: Request):
    retrain = qs(request, "retrain", "0") in ("1", "true", "True")
    out = await run_in_threadpool(preference.delete_model, _mid(request), retrain)
    if not out.get("ok"):
        return _json(out, 400)
    return _json(out)


async def pref_analyze(request: Request):
    data = await body(request)
    include = data.get("includeSubdirs")
    if include is None:
        include = data.get("include_subdirs", True)
    out = await run_in_threadpool(
        preference.start_folder_analysis, data.get("dir") or data.get("path") or "", bool(include)
    )
    return _biz_json(out, 400)


async def pref_analysis_state(request: Request):
    job = qs(request, "job", "")
    if not job:
        return _json({"ok": False, "error": "缺少分析任务编号"}, 400)
    out = await run_in_threadpool(preference.analysis_state, job, qs(request, "dir", ""))
    return _json(out, 200 if out.get("ok") else 404)


async def pref_analysis_stop(request: Request):
    data = await body(request)
    inc = data.get("includeSubdirs")
    if inc is None:
        inc = data.get("include_subdirs")
    include = None if inc is None else bool(inc)
    tid = data.get("taskId") if data.get("taskId") is not None else data.get("task_id")
    out = await run_in_threadpool(
        preference.stop_folder_analysis,
        str(data.get("job") or data.get("jobId") or ""),
        str(data.get("dir") or data.get("path") or ""),
        include,
        int(tid) if tid not in (None, "") else None,
    )
    return _json(out, 200 if out.get("ok") else 400)


async def pref_analysis_resume(request: Request):
    data = await body(request)
    inc = data.get("includeSubdirs")
    if inc is None:
        inc = data.get("include_subdirs", True)
    out = await run_in_threadpool(
        preference.resume_folder_analysis,
        str(data.get("job") or data.get("jobId") or ""),
        data.get("dir") or data.get("path") or "",
        bool(inc),
    )
    return _biz_json(out, 400)


async def pref_semantic_debug(request: Request):
    out = await run_in_threadpool(preference.semantic_debug)
    return _json(out)


async def pref_training_diagnostic(request: Request):
    out = await run_in_threadpool(preference.training_diagnostic)
    return _json(out)


async def pref_analysis_cache(request: Request):
    inc_raw = qs(request, "includeSubdirs", "1")
    include = str(inc_raw).lower() not in ("0", "false", "no")
    out = await run_in_threadpool(
        preference.cached_analysis, qs(request, "dir", "") or qs(request, "path", ""), include
    )
    return _json(out)


async def pref_analysis_folders(request: Request):
    out = await run_in_threadpool(preference.analysis_folders)
    return _json(out)


async def pref_analysis_tasks(request: Request):
    out = await run_in_threadpool(preference.analysis_tasks)
    return _json(out)


async def pref_folders_status(request: Request):
    data = await body(request)
    dirs = data.get("dirs") if isinstance(data.get("dirs"), list) else None
    out = await run_in_threadpool(preference.folder_status, dirs)
    return _json(out)


async def pref_file_badges(request: Request):
    data = await body(request)
    paths = data.get("paths") if isinstance(data.get("paths"), list) else []
    out = await run_in_threadpool(preference.file_badges, paths)
    return _json(out)


async def pref_offline_status(request: Request):
    out = await run_in_threadpool(preference.offline_status)
    return _json(out)


async def pref_offline_add(request: Request):
    data = await body(request)
    include = data.get("includeSubdirs")
    if include is None:
        include = data.get("include_subdirs", True)
    out = await run_in_threadpool(preference.add_offline_task,
                                  data.get("dir") or data.get("path") or "", bool(include),
                                  bool(data.get("force")))
    return _json(out, 200 if out.get("ok") else 400)


async def pref_offline_remove(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.remove_offline_task, data.get("id"))
    return _json(out, 200 if out.get("ok") else 400)


async def pref_offline_clear(request: Request):
    out = await run_in_threadpool(preference.clear_done_offline_tasks)
    return _json(out)


async def pref_offline_stop(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.stop_offline_task, data.get("id"))
    return _json(out, 200 if out.get("ok") else 400)


async def pref_offline_resume(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.resume_offline_task, data.get("id"))
    return _json(out, 200 if out.get("ok") else 400)


async def pref_taste_clusters(request: Request):
    try:
        mid = int(qs(request, "model", "0") or 0)
    except Exception:
        mid = 0
    out = await run_in_threadpool(preference.list_taste_clusters, mid)
    return _json(out, 200 if out.get("ok") else 400)


async def pref_taste_cluster_op(request: Request):
    data = await body(request)
    out = await run_in_threadpool(preference.taste_cluster_op, data.get("action") or "", data)
    return _json(out, 200 if out.get("ok") else 400)


async def pref_offline_check(request: Request):
    # 手动“立即检查”只读一次电池并做同样的门槛判断；测试环境可用 AC2_TEST_MODE=1 注入假电池/假负载。
    override = None
    cpu_override = None
    try:
        data = await body(request)
        if os.environ.get("AC2_TEST_MODE") == "1":
            if isinstance(data.get("battery"), dict):
                override = data.get("battery")
            if isinstance(data.get("cpu"), dict):
                cpu_override = data.get("cpu")
    except Exception:
        pass
    tick = await run_in_threadpool(preference.scheduler_tick, "manual", override, cpu_override)
    status = await run_in_threadpool(preference.offline_status)
    return _json({"ok": True, "tick": tick, "status": status})


routes = [
    Route('/api/preference/state', pref_state, methods=['GET']),
    Route('/api/preference/feedback', pref_feedback, methods=['POST']),
    Route('/api/preference/settings', pref_settings, methods=['POST']),
    Route('/api/preference/models', pref_models, methods=['GET']),
    Route('/api/preference/models', pref_model_create, methods=['POST']),
    Route('/api/preference/models/{model_id}/rename', pref_model_rename, methods=['POST']),
    Route('/api/preference/models/{model_id}/tracks', pref_model_tracks, methods=['POST']),
    Route('/api/preference/models/{model_id}/train', pref_model_train, methods=['POST']),
    Route('/api/preference/models/{model_id}/exclude-outliers', pref_model_exclude_outliers, methods=['POST']),
    Route('/api/preference/models/{model_id}/strictness', pref_model_strictness, methods=['POST']),
    Route('/api/preference/style_rank', pref_style_rank, methods=['POST']),
    Route('/api/preference/models/{model_id}/sync', pref_model_sync, methods=['POST']),
    Route('/api/preference/pick_folders', pref_pick_folders, methods=['GET']),
    Route('/api/preference/pick_preview', pref_pick_preview, methods=['POST']),
    Route('/api/preference/models/{model_id}/publish', pref_model_publish, methods=['POST']),
    Route('/api/preference/models/{model_id}', pref_model_delete, methods=['DELETE']),
    Route('/api/preference/train', pref_train, methods=['POST']),
    Route('/api/preference/rollback', pref_rollback, methods=['POST']),
    Route('/api/preference/train/state', pref_train_state, methods=['GET']),
    Route('/api/preference/analyze', pref_analyze, methods=['POST']),
    Route('/api/preference/analysis_state', pref_analysis_state, methods=['GET']),
    Route('/api/preference/analysis_stop', pref_analysis_stop, methods=['POST']),
    Route('/api/preference/analysis_resume', pref_analysis_resume, methods=['POST']),
    Route('/api/preference/analysis_cache', pref_analysis_cache, methods=['GET']),
    Route('/api/preference/analysis_folders', pref_analysis_folders, methods=['GET']),
    Route('/api/preference/analysis_tasks', pref_analysis_tasks, methods=['GET']),
    Route('/api/preference/folders_status', pref_folders_status, methods=['POST']),
    Route('/api/preference/file_badges', pref_file_badges, methods=['POST']),
    Route('/api/preference/offline/status', pref_offline_status, methods=['GET']),
    Route('/api/preference/offline/add', pref_offline_add, methods=['POST']),
    Route('/api/preference/offline/remove', pref_offline_remove, methods=['POST']),
    Route('/api/preference/offline/clear', pref_offline_clear, methods=['POST']),
    Route('/api/preference/offline/check', pref_offline_check, methods=['POST']),
    Route('/api/preference/offline/stop', pref_offline_stop, methods=['POST']),
    Route('/api/preference/offline/resume', pref_offline_resume, methods=['POST']),
    Route('/api/preference/semantic_debug', pref_semantic_debug, methods=['GET']),
    Route('/api/preference/training_diagnostic', pref_training_diagnostic, methods=['GET']),
    Route('/api/preference/taste/clusters', pref_taste_clusters, methods=['GET']),
    Route('/api/preference/taste/clusters/op', pref_taste_cluster_op, methods=['POST']),
]
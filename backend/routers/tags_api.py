# -*- coding: utf-8 -*-
"""标签编辑 / 预设。Starlette 版。"""
import os

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.routing import Route

from ..config import TASK_PRESETS_FILE
from .. import library as library_mod
from ..task_presets import load_task_presets, save_task_presets
from ..simple import J, body
from ..storage import parse_ref

routes = []


async def api_edit_tags(request: Request):
    data = await body(request)
    return await run_in_threadpool(_edit_tags_impl, data)


def _edit_tags_impl(data):
    path = str(data.get('path') or '')
    ref = parse_ref(path)
    if ref.kind == 'dav':
        raise HTTPException(403, "readonly_source")
    if not os.path.isfile(ref.path):
        raise HTTPException(400, "file not found")
    # 元数据只保存到本机 App 数据库覆盖层，绝不改写音频文件（后续需要再单独提供写回入口）。
    saved = library_mod.save_metadata_override(ref.path, data.get('tags') or {}, data.get('remove') or [])
    return J({"ok": True, "localOnly": True, "saved": saved,
              "note": "已保存到本机曲库覆盖层，未修改音频文件"})


def api_get_task_presets(request: Request):
    return J(load_task_presets())


async def api_save_task_presets(request: Request):
    data = await body(request)
    if not isinstance(data.get('presets'), dict):
        raise HTTPException(400, "格式错误")
    save_task_presets(data)
    return J({"ok": True, "file": TASK_PRESETS_FILE})


routes.append(Route('/api/edit_tags', api_edit_tags, methods=['POST']))
routes.append(Route('/api/task-presets', api_get_task_presets))
routes.append(Route('/api/task-presets', api_save_task_presets, methods=['POST']))

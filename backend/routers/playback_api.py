# -*- coding: utf-8 -*-
"""本地 HiFi 播放控制（Android 原生桥；Termux 返回 not_supported）。"""
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

import os
import time

from .. import coverfx, native_bridge
from ..config import DATA_DIR
from ..simple import qs
from ..storage import parse_ref


def _log(msg):
    try:
        with open(os.path.join(DATA_DIR, 'ac2.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + str(msg) + '\n')
    except Exception:
        pass


async def _body(request):
    try:
        return await request.json()
    except Exception:
        return {}


def _local_path(raw):
    """前端传的是 local:/sdcard/... 这种引用，Java 侧只认真实路径。"""
    try:
        ref = parse_ref(raw or '')
        if ref.kind == 'local':
            return ref.path
    except Exception:
        pass
    return raw or ''


async def playback_open(request):
    d = await _body(request)
    raw = d.get('path') or ''
    path = _local_path(raw)
    if path.startswith('dav:'):
        return JSONResponse({'ok': False, 'error': 'HiFi 只支持本机文件'})
    r = await run_in_threadpool(
        native_bridge.playback_open,
        path,
        int(d.get('startMs') or 0),
        int(d.get('sampleRate') or 0),
        int(d.get('bitDepth') or 0),
        int(d.get('channels') or 0))
    _log('playback open %s -> %s' % (path, r))
    return JSONResponse(r)


async def playback_pause(request):
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'pause'))


async def playback_resume(request):
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'resume'))


async def playback_stop(request):
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'stop'))


async def playback_seek(request):
    d = await _body(request)
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'seek', int(d.get('positionMs') or 0)))


async def playback_meta(request):
    d = await _body(request)
    path = _local_path(d.get('path') or '')
    return JSONResponse(await run_in_threadpool(
        native_bridge.playback_meta, path,
        d.get('title') or '', d.get('artist') or '',
        d.get('composer') or '', d.get('album') or ''))


async def playback_state(request):
    return JSONResponse(await run_in_threadpool(native_bridge.playback_state))


def _diag_text(p: dict) -> str:
    st = p.get('state') or {}
    fx = p.get('coverfx') or {}

    def v(x, dash='-'):
        return dash if x is None or x == '' else str(x)
    lines = [
        'Audio-CPM 播放诊断',
        '=' * 40,
        '播放状态: playing=%s  位置=%sms / %sms' % (v(st.get('playing')), v(st.get('positionMs')), v(st.get('durationMs'))),
        '当前曲目: ' + str(st.get('path') or '(未播放)'),
        '输出模式: ' + str(st.get('outputMode') or ''),
        '采样率  : %s Hz / %s bit / %s ch' % (v(st.get('sampleRate')), v(st.get('bitDepth')), v(st.get('channels'))),
        '',
        '封面动效',
        '-' * 40,
        '路径解析: %s  exists=%s' % (v(fx.get('kind')), v(fx.get('exists'))),
        '内嵌封面: %s  (%s bytes)' % (v(fx.get('has_cover')), v(fx.get('cover_bytes'))),
        'ffmpeg  : ' + str(fx.get('ffmpeg')),
        '结果    : ' + str(fx.get('mode') or fx.get('error') or '') +
        ('  (已跳过：专辑标记不动效)' if fx.get('skipped') else ''),
        '判定分数: ' + v(fx.get('score')),
        '缓存命中: ' + str(fx.get('cached')),
        '判定依据: ' + str(fx.get('why') or ''),
        '资产    : %s | %s' % (v(fx.get('subject')), v(fx.get('bg'))),
        '提示    : %s' % ('加 ?recalc=1 可强制重算并覆盖旧缓存' if fx.get('cached') else ''),
    ]
    if p.get('errorLog'):
        lines += ['', '播放错误日志', '-' * 40, p['errorLog'][-800:]]
    return '\n'.join(lines) + '\n'


async def playback_diag(request):
    """真机排查入口：浏览器打开 http://127.0.0.1:8765/api/playback/diag 即可。"""
    st = await run_in_threadpool(native_bridge.playback_state)
    sp = await run_in_threadpool(native_bridge.playback_spectrum, None)
    err = ''
    try:
        fp = os.path.join(DATA_DIR, 'player_error.txt')
        if os.path.exists(fp):
            with open(fp, 'r', encoding='utf-8', errors='ignore') as f:
                err = f.read()[-3000:]
    except Exception:
        pass
    wlog = ''
    try:
        lp = os.path.join(DATA_DIR, 'ac2.log')
        if os.path.exists(lp):
            with open(lp, 'r', encoding='utf-8', errors='ignore') as f:
                lines = [ln.rstrip() for ln in f.readlines()[-400:] if 'waveform' in ln]
            wlog = '\n'.join(lines[-25:])
    except Exception:
        pass
    # 封面动效诊断：直接用当前播放路径跑一次（不用手工拼 /api/coverfx/get 的 path 参数）
    fx = None
    try:
        cur = (st or {}).get('path') or ''
        compute = qs(request, 'fx', '1') not in ('0', 'false', 'no')
        recalc = qs(request, 'recalc', '') in ('1', 'true', 'yes')
        fx = await run_in_threadpool(coverfx.diag, cur, '', coverfx.DEFAULT_PX, compute, recalc)
        fx['stats'] = await run_in_threadpool(coverfx.stats)
    except Exception as e:
        fx = {'ok': False, 'error': str(e)[:300]}

    payload = {
        'ok': True,
        'android': bool(os.environ.get('AC2_ANDROID')),
        'bridge': native_bridge.playback_available(),
        'state': st,
        'spectrum': sp,
        'coverfx': fx,
        'errorLog': err,
        'waveformLog': wlog,
    }
    # ?fmt=text：浏览器里直接看一段人读摘要
    if qs(request, 'fmt', '') == 'text':
        return PlainTextResponse(_diag_text(payload))
    return JSONResponse(payload)


async def playback_queue(request):
    d = await _body(request)
    raw = d.get('paths') or []
    paths = [_local_path(x) for x in raw if x]
    if not paths:
        return JSONResponse({'ok': False, 'error': 'empty queue'})
    r = await run_in_threadpool(
        native_bridge.playback_queue, paths,
        int(d.get('index') or 0), int(d.get('startMs') or 0))
    _log('playback queue size=%d index=%s -> %s' % (len(paths), d.get('index'), r))
    return JSONResponse(r)


async def playback_spectrum(request):
    enabled = request.query_params.get('enabled')
    lease = request.query_params.get('lease') == '1'
    release = request.query_params.get('release') == '1'
    r = await run_in_threadpool(
        native_bridge.playback_spectrum,
        None if enabled is None else enabled == '1', lease, release)
    return JSONResponse(r)


async def playback_queue_list(request):
    return JSONResponse(await run_in_threadpool(native_bridge.playback_queue_list))


async def playback_queue_play(request):
    d = await _body(request)
    r = await run_in_threadpool(native_bridge.playback_queue_play, int(d.get('index') or 0))
    return JSONResponse(r)


async def playback_volume(request):
    d = await _body(request)
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'volume',
                                                float(d.get('volume') or 0)))


async def playback_mode(request):
    d = await _body(request)
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'mode',
                                                {'repeat': int(d.get('repeat') or 0),
                                                 'shuffle': bool(d.get('shuffle'))}))


async def playback_skip(request):
    d = await _body(request)
    return JSONResponse(await run_in_threadpool(native_bridge.playback_control, 'skip',
                                                int(d.get('dir') or 1)))


routes = [
    Route('/api/playback/open', playback_open, methods=['POST']),
    Route('/api/playback/pause', playback_pause, methods=['POST']),
    Route('/api/playback/resume', playback_resume, methods=['POST']),
    Route('/api/playback/stop', playback_stop, methods=['POST']),
    Route('/api/playback/seek', playback_seek, methods=['POST']),
    Route('/api/playback/meta', playback_meta, methods=['POST']),
    Route('/api/playback/state', playback_state, methods=['GET']),
    Route('/api/playback/spectrum', playback_spectrum, methods=['GET']),
    Route('/api/playback/queue/list', playback_queue_list, methods=['GET']),
    Route('/api/playback/queue/play', playback_queue_play, methods=['POST']),
    Route('/api/playback/queue', playback_queue, methods=['POST']),
    Route('/api/playback/volume', playback_volume, methods=['POST']),
    Route('/api/playback/mode', playback_mode, methods=['POST']),
    Route('/api/playback/skip', playback_skip, methods=['POST']),
    Route('/api/playback/diag', playback_diag, methods=['GET']),
]

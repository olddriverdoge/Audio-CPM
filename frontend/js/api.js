/* ---------------- Api ---------------- */
const Api = (() => {
  const enc = encodeURIComponent;
  async function jfetch(url, opts) {
    let r;
    try { r = await fetch(url, opts); }
    catch (e) { throw new Error(I18n.tr('网络错误: {msg}', {msg: e.message})); }
    if (!r.ok) {
      let text = '';
      try { text = await r.text(); } catch (_) {}
      let msg = text, code = '', missingDeps = [], parsed = null;
      try {
        const j = JSON.parse(text);
        parsed = j;
        msg = j.error || j.detail || j.message || text;
        code = j.code || '';
        missingDeps = Array.isArray(j.missingDeps) ? j.missingDeps : [];
      } catch (_) {}
      const err = new Error(I18n.tr((msg || ('HTTP ' + r.status)).slice(0, 300)));
      err.code = code;
      err.missingDeps = missingDeps;
      err.data = parsed;
      err.status = r.status;
      throw err;
    }
    try { return await r.json(); }
    catch (e) { throw new Error(I18n.tr('响应解析失败')); }
  }
  const jpost = (url, body) => jfetch(url, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  return {
    caps: () => jfetch('/api/capabilities'),
    browse: p => jfetch('/api/browse?path=' + enc(p)),
    probe: p => jfetch('/api/probe_file?path=' + enc(p)),
    editTags: (path, tags, remove) => jpost('/api/edit_tags', {path, tags, remove}),
    play: (path, player, activity) => jpost('/api/play', {path, player, activity}),
    tree: p => jfetch('/api/tree?path=' + enc(p)),
    move: (sources, target, conflict) => jpost('/api/move', {sources, target, conflict}),
    copy: (sources, target, conflict) => jpost('/api/copy', {sources, target, conflict}),
    mkdir: (parent, name) => jpost('/api/mkdir', {parent, name}),
    rmdir: path => jpost('/api/rmdir', {path}),
    renameDir: (path, new_name) => jpost('/api/rename_dir', {path, new_name}),
    remove: paths => jpost('/api/delete', {paths}),
    start: cfg => jpost('/api/start', cfg),
    cancelTask: id => jpost('/api/task/' + id + '/cancel', {}),
    tasks: () => jfetch('/api/tasks'),
    taskPresets: () => jfetch('/api/task-presets'),
    saveTaskPresets: data => jpost('/api/task-presets', data),
    roots: () => jfetch('/api/roots'),
    sources: () => jfetch('/api/storage/sources'),
    saveSource: data => jpost('/api/storage/sources', data),
    deleteSource: id => jpost('/api/storage/sources/delete', {id}),
    testSource: data => jpost('/api/storage/test', data),
    thumbUrl: (p, size) => '/api/thumb?path=' + enc(p) + '&size=' + size,
    waveform: (p, n) => jfetch('/api/waveform?path=' + enc(p) + '&buckets=' + (n || 160)),
    imageUrl: p => '/api/image?path=' + enc(p),
    folderCoverUrl: p => '/api/folder_cover?path=' + enc(p),
    coverUrl: p => '/api/cover?path=' + enc(p) + '&t=' + Date.now(),
    playbackOpen: (path, startMs, sampleRate, bitDepth, channels) => jpost('/api/playback/open', {path, startMs, sampleRate, bitDepth, channels}),
    playbackMeta: (path, tags) => jpost('/api/playback/meta', {
      path,
      title: tags && tags.title || '',
      artist: tags && tags.artist || '',
      composer: tags && tags.composer || '',
      album: tags && tags.album || ''
    }),
    playbackState: () => jfetch('/api/playback/state'),
    playbackQueueList: () => jfetch('/api/playback/queue/list'),
    playbackQueuePlay: index => jpost('/api/playback/queue/play', {index: Number(index) || 0}),
  playbackQueue: (paths, index, startMs) => jpost('/api/playback/queue', {paths, index, startMs}),
    playbackSpectrum: (enabled, opts) => {
      const o = opts || {};
      const q = [];
      if (enabled !== undefined) q.push('enabled=' + (enabled ? '1' : '0'));
      if (o.lease || (window.__AC2_FLOAT_MODE && enabled !== false)) q.push('lease=1');
      if (o.release) q.push('release=1');
      return jfetch('/api/playback/spectrum' + (q.length ? ('?' + q.join('&')) : ''));
    },
    playbackPause: () => jpost('/api/playback/pause', {}),
    playbackResume: () => jpost('/api/playback/resume', {}),
    playbackStop: () => jpost('/api/playback/stop', {}),
    playbackSeek: ms => jpost('/api/playback/seek', {positionMs: ms}),
    playbackVolume: v => jpost('/api/playback/volume', {volume: v}),
    playbackMode: (repeat, shuffle) => jpost('/api/playback/mode', {repeat, shuffle}),
    playbackSkip: dir => jpost('/api/playback/skip', {dir}),
    audioFx: (op, a, b) => jpost('/api/audio/fx', {op, a, b}),
    audioInfo: () => jfetch('/api/audio/info'),
    libraryState: () => jfetch('/api/library/state'),
    libraryConfig: dirs => jpost('/api/library/config', {dirs}),
    libraryScan: force => jpost('/api/library/scan', {force: !!force}),
    libraryMetadataPending: limit => jfetch('/api/library/metadata/pending?limit=' + enc(limit || 100)),
    libraryMetadataConfirm: paths => jpost('/api/library/metadata/confirm', {paths}),
    libraryCancel: () => jpost('/api/library/scan/cancel', {}),
    libraryBrowse: path => jfetch('/api/library/browse?path=' + enc(path || '')),
    librarySearch: (q, fields) => jfetch('/api/library/search?q=' + enc(q || '') +
      '&fields=' + enc((fields || []).join(',')) + '&limit=200'),
    prefState: () => jfetch('/api/preference/state'),
    spaceOverview: () => jfetch('/api/space/overview'),
    spaceClean: (action, model_id) => jpost('/api/space/clean', {action, model_id: Number(model_id) || 0}),
    spaceVacuum: (db) => jpost('/api/space/vacuum', {db: db || 'all'}),
    spacePrune: () => jpost('/api/space/prune', {}),
    spacePolicySave: (payload) => jpost('/api/space/policy', payload || {}),
    prefSemanticDebug: () => jfetch('/api/preference/semantic_debug'),
    prefTrainingDiagnostic: () => jfetch('/api/preference/training_diagnostic'),
    prefFeedback: (path, action, rating, source) => jpost('/api/preference/feedback', {path, action, rating: Number(rating) || 0, source: source || ''}),
    prefBatch: (paths, action, rating, source) => jpost('/api/preference/feedback', {paths: paths || [], action, rating: Number(rating) || 0, source: source || 'batch'}),
    prefSettings: data => jpost('/api/preference/settings', data || {}),
    prefTrain: force => jpost('/api/preference/train', {force: force !== false, source: 'manual'}),
    prefTrainState: () => jfetch('/api/preference/train/state'),
    prefModels: () => jfetch('/api/preference/models'),
    prefTasteClusters: mid => jfetch('/api/preference/taste/clusters' + (mid ? ('?model=' + enc(mid)) : '')),
    prefTasteClusterOp: payload => jpost('/api/preference/taste/clusters/op', payload || {}),
    prefModelCreate: (name, kind, tracks, folders, excludePaths) => jpost('/api/preference/models', {name, kind, tracks: tracks || [], folders: folders || [], excludePaths: excludePaths || []}),
    prefModelRename: (id, name) => jpost('/api/preference/models/' + enc(id) + '/rename', {name}),
    prefModelTracks: (id, tracks, folders, excludePaths) => {
      const body = {};
      if (tracks != null) body.tracks = tracks;
      if (folders != null) body.folders = folders;
      if (excludePaths != null) body.excludePaths = excludePaths;
      return jpost('/api/preference/models/' + enc(id) + '/tracks', body);
    },
    prefModelSync: id => jpost('/api/preference/models/' + enc(id) + '/sync', {}),
    prefPickFolders: (path, includeSubdirs) => jfetch('/api/preference/pick_folders?path=' + enc(path || '') + '&includeSubdirs=' + (includeSubdirs ? '1' : '0')),
    prefPickPreview: (folders, tracks, excludePaths, prevPaths) => jpost('/api/preference/pick_preview', {
      folders: folders || [], tracks: tracks || [], excludePaths: excludePaths || [],
      prevPaths: prevPaths == null ? null : prevPaths
    }),
    prefModelTrain: id => jpost('/api/preference/models/' + enc(id) + '/train', {}),
    prefModelDropOutliers: (id, paths) => jpost('/api/preference/models/' + enc(id) + '/exclude-outliers', {paths: paths || []}),
    prefModelPublish: (id, published) => jpost('/api/preference/models/' + enc(id) + '/publish', {published: !!published}),
    prefModelDelete: (id, retrain) => jfetch('/api/preference/models/' + enc(id) + (retrain ? '?retrain=1' : ''), {method: 'DELETE'}),
    prefRollback: () => jpost('/api/preference/rollback', {}),
    prefAnalyze: (dir, includeSubdirs) => jpost('/api/preference/analyze', {dir, includeSubdirs: includeSubdirs !== false}),
    prefAnalysisState: (job, dir) => jfetch('/api/preference/analysis_state?job=' + enc(job || '') +
      (dir ? '&dir=' + enc(dir) : '')),
    prefAnalysisStop: (opts) => jpost('/api/preference/analysis_stop', opts || {}),
    prefAnalysisResume: (opts) => jpost('/api/preference/analysis_resume', opts || {}),
    prefAnalysisCache: (dir, includeSubdirs) => jfetch('/api/preference/analysis_cache?dir=' + enc(dir || '') +
      '&includeSubdirs=' + (includeSubdirs === false ? '0' : '1')),
    prefAnalysisFolders: () => jfetch('/api/preference/analysis_folders'),
    prefAnalysisTasks: () => jfetch('/api/preference/analysis_tasks'),
    prefFoldersStatus: (dirs) => jpost('/api/preference/folders_status', {dirs: dirs || []}),
    prefFileBadges: (paths) => jpost('/api/preference/file_badges', {paths: paths || []}),
    prefOfflineStatus: () => jfetch('/api/preference/offline/status'),
    prefOfflineAdd: (dir, includeSubdirs, force) => jpost('/api/preference/offline/add', {dir, includeSubdirs: includeSubdirs !== false, force: !!force}),
    prefOfflineRemove: id => jpost('/api/preference/offline/remove', {id: Number(id) || 0}),
    prefOfflineClear: () => jpost('/api/preference/offline/clear', {}),
    prefOfflineCheck: () => jpost('/api/preference/offline/check', {}),
    prefOfflineStop: id => jpost('/api/preference/offline/stop', {id: Number(id) || 0}),
    prefOfflineResume: id => jpost('/api/preference/offline/resume', {id: Number(id) || 0}),
    libraryAlbum: path => jfetch('/api/library/album?path=' + enc(path)),
    libraryGroups: (field, q) => jfetch('/api/library/groups?field=' + enc(field || 'folder') +
      '&q=' + enc(q || '') + '&limit=800'),
    libraryGroup: (field, key) => jfetch('/api/library/group?field=' + enc(field || 'folder') +
      '&key=' + enc(key || '') + '&limit=2000'),
    audioDevices: () => jfetch('/api/audio/devices'),
    setAudioDevice: id => jpost('/api/audio/device', {id: Number(id) || 0}),
    setAudioFocus: enabled => jpost('/api/audio/focus', {enabled: !!enabled}),
    renamePreview: cfg => jpost('/api/tasks/rename-preview', cfg),
    metadataPreview: cfg => jpost('/api/tasks/metadata-preview', cfg),
    appUpdate: force => {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 6000);
      return jfetch('/api/app_update' + (force ? '?force=1' : ''), {signal: ctrl.signal})
        .finally(() => clearTimeout(timer));
    },
    prefModelStrictness: (id, strictness) => jpost('/api/preference/models/' + enc(id) + '/strictness', {strictness: String(strictness || '')}),
    prefStyleRank: payload => jpost('/api/preference/style_rank', payload || {}),
    depsStatus: refresh => jfetch('/api/deps/status' + (refresh ? '?refresh=1' : '')),
    depsRefreshManifest: () => jpost('/api/deps/refresh_manifest', {}),
    depsInstall: id => jpost('/api/deps/install', {id: String(id || '')}),
    depsInstallMissing: () => jpost('/api/deps/install_missing', {}),
    depsUninstall: id => jpost('/api/deps/uninstall', {id: String(id || '')}),
    depsVerify: id => jpost('/api/deps/verify', id ? {id: String(id)} : {})
  };
})();

# -*- coding: utf-8 -*-
"""曲库聚合浏览（groups / group_tracks）验收。

    python3 packaging/tests/library_groups_test.py

不依赖手机，用临时 sqlite 库塞假数据，验证：
  1) 维度合法性：title 不在 GROUP_FIELDS，非法维度软失败
  2) 分组计数/总时长正确，未知值归到空 key 且排在最后
  3) 组代表曲目 = 组内第一首（disc/track/文件名序），且优先挑有内嵌封面的那首
  4) 排序：年份倒序在前，其余自然序（"第2卷" < "第10卷"）
  5) group_tracks 只返回该组、顺序为 disc/track，边界不乱串组
  6) 搜索词过滤对分组同样生效
"""
import os
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

from backend import library as lib  # noqa: E402

results = []


def check(name, ok, extra=''):
    results.append((ok, name, extra))


tmp = tempfile.mkdtemp(prefix='ac2lib_')
lib.DB_FILE = os.path.join(tmp, 'test.db')
lib._init_db()

ROWS = [
    # dir, name, size, path, title, artist, album, album_artist, genre, year, composer,
    # track, disc, duration, folder, has_cover
    ('/m/Rock', '01 a.flac', 1, '/m/Rock/01 a.flac', 'A', 'BandA', 'First', '', 'Rock', '2001',
     'Comp1', '1', '1', 100.0, 'Rock', 0),
    ('/m/Rock', '02 b.flac', 2, '/m/Rock/02 b.flac', 'B', 'BandA', 'First', '', 'Rock', '2001',
     'Comp1', '2', '1', 200.0, 'Rock', 1),
    ('/m/Rock', '10 c.flac', 3, '/m/Rock/10 c.flac', 'C', 'BandB', 'Second', '', 'Rock', '1999',
     '', '3', '1', 50.5, 'Rock', 0),
    ('/m/Jazz/Sub', 'x.flac', 4, '/m/Jazz/Sub/x.flac', 'X', 'BandC', 'Cool', 'VA', 'Jazz', '',
     '', '1', '2', 30.0, '', 0),
    ('/m/Jazz', 'y.flac', 5, '/m/Jazz/y.flac', 'Y', '', 'Cool', 'VA', 'Jazz', '2010',
     '', '', '', 10.0, 'Jazz', 0),
    # dir/folder/artist 全缺：验证"（未知）"桶
    ('', 'z.flac', 6, '/m/z.flac', 'Z', '', 'Cool', '', '', '', '', '', '', 5.0, '', 0),
]


def seed():
    cols = ('dir,name,size,path,title,artist,album,album_artist,genre,year,composer,'
            'track,disc,duration,folder,has_cover')
    with lib._conn() as c:
        for r in ROWS:
            c.execute('INSERT INTO tracks (' + cols + ') VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', r)


seed()
store = lib.library

# 1) 维度合法性
check('title 不在聚合维度', 'title' not in lib.GROUP_FIELDS, str(lib.GROUP_FIELDS))
bad = store.groups('title')
check('非法维度软失败', bad.get('ok') is False and not bad.get('groups'), str(bad)[:80])
bad2 = store.group_tracks('title', 'x')
check('group_tracks 非法维度软失败', bad2.get('ok') is False and not bad2.get('tracks'))

# 2) 文件夹分组
g = store.groups('folder')
gs = g['groups']
by = {x['key']: x for x in gs}
check('folder 分组 Ok', g.get('ok') is True and g['field'] == 'folder')
check('folder 组数=4', len(gs) == 4, str([x['key'] for x in gs]))
check('folder 空键排最后', gs[-1]['key'] == '', str([x['key'] for x in gs]))
check('folder 空键 label=（未知）', gs[-1]['label'] == '（未知）', gs[-1]['label'])
check('Rock 组 3 首', by['Rock']['count'] == 3, str(by['Rock']['count']))
check('Rock 组时长 350.5', abs(by['Rock']['duration'] - 350.5) < 1e-6, str(by['Rock']['duration']))
check('Jazz 组 1 首', by['Jazz']['count'] == 1, str(by['Jazz']['count']))
check('folder 缺失退回 dir 末段', by.get('Sub') is not None, str([x['key'] for x in gs]))

# 3) 代表曲目：Rock 组应挑 track2（有封面），而不是 track1
check('Rock 组封面取有封面的第 2 首', by['Rock']['coverPath'].endswith('02 b.flac'), by['Rock']['coverPath'])
check('Rock 组 hasCover=True', by['Rock']['hasCover'] is True)
# Jazz 组无内嵌封面 → 取组内第一首（dir=/m/Jazz 的 y 在 /m/Jazz/Sub 之前？按 key 不同组，这里只验 Jazz 组）
check('Jazz 组无封面标记', by['Jazz']['hasCover'] is False)
check('Jazz 组代表曲目=组内第一首', by['Jazz']['coverPath'].endswith('y.flac'), by['Jazz']['coverPath'])
check('代表曲目带 local: 前缀', by['Rock']['coverPath'].startswith('local:'), by['Rock']['coverPath'])

# 4) 排序：year 倒序，artist 自然序
gy = store.groups('year')['groups']
years = [x['key'] for x in gy]
check('year 按数值倒序', years == ['2010', '2001', '1999', ''], str(years))
ga = store.groups('artist')['groups']
by_art = {x['key']: x for x in ga}
artists = [x['key'] for x in ga]
check('artist 自然序且空在最后',
      artists == ['BandA', 'BandB', 'BandC', 'VA', ''], str(artists))
check('artist 缺失退回 album_artist', 'VA' in by_art, str([x['key'] for x in ga]))
check('artist 合并 album_artist（BandA=2）',
      next(x for x in ga if x['key'] == 'BandA')['count'] == 2)
check('album 分组数=3', len(store.groups('album')['groups']) == 3,
      str([x['key'] for x in store.groups('album')['groups']]))

# 5) group_tracks
t = store.group_tracks('folder', 'Rock')
check('group_tracks Ok', t.get('ok') is True and t['key'] == 'Rock')
check('group_tracks 3 首', len(t['tracks']) == 3, str(len(t['tracks'])))
check('group_tracks 按 track 序', [x['title'] for x in t['tracks']] == ['A', 'B', 'C'],
      str([x['title'] for x in t['tracks']]))
check('group_tracks 总时长', abs(t['duration'] - 350.5) < 1e-6, str(t['duration']))
check('group_tracks 不串组', all(x['folder'] == 'Rock' for x in t['tracks']))
empty = store.group_tracks('folder', 'NoSuch')
check('空组不报错', empty.get('ok') is True and empty['tracks'] == [])

# 6) 搜索词过滤
qs = store.groups('folder', 'jazz')['groups']
check('搜索词过滤分组', [x['key'] for x in qs] == ['Jazz', 'Sub'], str([x['key'] for x in qs]))
qt = store.group_tracks('folder', 'Rock', 'banda')
check('搜索词过滤组内曲目', len(qt['tracks']) == 2, str(len(qt['tracks'])))

# 7) 分页
page = store.groups('folder', '', 2, 0)
check('limit 生效', len(page['groups']) == 2 and page['total'] == 4, str(page['total']))
page2 = store.groups('folder', '', 2, 2)
check('offset 生效', len(page2['groups']) == 2, str(len(page2['groups'])))

# 8) 与 search 语义一致（共用 _search_where）
s = store.search('banda', ['title', 'artist', 'album', 'folder'])
check('search 仍正常', s.get('ok') is True and s['total'] == 2, str(s.get('total')))

ok = sum(1 for r in results if r[0])
for good, name, extra in results:
    print(('OK   ' if good else 'FAIL ') + name + (('  → ' + extra) if (extra and not good) else ''))
print('\n%d/%d passed' % (ok, len(results)))
sys.exit(0 if ok == len(results) else 1)

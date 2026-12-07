"""crosswalk.py —— 老师 100 链 ↔ 平台 104 链的口径对照。

只写 monitor_crosswalk，绝不写平台 identity/decision。全部先标 candidate，人工确认后改 confirmed。
"""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

from wlp.util import DATA

SEED = DATA / 'seeds'


def norm(name: str) -> str:
    s = re.sub(r'[（(].*?[）)]', '', str(name or ''))
    s = s.replace('产业链', '').replace('产业', '').replace('大数据应用', '数据应用')
    s = re.sub(r'[\s\-—·、,，/]', '', s)
    return s.lower()


def _pairs(con):
    return [dict(r) for r in con.execute('SELECT no,name,board,track FROM roadmap_chain ORDER BY no')]


def _best(name: str, board: str | None, rows: list[dict]) -> tuple[dict | None, float]:
    n = norm(name)
    pool = [r for r in rows if not board or r['board'] == board] or rows
    best, score = None, 0.0
    for r in pool:
        rn = norm(r['name'])
        s = 1.0 if n == rn else SequenceMatcher(None, n, rn).ratio()
        if n and (n in rn or rn in n):
            s = max(s, 0.72)
        if s > score:
            best, score = r, s
    return best, round(score, 3)


def map_name(con, name: str, board: str | None = None) -> tuple[int | None, float]:
    r = con.execute("SELECT target_id,score FROM monitor_crosswalk WHERE source='r4_chain' AND source_id=?", (name,)).fetchone()
    if r and r['target_id']:
        return int(r['target_id']), float(r['score'] or 0)
    rows = _pairs(con)
    n = norm(name)
    for r in rows:
        if norm(r['name']) == n and (not board or r['board'] == board):
            return r['no'], 1.0
    best, score = _best(name, board, rows)
    if best and score >= 0.42:
        return best['no'], score
    return None, score


def build(con, r3_path=None) -> dict:
    r3_path = r3_path or (SEED / 'r3_chains.json')
    rows = _pairs(con)
    n = 0
    if r3_path and r3_path.is_file():
        data = json.loads(r3_path.read_text(encoding='utf-8'))
        for c in data.get('chains') or []:
            best, score = _best(c.get('chain') or '', c.get('board'), rows)
            if best and score >= 0.42:
                con.execute("""INSERT OR REPLACE INTO monitor_crosswalk(source,source_id,target,target_id,score,status,method,note,version)
                               VALUES('r3',?,?,?,?,?,?,?,?)""",
                            (str(c.get('cid') or c.get('chain')), 'chain', str(best['no']), score,
                             'confirmed' if score >= 0.999 else 'candidate', 'name_fuzzy',
                             f"{c.get('chain')} → {best['name']}", 'r3_v1'))
                n += 1
    # R4 动态里的链名直接映射到平台链
    r4 = SEED / 'r4_dynamics.json'
    names = {}
    if r4.is_file():
        for item in json.loads(r4.read_text(encoding='utf-8')).get('items') or []:
            for name in item.get('chains') or []:
                names.setdefault(name, item.get('board'))
    for name, board in names.items():
        no, score = map_name(con, name, board)
        if no:
            con.execute("""INSERT OR REPLACE INTO monitor_crosswalk(source,source_id,target,target_id,score,status,method,note,version)
                           VALUES('r4_chain',?,?,?,?,?,?,?,?)""",
                        (name, 'chain', str(no), score,
                         'confirmed' if score >= 0.999 else 'candidate', 'name_fuzzy',
                         f'{name} → {no}', 'r4_v1'))
    con.commit()
    return dict(r3=n, r4=len(names), stats=crosswalk_stats(con))


def crosswalk_stats(con) -> dict:
    total = con.execute('SELECT COUNT(*) c FROM monitor_crosswalk').fetchone()['c']
    by = {r['source']: r['c'] for r in con.execute('SELECT source,COUNT(*) c FROM monitor_crosswalk GROUP BY source')}
    return dict(total=total, by_source=by)

"""coverage.py —— 覆盖盲区：区分“没有动态”和“没有监测”。

对链、链节点、重点企业计算：查询覆盖、动态数量、来源多样性、新鲜度、监测状态。
状态：covered / thin / queried_empty / unmonitored。
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _stat(con, target_type, target_id, since):
    if target_type == 'chain':
        item_q = "SELECT DISTINCT l.item_id FROM monitor_link l WHERE l.target_type='chain' AND l.target_id=?"
        tid = str(target_id)
    elif target_type == 'chain_node':
        item_q = "SELECT DISTINCT l.item_id FROM monitor_link l WHERE l.target_type='chain_node' AND l.target_id=?"
        tid = str(target_id)
    else:
        item_q = "SELECT DISTINCT l.item_id FROM monitor_link l WHERE l.target_type='enterprise' AND l.target_id=?"
        tid = str(target_id)
    ids = [r['item_id'] for r in con.execute(item_q, (tid,))]
    items = 0
    sources = 0
    last_seen = None
    if ids:
        q = ','.join('?' * len(ids))
        row = con.execute(f'''SELECT COUNT(*) n, COUNT(DISTINCT source_domain) s, MAX(published_date) last
                              FROM monitor_item WHERE id IN ({q}) AND published_date>=?''', ids + [since]).fetchone()
        items, sources, last_seen = row['n'] or 0, row['s'] or 0, row['last']
    t = con.execute('SELECT last_query_at FROM monitor_target WHERE kind=? AND ref=?', (target_type, tid)).fetchone()
    last_query = t['last_query_at'] if t else None
    qc = con.execute('SELECT COUNT(*) c FROM monitor_query WHERE target_id=?', (f'{target_type}:{tid}',)).fetchone()['c']
    if not items and not qc:
        status = 'unmonitored'
    elif not items:
        status = 'queried_empty'
    elif sources <= 1 or (last_seen and last_seen < (date.today() - timedelta(days=14)).isoformat()):
        status = 'thin'
    else:
        status = 'covered'
    recency = 0.0
    if last_seen:
        try:
            recency = max(0.0, 1.0 - (date.today() - date.fromisoformat(last_seen[:10])).days / 30)
        except Exception:
            recency = 0.0
    query_recency = 0.0
    if last_query:
        try:
            query_recency = max(0.0, 1.0 - (datetime.now(timezone.utc) - datetime.fromisoformat(last_query.replace('Z', '+00:00'))).days / 35)
        except Exception:
            query_recency = 0.0
    score = round(min(1.0, min(1.0, items / 5) * 0.35 + min(1.0, sources / 3) * 0.3 + recency * 0.2 + query_recency * 0.15), 3)
    return dict(items=items, sources=sources, last_seen=last_seen, last_query=last_query,
                query_count=qc, status=status, score=score)


def build(con, days=30) -> dict:
    since = (date.today() - timedelta(days=int(days))).isoformat()
    con.execute('DELETE FROM monitor_coverage')
    n = 0
    for r in con.execute('SELECT no,name,board,track FROM roadmap_chain ORDER BY no'):
        s = _stat(con, 'chain', r['no'], since)
        con.execute('''INSERT OR REPLACE INTO monitor_coverage(target_type,target_id,name,parent,status,score,items,
                         independent_sources,last_seen,last_query,query_count,updated_at,detail_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ('chain', str(r['no']), r['name'], r['track'], s['status'], s['score'], s['items'],
                     s['sources'], s['last_seen'], s['last_query'], s['query_count'], _now(),
                     json.dumps(dict(board=r['board'], track=r['track']), ensure_ascii=False)))
        n += 1
    for r in con.execute('SELECT key,chain_no,name,short FROM chain_node ORDER BY chain_no, idx'):
        s = _stat(con, 'chain_node', r['key'], since)
        con.execute('''INSERT OR REPLACE INTO monitor_coverage(target_type,target_id,name,parent,status,score,items,
                         independent_sources,last_seen,last_query,query_count,updated_at,detail_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ('chain_node', r['key'], r['short'] or r['name'], str(r['chain_no']), s['status'], s['score'],
                     s['items'], s['sources'], s['last_seen'], s['last_query'], s['query_count'], _now(), '{}'))
        n += 1
    for r in con.execute("SELECT ref,label,parent_ref FROM monitor_target WHERE kind='enterprise' ORDER BY ref"):
        s = _stat(con, 'enterprise', r['ref'], since)
        con.execute('''INSERT OR REPLACE INTO monitor_coverage(target_type,target_id,name,parent,status,score,items,
                         independent_sources,last_seen,last_query,query_count,updated_at,detail_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    ('enterprise', r['ref'], r['label'], r['parent_ref'] or '', s['status'], s['score'], s['items'],
                     s['sources'], s['last_seen'], s['last_query'], s['query_count'], _now(), '{}'))
        n += 1
    con.commit()
    return summary(con)


def summary(con) -> dict:
    rows = [dict(r) for r in con.execute('''SELECT target_type,status,COUNT(*) n FROM monitor_coverage
                                            GROUP BY target_type,status ORDER BY target_type,status''')]
    return dict(total=con.execute('SELECT COUNT(*) c FROM monitor_coverage').fetchone()['c'], rows=rows)


def list_coverage(con, target_type=None, status=None, limit=200) -> list[dict]:
    w, args = [], []
    if target_type:
        w.append('target_type=?'); args.append(target_type)
    if status:
        w.append('status=?'); args.append(status)
    where = 'WHERE ' + ' AND '.join(w) if w else ''
    rows = [dict(r) for r in con.execute(f'SELECT * FROM monitor_coverage {where} ORDER BY score ASC LIMIT ?', args + [int(limit)])]
    order = {'unmonitored': 0, 'thin': 1, 'queried_empty': 2, 'covered': 3}
    rows.sort(key=lambda x: (order.get(x['status'], 4), x['score']))
    return rows

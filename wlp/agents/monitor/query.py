"""query.py —— 监测库只读查询（页面与 OAG/MCP 共用）。"""
from __future__ import annotations

import base64
import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from wlp.util import DB_PATH
from . import config
from . import schema
from .stats import overview as _overview, refresh_daily


class MonitorReader:
    def __init__(self, db=None):
        self.path = Path(db or DB_PATH)
        uri = f'file:{self.path}?mode=ro'
        self.con = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.execute('PRAGMA busy_timeout=5000')

    def close(self):
        self.con.close()

    # ------------------------------------------------------------------ 基础
    @staticmethod
    def _cursor(date_v: str | None, item_id: str | None) -> str | None:
        if not date_v or not item_id:
            return None
        return base64.urlsafe_b64encode(json.dumps([date_v, item_id]).encode()).decode().rstrip('=')

    @staticmethod
    def _un_cursor(c: str | None):
        if not c:
            return None, None
        try:
            raw = base64.urlsafe_b64decode(c + '=' * (-len(c) % 4))
            d, i = json.loads(raw)
            return str(d), str(i)
        except Exception:
            return None, None

    def _where(self, q=None, date_from=None, date_to=None, chain=None, board=None, track=None,
               category=None, min_impact=None, source=None, origin=None, node=None, enterprise=None):
        w, args = [], []
        if date_from:
            w.append('i.published_date >= ?'); args.append(date_from)
        if date_to:
            w.append('i.published_date <= ?'); args.append(date_to)
        if chain:
            w.append("EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='chain' AND l.target_id=?)")
            args.append(str(chain))
        if board:
            w.append("""EXISTS(SELECT 1 FROM monitor_link l JOIN roadmap_chain r ON CAST(l.target_id AS INTEGER)=r.no
                         WHERE l.item_id=i.id AND l.target_type='chain' AND r.board=?)""")
            args.append(board)
        if track:
            w.append("""EXISTS(SELECT 1 FROM monitor_link l JOIN roadmap_chain r ON CAST(l.target_id AS INTEGER)=r.no
                         WHERE l.item_id=i.id AND l.target_type='chain' AND r.track=?)""")
            args.append(track)
        if category:
            w.append('c.category = ?'); args.append(category)
        if min_impact is not None:
            w.append('COALESCE(c.impact,0) >= ?'); args.append(int(min_impact))
        if source:
            w.append('(i.source LIKE ? OR i.source_domain LIKE ?)'); args += [f'%{source}%', f'%{source}%']
        if origin:
            w.append('i.origin = ?'); args.append(origin)
        if node:
            w.append("""(EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='chain_node' AND l.target_id=?)
                        OR EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='industry_node' AND l.target_id=?))""")
            args += [str(node), str(node)]
        if enterprise:
            w.append("EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='enterprise' AND l.target_id=?)")
            args.append(str(enterprise))
        return w, args

    def _search_clause(self, q):
        if not q:
            return None, []
        tokens = [t for t in re.split(r'[\s,，;；]+', str(q).strip()) if t]
        short = len(str(q).strip()) < 3 or any(len(re.findall(r'[一-鿿]', t)) in (1, 2) and len(t) <= 2 for t in tokens)
        mode = schema.fts_mode(self.con)
        if mode != 'like' and not short:
            match = ' '.join('"' + t.replace('"', '') + '"' for t in tokens)
            return 'i.rowid IN (SELECT rowid FROM monitor_item_fts WHERE monitor_item_fts MATCH ?)', [match]
        like = f'%{q.strip()}%'
        return '(i.title LIKE ? OR i.excerpt LIKE ? OR i.content LIKE ?)', [like, like, like]

    # ------------------------------------------------------------------ 动态
    def items(self, limit=20, cursor=None, fields=None, **filters):
        limit = max(1, min(int(limit or 20), int((config().get('api') or {}).get('max_limit') or 100)))
        w, args = self._where(**filters)
        q = filters.get('q')
        clause, qa = self._search_clause(q)
        if clause:
            w.append(clause); args += qa
        cd, ci = self._un_cursor(cursor)
        if cd and ci:
            w.append('(i.published_date < ? OR (i.published_date = ? AND i.id < ?))')
            args += [cd, cd, ci]
        where = ('WHERE ' + ' AND '.join(w)) if w else ''
        sql = f"""SELECT i.*, c.primary_chain_no, c.chains_json, c.category, c.impact, c.summary,
                         c.industry_impact, c.zhejiang_impact, c.method AS class_method, c.confidence
                  FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                  {where}
                  ORDER BY i.published_date DESC, i.id DESC LIMIT ?"""
        rows = [dict(r) for r in self.con.execute(sql, args + [limit + 1])]
        more = len(rows) > limit
        rows = rows[:limit]
        self._attach_links(rows)
        for r in rows:
            m = r.get('class_method')
            r['knowledge_status'] = 'S' if m == 'seed' else ('I' if m in ('llm', 'rule') else ('U' if not m else 'F'))
            r['provenance'] = dict(origin=r.get('origin'), provider=r.get('provider'),
                                   content_source=r.get('content_source'), url=r.get('url'))
            if not (fields and 'content' in str(fields)):
                r.pop('content', None)
        next_cursor = self._cursor(rows[-1]['published_date'], rows[-1]['id']) if more and rows else None
        return dict(items=rows, count=len(rows), next_cursor=next_cursor)

    def item(self, item_id: str, include_content: bool = True):
        row = self.con.execute("""SELECT i.*, c.primary_chain_no, c.chains_json, c.category, c.impact, c.summary,
                                         c.industry_impact, c.zhejiang_impact, c.entities_json, c.quotes_json,
                                         c.method AS class_method, c.model AS class_model, c.confidence,
                                         c.dropped_json, c.created_at AS classified_at
                                  FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                  WHERE i.id=?""", (item_id,)).fetchone()
        if not row:
            raise KeyError(item_id)
        r = dict(row)
        self._attach_links([r])
        if not include_content:
            r.pop('content', None)
        m = r.get('class_method')
        r['knowledge_status'] = 'S' if m == 'seed' else ('I' if m in ('llm', 'rule') else ('U' if not m else 'F'))
        return r

    def _attach_links(self, rows: list[dict]) -> None:
        if not rows:
            return
        ids = [r['id'] for r in rows]
        q = ','.join('?' * len(ids))
        links = self.con.execute(f"""SELECT item_id,target_type,target_id,score,method,rank_no
                                     FROM monitor_link WHERE item_id IN ({q}) ORDER BY score DESC""", ids).fetchall()
        by = {i: {'chains': [], 'nodes': [], 'enterprises': [], 'tracks': [], 'macros': []} for i in ids}
        for l in links:
            b = by[l['item_id']]
            if l['target_type'] == 'chain':
                r = self.con.execute('SELECT no,name,board,track FROM roadmap_chain WHERE no=?', (l['target_id'],)).fetchone()
                if r:
                    b['chains'].append(dict(no=r['no'], name=re.sub(r'产业链$', '', r['name']), board=r['board'],
                                            track=r['track'], score=l['score'], method=l['method']))
            elif l['target_type'] == 'chain_node':
                r = self.con.execute('SELECT key,name,short,chain_no FROM chain_node WHERE key=?', (l['target_id'],)).fetchone()
                if r:
                    b['nodes'].append(dict(key=r['key'], name=r['short'] or r['name'], chain_no=r['chain_no'],
                                           score=l['score'], method=l['method']))
            elif l['target_type'] == 'industry_node':
                r = self.con.execute('SELECT code,name,level FROM industry_node WHERE code=?', (l['target_id'],)).fetchone()
                if r:
                    b['nodes'].append(dict(code=r['code'], name=r['name'], level=r['level'], score=l['score'], method=l['method']))
            elif l['target_type'] == 'enterprise':
                r = self.con.execute('SELECT code,name,province FROM enterprise WHERE code=?', (l['target_id'],)).fetchone()
                if r:
                    b['enterprises'].append(dict(code=r['code'], name=r['name'], province=r['province'],
                                                 score=l['score'], method=l['method']))
            elif l['target_type'] == 'track':
                b['tracks'].append(dict(name=l['target_id'], score=l['score']))
            elif l['target_type'] == 'macro':
                b['macros'].append(dict(ref=l['target_id'], score=l['score']))
        for r in rows:
            r.update(by.get(r['id'], {}))

    # ------------------------------------------------------------------ 产业链
    def chains(self, window_days=30):
        cutoff = (date.today() - timedelta(days=int(window_days))).isoformat()
        rows = []
        for r in self.con.execute('SELECT * FROM roadmap_chain ORDER BY no'):
            items = self.con.execute("""SELECT COUNT(DISTINCT l.item_id) c FROM monitor_link l
                                        JOIN monitor_item i ON i.id=l.item_id
                                        WHERE l.target_type='chain' AND l.target_id=? AND i.published_date>=?""",
                                     (str(r['no']), cutoff)).fetchone()['c']
            high = self.con.execute("""SELECT COUNT(DISTINCT l.item_id) c FROM monitor_link l
                                       JOIN monitor_item i ON i.id=l.item_id
                                       JOIN monitor_classification c2 ON c2.item_id=i.id
                                       WHERE l.target_type='chain' AND l.target_id=? AND i.published_date>=?
                                         AND c2.impact>=8""", (str(r['no']), cutoff)).fetchone()['c']
            rows.append(dict(no=r['no'], name=re.sub(r'产业链$', '', r['name']), board=r['board'], track=r['track'],
                             tier=r['tier'], score=r['score'], target=r['target'], items=items, high_impact=high))
        return dict(chains=rows, window_days=int(window_days))

    def chain(self, no: int, window_days=30):
        r = self.con.execute('SELECT * FROM roadmap_chain WHERE no=?', (no,)).fetchone()
        if not r:
            raise KeyError(no)
        cutoff = (date.today() - timedelta(days=int(window_days))).isoformat()
        nodes = [dict(x) for x in self.con.execute("""SELECT cn.key,cn.idx,cn.name,cn.short,cn.category,cn.rating,cn.share,
                         (SELECT COUNT(DISTINCT l.item_id) FROM monitor_link l JOIN monitor_item i ON i.id=l.item_id
                          WHERE l.target_type='chain_node' AND l.target_id=cn.key AND i.published_date>=?) items,
                         (SELECT MAX(i.published_date) FROM monitor_link l JOIN monitor_item i ON i.id=l.item_id
                          WHERE l.target_type='chain_node' AND l.target_id=cn.key) latest
                       FROM chain_node cn WHERE cn.chain_no=? ORDER BY cn.idx""", (cutoff, no))]
        items = self.items(limit=30, chain=no, fields='content')['items']
        return dict(chain=dict(no=r['no'], name=re.sub(r'产业链$', '', r['name']), board=r['board'], track=r['track'],
                               tier=r['tier'], score=r['score'], target=r['target'], direction=r['direction']),
                    nodes=nodes, items=items, window_days=int(window_days))

    def chain_daily(self, no: int, from_date: str | None = None, to_date: str | None = None):
        w, args = ['chain_no=?'], [int(no)]
        if from_date:
            w.append('day>=?'); args.append(from_date)
        if to_date:
            w.append('day<=?'); args.append(to_date)
        rows = [dict(r) for r in self.con.execute(
            f"SELECT day,items,high_impact FROM monitor_chain_daily WHERE {' AND '.join(w)} ORDER BY day", args)]
        return dict(chain_no=int(no), days=rows)

    # ------------------------------------------------------------------ 因果链 / 简报
    def causal(self, days=30, limit=20, chain=None):
        cutoff = (date.today() - timedelta(days=int(days))).isoformat()
        w, args = ["COALESCE(window_to,'') >= ?"], [cutoff]
        if chain:
            w.append('(steps_json LIKE ? OR thesis LIKE ?)'); args += [f'%"{chain}"%', f'%{chain}%']
        rows = [dict(r) for r in self.con.execute(
            f"SELECT * FROM monitor_causal WHERE {' AND '.join(w)} ORDER BY window_to DESC, created_at DESC LIMIT ?",
            args + [int(limit)])]
        for r in rows:
            try:
                r['steps'] = json.loads(r.pop('steps_json') or '[]')
            except Exception:
                r['steps'] = []
        return dict(chains=rows, count=len(rows))

    def causal_one(self, cid: str):
        r = self.con.execute('SELECT * FROM monitor_causal WHERE id=?', (cid,)).fetchone()
        if not r:
            raise KeyError(cid)
        d = dict(r)
        try:
            d['steps'] = json.loads(d.pop('steps_json') or '[]')
        except Exception:
            d['steps'] = []
        return d

    def briefs(self, kind=None, limit=20):
        w, args = [], []
        if kind:
            w.append('kind=?'); args.append(kind)
        rows = [dict(r) for r in self.con.execute(
            f"SELECT id,kind,scope_type,scope_id,window_from,window_to,title,source,digest,created_at,validation_json "
            f"FROM monitor_brief {'WHERE ' + ' AND '.join(w) if w else ''} ORDER BY window_to DESC, created_at DESC LIMIT ?",
            args + [int(limit)])]
        return dict(briefs=rows, count=len(rows))

    def brief(self, bid: str):
        r = self.con.execute('SELECT * FROM monitor_brief WHERE id=?', (bid,)).fetchone()
        if not r:
            raise KeyError(bid)
        d = dict(r)
        for k in ('points_json', 'next_json', 'validation_json'):
            try:
                d[k.replace('_json', '')] = json.loads(d.pop(k) or 'null')
            except Exception:
                d[k.replace('_json', '')] = None
        return d

    # ------------------------------------------------------------------ 统计 / 运行 / 上下文
    def stats(self):
        d = _overview(self.con, days=30)
        d['daily'] = [dict(r) for r in self.con.execute(
            'SELECT * FROM monitor_daily ORDER BY day DESC LIMIT 30')]
        d['crosswalk'] = {r['source']: r['c'] for r in self.con.execute(
            'SELECT source,COUNT(*) c FROM monitor_crosswalk GROUP BY source')}
        d['seed'] = dict(items=self.con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='seed'").fetchone()['c'],
                         causal=self.con.execute("SELECT COUNT(*) c FROM monitor_causal WHERE source='r4_seed'").fetchone()['c'],
                         briefs=self.con.execute("SELECT COUNT(*) c FROM monitor_brief WHERE source='r4_seed'").fetchone()['c'])
        d['runs'] = [dict(r) for r in self.con.execute(
            'SELECT id,kind,trigger,started_at,finished_at,status,stats_json,error FROM monitor_run ORDER BY started_at DESC LIMIT 10')]
        d['targets'] = {r['kind']: dict(n=r['n'], queried=r['q']) for r in self.con.execute(
            'SELECT kind,COUNT(*) n,SUM(CASE WHEN last_query_at IS NOT NULL THEN 1 ELSE 0 END) q FROM monitor_target GROUP BY kind')}
        return d

    def runs(self, limit=50):
        rows = [dict(r) for r in self.con.execute(
            'SELECT id,kind,trigger,started_at,finished_at,status,stats_json,error FROM monitor_run ORDER BY started_at DESC LIMIT ?',
            (min(int(limit), 200),))]
        for r in rows:
            try:
                r['stats'] = json.loads(r.pop('stats_json') or '{}')
            except Exception:
                r['stats'] = {}
        return dict(runs=rows, count=len(rows))

    def timeline(self, entity: str, days=30):
        cutoff = (date.today() - timedelta(days=int(days))).isoformat()
        w = """i.published_date>=? AND (EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='enterprise'
                 AND (l.target_id=? OR l.target_id IN (SELECT code FROM enterprise WHERE name LIKE ?)))
                 OR i.title LIKE ?)"""
        rows = [dict(r) for r in self.con.execute(
            f"""SELECT i.id,i.published_date,i.title,i.source,c.impact,c.category
                FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                WHERE {w} ORDER BY i.published_date DESC LIMIT 200""",
            (cutoff, entity, f'%{entity}%', f'%{entity}%'))]
        return dict(entity=entity, days=int(days), items=rows, count=len(rows))

    def context(self, chain=None, node=None, enterprise=None, days=14):
        out = dict(days=int(days))
        if chain:
            out['chain'] = self.chain(int(chain), window_days=days)
        if node:
            r = self.con.execute('SELECT * FROM industry_node WHERE code=?', (str(node),)).fetchone()
            out['node'] = dict(r) if r else None
            out['node_items'] = self.items(limit=30, node=node, fields='content')['items']
        if enterprise:
            r = self.con.execute('SELECT * FROM enterprise WHERE code=? OR name LIKE ? LIMIT 1',
                                 (str(enterprise), f'%{enterprise}%')).fetchone()
            if r:
                out['enterprise'] = dict(r)
                out['enterprise_items'] = self.items(limit=30, enterprise=r['code'], fields='content')['items']
        return out

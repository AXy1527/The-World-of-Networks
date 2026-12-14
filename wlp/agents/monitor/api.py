"""api.py —— /api/monitor/*（页面，Basic）与 /api/oag/v1/*（研究员，Bearer）。"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import unquote

from wlp.util import DB_PATH
from . import auth, config, crosswalk
from . import ask as ASK, assets as ASSETS, alignment as ALIGN, coverage as COV, evidence as EV, evolution as ONTO, hypothesis as HYP, ontology_evolution as ONTO2, ontology_agent as OAGENT, semantic as SEM, subscriptions as SUB
from .auth import AuthError, RateLimited
from .gateway import Gateway
from .query import MonitorReader


def _q1(q, key, default=None):
    v = (q or {}).get(key)
    if isinstance(v, list):
        return v[0] if v else default
    return v if v is not None else default


def _filters(q):
    return dict(q=_q1(q, 'q'), date_from=_q1(q, 'from'), date_to=_q1(q, 'to'),
                chain=_q1(q, 'chain'), board=_q1(q, 'board'), track=_q1(q, 'track'),
                category=_q1(q, 'category'), min_impact=_q1(q, 'min_impact'),
                source=_q1(q, 'source'), origin=_q1(q, 'origin'), node=_q1(q, 'node'),
                enterprise=_q1(q, 'enterprise'))


def _db(app):
    return getattr(getattr(app, 'p', None), 'db_path', DB_PATH)


def _envelope(data, count=None, cursor=None):
    return dict(data=data,
                meta=dict(as_of=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                          count=count if count is not None else (data.get('count') if isinstance(data, dict) else None),
                          next_cursor=cursor if cursor is not None else (data.get('next_cursor') if isinstance(data, dict) else None)),
                error=None)


def _reader(app):
    return MonitorReader(_db(app))


def _write_con(app):
    return auth.connect(_db(app))


def _oag(app, method, path, q, body, headers, basic_ok):
    con = auth.connect(_db(app))
    key = None
    r = None
    t0 = time.time()
    status = 200
    try:
        if not basic_ok:
            key = auth.verify(con, (headers or {}).get('Authorization'), 'read:oag')
        if method == 'POST' and path == '/api/oag/v1/ask':
            b = body or {}
            out = ASK.ask(con, Gateway(con), str(b.get('question') or ''), b.get('scope') or {},
                          key_id=(key or {}).get('id') if key else None, mode=str(b.get('mode') or 'answer'))
            return _envelope(out)
        r = _reader(app)
        try:
            if path == '/api/oag/v1/health':
                return _envelope(dict(ok=True, db=str(_db(app))))
            if path == '/api/oag/v1/openapi.json':
                return _envelope(_openapi())
            if path == '/api/oag/v1/stats':
                return _envelope(r.stats())
            if path == '/api/oag/v1/items':
                d = r.items(limit=_q1(q, 'limit', 20), cursor=_q1(q, 'cursor'), fields=_q1(q, 'fields'), **_filters(q))
                return _envelope(d, d.get('count'), d.get('next_cursor'))
            if (m := re.fullmatch(r'/api/oag/v1/items/(.+)', path)):
                return _envelope(r.item(unquote(m.group(1)), include_content=_q1(q, 'fields', '') == 'content'))
            if path == '/api/oag/v1/chains':
                return _envelope(r.chains(window_days=int(_q1(q, 'days', 30))))
            if (m := re.fullmatch(r'/api/oag/v1/chains/(\d+)/items', path)):
                d = r.items(limit=_q1(q, 'limit', 20), cursor=_q1(q, 'cursor'), chain=m.group(1), **_filters(q))
                return _envelope(d, d.get('count'), d.get('next_cursor'))
            if (m := re.fullmatch(r'/api/oag/v1/chains/(\d+)/daily', path)):
                return _envelope(r.chain_daily(int(m.group(1)), _q1(q, 'from'), _q1(q, 'to')))
            if (m := re.fullmatch(r'/api/oag/v1/chains/(\d+)', path)):
                return _envelope(r.chain(int(m.group(1)), window_days=int(_q1(q, 'days', 30))))
            if path == '/api/oag/v1/causal':
                return _envelope(r.causal(days=int(_q1(q, 'days', 30)), limit=int(_q1(q, 'limit', 20)),
                                          chain=_q1(q, 'chain')))
            if (m := re.fullmatch(r'/api/oag/v1/causal/(.+)', path)):
                return _envelope(r.causal_one(unquote(m.group(1))))
            if path == '/api/oag/v1/briefs':
                return _envelope(r.briefs(kind=_q1(q, 'kind'), limit=int(_q1(q, 'limit', 20))))
            if (m := re.fullmatch(r'/api/oag/v1/briefs/(.+)', path)):
                return _envelope(r.brief(unquote(m.group(1))))
            if path == '/api/oag/v1/runs':
                return _envelope(r.runs(limit=int(_q1(q, 'limit', 50))))
            if path == '/api/oag/v1/timeline':
                return _envelope(r.timeline(_q1(q, 'entity', ''), days=int(_q1(q, 'days', 30))))
            if path == '/api/oag/v1/context':
                return _envelope(r.context(chain=_q1(q, 'chain'), node=_q1(q, 'node'),
                                           enterprise=_q1(q, 'enterprise'), days=int(_q1(q, 'days', 14))))
            if path == '/api/oag/v1/crosswalk':
                rows = [dict(x) for x in con.execute(
                    'SELECT * FROM monitor_crosswalk LIMIT ?', (int(_q1(q, 'limit', 500)),))]
                return _envelope(dict(rows=rows, count=len(rows)))
            if path == '/api/oag/v1/semantic':
                return _envelope(SEM.context(con, chain=_q1(q, 'chain'), node=_q1(q, 'node'),
                                             enterprise=_q1(q, 'enterprise'), q=_q1(q, 'q')))
            if path == '/api/oag/v1/assets':
                return _envelope(ASSETS.list_assets(con, kind=_q1(q, 'kind'), q=_q1(q, 'q'),
                                                    limit=int(_q1(q, 'limit', 30)), offset=int(_q1(q, 'offset', 0))))
            if (m := re.fullmatch(r'/api/oag/v1/assets/(.+)', path)):
                return _envelope(ASSETS.asset(con, unquote(m.group(1))))
            if path == '/api/oag/v1/agent/runs':
                return _envelope(dict(rows=ASK.history(con, limit=int(_q1(q, 'limit', 20)))))
            if path == '/api/oag/v1/impact':
                return _envelope(ASSETS.impact(con))
            if path == '/api/oag/v1/coverage':
                return _envelope(dict(rows=COV.list_coverage(con, target_type=_q1(q, 'kind'), status=_q1(q, 'status'),
                                                              limit=int(_q1(q, 'limit', 200))),
                                      summary=COV.summary(con)))
            if path == '/api/oag/v1/evidence/conflicts':
                return _envelope(dict(rows=EV.conflicts(con, limit=int(_q1(q, 'limit', 50)))))
            if path == '/api/oag/v1/hypotheses':
                return _envelope(dict(rows=HYP.list_all(con, limit=int(_q1(q, 'limit', 50)))))
            if path == '/api/oag/v1/ontology/candidates':
                return _envelope(dict(rows=_ontology_rows(con, status=_q1(q, 'status', 'candidate'),
                                                          kind=_q1(q, 'kind'), limit=int(_q1(q, 'limit', 100))),
                                      summary=_ontology_summary(con)))
            if path == '/api/oag/v1/ontology/graph':
                return _envelope(OAGENT.graph(con, status=_q1(q, 'status', 'accepted'),
                                              limit=int(_q1(q, 'limit', 500))))
            if path == '/api/oag/v1/ontology/visual':
                return _envelope(OAGENT.visual_graph(con, status=_q1(q, 'status', 'all'),
                                                     max_chains=int(_q1(q, 'chains', 8)),
                                                     chain=_q1(q, 'chain')))
            if path == '/api/oag/v1/ontology/focus':
                return _envelope(OAGENT.focus_graph(con, _q1(q, 'pid')))
            if path == '/api/oag/v1/alignment':
                return _envelope(dict(rows=ALIGN.list_all(con, status=_q1(q, 'status'), chain=_q1(q, 'chain'),
                                                          limit=int(_q1(q, 'limit', 200))), summary=ALIGN.summary(con)))
            raise KeyError(path)
        finally:
            if r is not None:
                r.close()
    except KeyError:
        status = 404
        raise
    except RateLimited:
        status = 429
        raise
    except AuthError:
        status = 401
        raise
    except Exception:
        status = 500
        raise
    finally:
        try:
            auth.audit(con, key['id'] if key else None, path, '', status, int((time.time() - t0) * 1000))
        except Exception:
            pass
        con.close()


def _ontology_rows(con, status='candidate', kind=None, limit=100):
    rows = []
    fstatus = None if status in ('all', '') else status
    if not kind or kind == 'term':
        for x in ONTO.list_all(con, status=fstatus, limit=limit):
            rows.append(dict(x, term=x.get('term') or '', proposal_kind='term'))
    if kind != 'term':
        proposals = ONTO2.list_all(con, kind=kind, status=fstatus, limit=limit)
        ids = [e for x in proposals for e in (x.get('evidence') or [])[:6] if isinstance(e, str)]
        titles = {}
        if ids:
            marks = ','.join('?' * len(ids))
            for r in con.execute(f'SELECT id,title FROM monitor_item WHERE id IN ({marks})', ids):
                titles[r['id']] = r['title']
        for x in proposals:
            payload = x.get('payload') or {}
            ev = x.get('evidence') or []
            rows.append(dict(id=x['id'], term=x.get('title') or x.get('subject') or '',
                             kind=x.get('kind'), proposal_kind=x.get('kind'),
                             score=x.get('score') or 0,
                             evidence_count=len(ev),
                             examples=[titles.get(e, e) if isinstance(e, str) else (e.get('title') or e.get('id'))
                                       for e in ev[:3]],
                             suggested_parent=payload.get('suggested_node_name') or '',
                             suggested_target=payload.get('suggested_node') or '',
                             status=x.get('status'), note=x.get('note') or '', payload=payload))
    rows.sort(key=lambda x: -(x.get('score') or 0))
    return rows[:int(limit)]


def _ontology_summary(con):
    """五类候选按状态的完整计数，供页面 KPI 使用（不受 rows limit 影响）。"""
    kinds = {}
    for r in con.execute('SELECT kind,status,COUNT(*) n FROM monitor_ontology_proposal GROUP BY kind,status'):
        kinds.setdefault(r['kind'], {'candidate': 0, 'accepted': 0, 'rejected': 0})[r['status']] = r['n']
    terms = {'candidate': 0, 'accepted': 0, 'rejected': 0}
    for r in con.execute('SELECT status,COUNT(*) n FROM monitor_ontology_candidate GROUP BY status'):
        if r['status'] in terms:
            terms[r['status']] = r['n']
    kinds['term'] = terms
    for k in ('entity', 'relation', 'node', 'trend'):
        kinds.setdefault(k, {'candidate': 0, 'accepted': 0, 'rejected': 0})
    total = {s: sum(v.get(s, 0) for v in kinds.values()) for s in ('candidate', 'accepted', 'rejected')}
    total['all'] = sum(total.values())
    return dict(kinds=kinds, total=total)


def _openapi() -> dict:
    return dict(name='OAG Monitor API', version='v1',
                auth='Authorization: Bearer mo_...',
                endpoints=[
                    'GET /api/oag/v1/items?q=&from=&to=&chain=&board=&track=&category=&min_impact=&origin=&limit=&cursor=&fields=content',
                    'GET /api/oag/v1/items/{id}',
                    'GET /api/oag/v1/chains', 'GET /api/oag/v1/chains/{no}/items',
                    'GET /api/oag/v1/chains/{no}/daily',
                    'GET /api/oag/v1/causal', 'GET /api/oag/v1/causal/{id}',
                    'GET /api/oag/v1/briefs', 'GET /api/oag/v1/briefs/{id}',
                    'GET /api/oag/v1/timeline?entity=&days=',
                    'GET /api/oag/v1/context?chain=&node=&enterprise=&days=',
                    'GET /api/oag/v1/stats', 'GET /api/oag/v1/runs',
                    'GET /api/oag/v1/crosswalk',
                    'POST /api/oag/v1/ask {question, scope}',
                    'GET /api/oag/v1/semantic?chain=&node=&enterprise=&q=',
                    'GET /api/oag/v1/assets?kind=&q=&limit=&offset=',
                    'GET /api/oag/v1/assets/{id}',
                    'GET /api/oag/v1/agent/runs?limit=',
                    'GET /api/oag/v1/impact',
                    'GET /api/oag/v1/coverage?kind=&status=',
                    'GET /api/oag/v1/evidence/conflicts',
                    'GET /api/oag/v1/hypotheses',
                    'GET /api/oag/v1/ontology/candidates?kind=&status=',
                    'GET /api/oag/v1/ontology/graph?status=accepted|proposed|all',
                    'GET /api/oag/v1/ontology/visual?status=all&chains=8',
                    'GET /api/oag/v1/ontology/focus?pid=',
                    'GET /api/oag/v1/alignment?status=&chain=',
                ],
                mcp_tools=['search_industry_dynamics', 'get_industry_dynamic', 'list_industry_chains',
                           'get_industry_chain_dynamics', 'get_industry_chain_daily', 'list_causal_chains',
                           'get_causal_chain', 'list_industry_briefs', 'get_industry_brief',
                           'get_monitor_stats', 'get_platform_chain', 'get_platform_node',
                           'ask_industry_situation', 'get_semantic_context', 'get_industry_asset',
                           'get_situation_coverage', 'list_causal_hypotheses', 'list_ontology_candidates',
                           'list_route_alignment'])


def _monitor(app, method, path, q, body):
    r = _reader(app)
    try:
        if method == 'GET':
            if path == '/api/monitor/overview':
                return r.stats()
            if path == '/api/monitor/items':
                return r.items(limit=_q1(q, 'limit', 50), cursor=_q1(q, 'cursor'), fields=_q1(q, 'fields'), **_filters(q))
            if (m := re.fullmatch(r'/api/monitor/items/(.+)', path)):
                return r.item(unquote(m.group(1)))
            if path == '/api/monitor/chains':
                return r.chains(window_days=int(_q1(q, 'days', 30)))
            if (m := re.fullmatch(r'/api/monitor/chains/(\d+)/daily', path)):
                return r.chain_daily(int(m.group(1)), _q1(q, 'from'), _q1(q, 'to'))
            if (m := re.fullmatch(r'/api/monitor/chains/(\d+)', path)):
                return r.chain(int(m.group(1)), window_days=int(_q1(q, 'days', 30)))
            if path == '/api/monitor/causal':
                return r.causal(days=int(_q1(q, 'days', 30)), limit=int(_q1(q, 'limit', 20)), chain=_q1(q, 'chain'))
            if (m := re.fullmatch(r'/api/monitor/causal/(.+)', path)):
                return r.causal_one(unquote(m.group(1)))
            if path == '/api/monitor/briefs':
                return r.briefs(kind=_q1(q, 'kind'), limit=int(_q1(q, 'limit', 20)))
            if (m := re.fullmatch(r'/api/monitor/briefs/(.+)', path)):
                return r.brief(unquote(m.group(1)))
            if path == '/api/monitor/runs':
                return r.runs(limit=int(_q1(q, 'limit', 50)))
            if path == '/api/monitor/targets':
                rows = [dict(x) for x in r.con.execute(
                    """SELECT kind,COUNT(*) n,SUM(CASE WHEN last_query_at IS NOT NULL THEN 1 ELSE 0 END) queried,
                              SUM(CASE WHEN enabled=1 THEN 1 ELSE 0 END) enabled, MAX(last_query_at) last
                       FROM monitor_target GROUP BY kind ORDER BY kind""")]
                return dict(kinds=rows)
            if path == '/api/monitor/crosswalk':
                rows = [dict(x) for x in r.con.execute(
                    'SELECT * FROM monitor_crosswalk WHERE (? IS NULL OR source=?) ORDER BY source,source_id LIMIT ?',
                    (_q1(q, 'source'), _q1(q, 'source'), int(_q1(q, 'limit', 500))))]
                return dict(rows=rows, count=len(rows))
            if path == '/api/monitor/semantic':
                con = _write_con(app)
                try:
                    return SEM.context(con, chain=_q1(q, 'chain'), node=_q1(q, 'node'),
                                       enterprise=_q1(q, 'enterprise'), q=_q1(q, 'q'))
                finally:
                    con.close()
            if path == '/api/monitor/assets':
                con = _write_con(app)
                try:
                    return ASSETS.list_assets(con, kind=_q1(q, 'kind'), q=_q1(q, 'q'),
                                              limit=int(_q1(q, 'limit', 30)), offset=int(_q1(q, 'offset', 0)))
                finally:
                    con.close()
            if (m := re.fullmatch(r'/api/monitor/assets/(.+)', path)):
                con = _write_con(app)
                try:
                    return ASSETS.asset(con, unquote(m.group(1)))
                finally:
                    con.close()
            if path == '/api/monitor/assistant/runs':
                con = _write_con(app)
                try:
                    return dict(rows=ASK.history(con, limit=int(_q1(q, 'limit', 20))))
                finally:
                    con.close()
            if path == '/api/monitor/impact':
                con = _write_con(app)
                try:
                    return ASSETS.impact(con)
                finally:
                    con.close()
            if path == '/api/monitor/coverage':
                con = _write_con(app)
                try:
                    rows = COV.list_coverage(con, target_type=_q1(q, 'kind'), status=_q1(q, 'status'),
                                             limit=int(_q1(q, 'limit', 200)))
                    return dict(rows=rows, count=len(rows), summary=COV.summary(con))
                finally:
                    con.close()
            if path == '/api/monitor/evidence/clusters':
                con = _write_con(app)
                try:
                    rows = EV.clusters(con, limit=int(_q1(q, 'limit', 50)))
                    return dict(rows=rows, count=len(rows))
                finally:
                    con.close()
            if path == '/api/monitor/evidence/conflicts':
                con = _write_con(app)
                try:
                    rows = EV.conflicts(con, limit=int(_q1(q, 'limit', 50)))
                    return dict(rows=rows, count=len(rows))
                finally:
                    con.close()
            if path == '/api/monitor/hypotheses':
                con = _write_con(app)
                try:
                    rows = HYP.list_all(con, limit=int(_q1(q, 'limit', 50)))
                    return dict(rows=rows, count=len(rows))
                finally:
                    con.close()
            if (m := re.fullmatch(r'/api/monitor/hypotheses/([^/]+)', path)):
                con = _write_con(app)
                try:
                    return HYP.detail(con, m.group(1))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/candidates':
                con = _write_con(app)
                try:
                    rows = _ontology_rows(con, status=_q1(q, 'status', 'candidate'),
                                          kind=_q1(q, 'kind'), limit=int(_q1(q, 'limit', 100)))
                    return dict(rows=rows, count=len(rows), summary=_ontology_summary(con))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/graph':
                con = _write_con(app)
                try:
                    return OAGENT.graph(con, status=_q1(q, 'status', 'accepted'),
                                        limit=int(_q1(q, 'limit', 500)))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/visual':
                con = _write_con(app)
                try:
                    return OAGENT.visual_graph(con, status=_q1(q, 'status', 'all'),
                                               max_chains=int(_q1(q, 'chains', 8)),
                                               chain=_q1(q, 'chain'))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/focus':
                con = _write_con(app)
                try:
                    return OAGENT.focus_graph(con, _q1(q, 'pid'))
                finally:
                    con.close()
            if path == '/api/monitor/alignment':
                con = _write_con(app)
                try:
                    rows = ALIGN.list_all(con, status=_q1(q, 'status'), chain=_q1(q, 'chain'),
                                          limit=int(_q1(q, 'limit', 200)))
                    return dict(rows=rows, count=len(rows), summary=ALIGN.summary(con))
                finally:
                    con.close()
            if path == '/api/monitor/subscriptions':
                con = _write_con(app)
                try:
                    return dict(rows=SUB.list_all(con), count=len(SUB.list_all(con)))
                finally:
                    con.close()
            if path == '/api/monitor/alerts':
                con = _write_con(app)
                try:
                    rows = SUB.alerts(con, limit=int(_q1(q, 'limit', 50)), unread=_q1(q, 'unread') == '1')
                    return dict(rows=rows, count=len(rows))
                finally:
                    con.close()
        if method == 'POST':
            if path == '/api/monitor/run':
                from . import scheduler
                return scheduler.trigger(mode=str((body or {}).get('mode') or 'daily'),
                                         budget=(int(body['budget']) if (body or {}).get('budget') else None),
                                         kind='collect', trigger_name='manual')
            if path == '/api/monitor/synth':
                from . import scheduler
                return scheduler.trigger(kind=str((body or {}).get('kind') or 'synth'), trigger_name='manual')
            if path == '/api/monitor/keys':
                con = auth.connect(_db(app))
                try:
                    k, raw = auth.create_key(con, str((body or {}).get('name') or 'researcher'),
                                             str((body or {}).get('scopes') or 'read:oag'))
                finally:
                    con.close()
                return dict(key=k, raw=raw, note='raw 只显示一次')
            if (m := re.fullmatch(r'/api/monitor/keys/([^/]+)/revoke', path)):
                con = auth.connect(_db(app))
                try:
                    ok = auth.revoke(con, m.group(1))
                finally:
                    con.close()
                return dict(revoked=bool(ok))
            if path == '/api/monitor/crosswalk/decide':
                b = body or {}
                con = auth.connect(_db(app))
                try:
                    con.execute("""UPDATE monitor_crosswalk SET status=? WHERE source=? AND source_id=? AND target=? AND target_id=?""",
                                (str(b.get('status') or 'confirmed'), b.get('source'), b.get('source_id'),
                                 b.get('target') or 'chain', str(b.get('target_id'))))
                    con.commit()
                finally:
                    con.close()
                return dict(ok=True)
            if path == '/api/monitor/crosswalk/rebuild':
                con = auth.connect(_db(app))
                try:
                    return crosswalk.build(con)
                finally:
                    con.close()
            if path == '/api/monitor/ask':
                b = body or {}
                con = _write_con(app)
                try:
                    return ASK.ask(con, Gateway(con), str(b.get('question') or ''), b.get('scope') or {},
                                   mode=str(b.get('mode') or 'answer'))
                finally:
                    con.close()
            if path == '/api/monitor/assets/rebuild':
                con = _write_con(app)
                try:
                    s = SEM.build(con)
                    a = ASSETS.build(con)
                    return dict(semantic=s, assets=a)
                finally:
                    con.close()
            if path == '/api/monitor/briefs/generate':
                b = body or {}
                con = _write_con(app)
                try:
                    from .synth import brief_for_scope
                    return brief_for_scope(con, Gateway(con), str(b.get('scope_type') or 'chain'),
                                           str(b.get('scope_id') or ''), days=int(b.get('days') or 7))
                finally:
                    con.close()
            if path == '/api/monitor/subscriptions':
                b = body or {}
                con = _write_con(app)
                try:
                    return SUB.create(con, owner=str(b.get('owner') or 'researcher'),
                                      scope_type=str(b.get('scope_type') or 'chain'),
                                      scope_id=b.get('scope_id'), keyword=str(b.get('keyword') or ''),
                                      min_impact=int(b.get('min_impact') or 8),
                                      frequency=str(b.get('frequency') or 'daily'),
                                      channel=str(b.get('channel') or 'page'))
                finally:
                    con.close()
            if (m := re.fullmatch(r'/api/monitor/subscriptions/([^/]+)/delete', path)):
                con = _write_con(app)
                try:
                    return dict(deleted=SUB.remove(con, m.group(1)))
                finally:
                    con.close()
            if path == '/api/monitor/subscriptions/check':
                con = _write_con(app)
                try:
                    return SUB.check(con)
                finally:
                    con.close()
            if (m := re.fullmatch(r'/api/monitor/alerts/([^/]+)/read', path)):
                con = _write_con(app)
                try:
                    return dict(read=SUB.mark_read(con, m.group(1)))
                finally:
                    con.close()
            if path == '/api/monitor/coverage/rebuild':
                con = _write_con(app)
                try:
                    return COV.build(con)
                finally:
                    con.close()
            if path == '/api/monitor/evidence/rebuild':
                con = _write_con(app)
                try:
                    return EV.build(con)
                finally:
                    con.close()
            if path == '/api/monitor/hypotheses/build':
                con = _write_con(app)
                try:
                    return HYP.build(con, Gateway(con))
                finally:
                    con.close()
            if path == '/api/monitor/hypotheses/check':
                con = _write_con(app)
                try:
                    return HYP.check(con, Gateway(con), hid=(body or {}).get('id'))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/candidates/build':
                con = _write_con(app)
                try:
                    return dict(terms=ONTO.build(con), proposals=ONTO2.build(con))
                finally:
                    con.close()
            if path == '/api/monitor/ontology/agent/build':
                con = _write_con(app)
                try:
                    b = body or {}
                    return OAGENT.run(con, Gateway(con), max_nodes=b.get('max_nodes'),
                                      max_relations=b.get('max_relations'),
                                      max_entities=b.get('max_entities'),
                                      auto_accept=b.get('auto_accept'), force=bool(b.get('force')))
                finally:
                    con.close()
            if path == '/api/monitor/alignment/rebuild':
                con = _write_con(app)
                try:
                    return ALIGN.build(con)
                finally:
                    con.close()
            if (m := re.fullmatch(r'/api/monitor/ontology/candidates/([^/]+)/decide', path)):
                con = _write_con(app)
                try:
                    b = body or {}
                    pid = m.group(1)
                    if pid.startswith('OT-'):
                        return ONTO.decide(con, pid, str(b.get('status') or 'accepted'), str(b.get('note') or ''))
                    return ONTO2.decide(con, pid, str(b.get('status') or 'accepted'), str(b.get('note') or ''))
                finally:
                    con.close()
        raise KeyError(path)
    finally:
        r.close()


def handle(app, method, path, q, body, headers=None, basic_ok=False):
    if path.startswith('/api/oag/v1/'):
        return _oag(app, method, path, q, body, headers or {}, basic_ok)
    return _monitor(app, method, path, q, body)

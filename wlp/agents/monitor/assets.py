"""assets.py —— 情境资产层：动态 / 链 / 事件 / 简报，以及轻量向量索引。

资产不替代原始表：它是面向 Agent 的统一读模型。动态资产的 payload 保留
原始 item/classification/link 的引用；链/事件/简报资产是聚合视图。
向量使用哈希词袋 + 余弦，零外部依赖；后续可替换为模型 embedding。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
from collections import defaultdict
from datetime import datetime, timezone

from wlp.util import digest


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _text(*parts) -> str:
    return re.sub(r'\s+', ' ', ' '.join(str(x or '') for x in parts)).strip()


def _tokens(text: str) -> list[str]:
    s = re.sub(r'\s+', ' ', str(text or ''))[:8000]
    out = []
    for run in re.findall(r'[一-鿿]{2,}', s):
        out += [run[i:i + 2] for i in range(max(1, len(run) - 1))]
    out += re.findall(r'[A-Za-z][A-Za-z0-9._-]{1,}', s.lower())
    return out


def embed_text(text: str, dim: int = 256) -> tuple[bytes, float]:
    vec = [0.0] * dim
    for tok in _tokens(text):
        h = int.from_bytes(hashlib.md5(tok.encode()).digest()[:4], 'big')
        idx = h % dim
        vec[idx] += 1.0 if (h >> 31) & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return struct.pack(f'<{dim}f', *[x / norm for x in vec]), norm


def embed_assets(con, model='hash256', dim=256, force=False) -> int:
    if force:
        con.execute('DELETE FROM monitor_embedding WHERE model=?', (model,))
    rows = con.execute('SELECT id,text FROM monitor_asset').fetchall()
    n = 0
    for r in rows:
        if not force and con.execute('SELECT 1 FROM monitor_embedding WHERE asset_id=? AND model=?', (r['id'], model)).fetchone():
            continue
        blob, norm = embed_text(r['text'] or '', dim)
        con.execute('INSERT OR REPLACE INTO monitor_embedding(asset_id,model,dim,vector,norm,created_at) VALUES(?,?,?,?,?,?)',
                    (r['id'], model, dim, blob, norm, _now()))
        n += 1
    con.commit()
    return n


def search_assets(con, q: str, kind=None, limit=12, model='hash256', dim=256) -> list[dict]:
    qv, _ = embed_text(q or '', dim)
    qvals = struct.unpack(f'<{dim}f', qv)
    rows = con.execute('''SELECT e.asset_id,e.vector,a.kind,a.ref,a.title,a.summary,a.valid_from
                          FROM monitor_embedding e JOIN monitor_asset a ON a.id=e.asset_id
                          WHERE e.model=?''', (model,)).fetchall()
    scored = []
    for r in rows:
        if kind and r['kind'] != kind:
            continue
        vals = struct.unpack(f'<{dim}f', r['vector'])
        score = sum(a * b for a, b in zip(qvals, vals))
        if score > 0:
            scored.append(dict(id=r['asset_id'], kind=r['kind'], ref=r['ref'], title=r['title'],
                               summary=r['summary'], valid_from=r['valid_from'], score=round(score, 4)))
    scored.sort(key=lambda x: -x['score'])
    return scored[:limit]


def build(con, kinds=('dynamic', 'chain', 'event', 'brief'), embed=True) -> dict:
    con.execute('DELETE FROM monitor_asset_link')
    con.execute('DELETE FROM monitor_asset')
    counts = defaultdict(int)
    now = _now()

    if 'dynamic' in kinds:
        links = defaultdict(list)
        for l in con.execute('SELECT * FROM monitor_link ORDER BY rank_no'):
            links[l['item_id']].append(dict(l))
        rows = con.execute('''SELECT i.*,c.category,c.impact,c.summary,c.industry_impact,c.zhejiang_impact,
                                     c.primary_chain_no,c.method,c.confidence
                              FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id''').fetchall()
        for r in rows:
            ls = links.get(r['id'], [])
            chains = [dict(target_type=x['target_type'], target_id=x['target_id'], score=x['score'], method=x['method'])
                      for x in ls]
            payload = dict(item=dict(id=r['id'], title=r['title'], url=r['url'], source=r['source'],
                                     published_date=r['published_date'], origin=r['origin'],
                                     excerpt=r['excerpt'], provider=r['provider']),
                           classification=dict(category=r['category'], impact=r['impact'], summary=r['summary'],
                                               industry_impact=r['industry_impact'], zhejiang_impact=r['zhejiang_impact'],
                                               method=r['method'], confidence=r['confidence'],
                                               primary_chain_no=r['primary_chain_no']),
                           links=chains)
            aid = 'DA-' + r['id']
            con.execute('''INSERT OR REPLACE INTO monitor_asset(id,kind,ref,title,summary,text,payload,provenance,
                             confidence,valid_from,valid_to,version,status,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (aid, 'dynamic', r['id'], r['title'], r['summary'] or r['excerpt'] or '',
                         _text(r['title'], r['summary'], r['excerpt'], (r['content'] or '')[:1200]),
                         json.dumps(payload, ensure_ascii=False),
                         json.dumps(dict(origin=r['origin'], provider=r['provider'], url=r['url'],
                                         source=r['source'], seed_ref=r['seed_ref']), ensure_ascii=False),
                         float(r['confidence'] or 0.5), r['published_date'], None, 'asset_v1',
                         'S' if r['origin'] == 'seed' else ('I' if r['method'] in ('llm', 'rule') else 'U'), now))
            for x in ls:
                con.execute('INSERT OR REPLACE INTO monitor_asset_link(asset_id,target_type,target_id,relation,weight) VALUES(?,?,?,?,?)',
                            (aid, x['target_type'], x['target_id'], 'mentions', float(x['score'] or 0)))
            counts['dynamic'] += 1

    if 'chain' in kinds:
        for r in con.execute('SELECT no,name,board,track,tier,score,target FROM roadmap_chain ORDER BY no'):
            nodes = [dict(x) for x in con.execute(
                'SELECT key,name,short,category,rating FROM chain_node WHERE chain_no=? ORDER BY idx', (r['no'],))]
            stat = con.execute('''SELECT COUNT(DISTINCT l.item_id) n FROM monitor_link l
                                  JOIN monitor_item i ON i.id=l.item_id
                                  WHERE l.target_type='chain' AND l.target_id=?''', (str(r['no']),)).fetchone()
            top = [dict(x) for x in con.execute('''SELECT i.id,i.title,i.published_date,c.impact
                          FROM monitor_link l JOIN monitor_item i ON i.id=l.item_id
                          LEFT JOIN monitor_classification c ON c.item_id=i.id
                          WHERE l.target_type='chain' AND l.target_id=?
                          ORDER BY COALESCE(c.impact,0) DESC, i.published_date DESC LIMIT 8''', (str(r['no']),))]
            aid = f'CA-{r["no"]}'
            payload = dict(chain=dict(r), nodes=nodes, item_count=stat['n'], top_items=top)
            text = _text(r['name'], r['track'], r['board'], ' '.join(x['short'] or x['name'] for x in nodes[:40]),
                         ' '.join(x['title'] for x in top[:4]))
            con.execute('''INSERT OR REPLACE INTO monitor_asset(id,kind,ref,title,summary,text,payload,provenance,
                             confidence,valid_from,valid_to,version,status,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (aid, 'chain', str(r['no']), r['name'], f"{r['board']} · {r['track']} · 动态 {stat['n']} 条",
                         text, json.dumps(payload, ensure_ascii=False), json.dumps(dict(source='roadmap_chain'), ensure_ascii=False),
                         1.0, None, None, 'asset_v1', 'active', now))
            for x in nodes:
                con.execute('INSERT OR REPLACE INTO monitor_asset_link(asset_id,target_type,target_id,relation,weight) VALUES(?,?,?,?,?)',
                            (aid, 'chain_node', x['key'], 'has_node', 1))
            counts['chain'] += 1

    if 'event' in kinds:
        for r in con.execute('SELECT * FROM event ORDER BY admitted_at, id'):
            cs = [dict(x) for x in con.execute('SELECT * FROM event_concern WHERE event_id=? ORDER BY ord', (r['id'],))]
            aid = 'EA-' + r['id']
            payload = dict(event=dict(r), concerns=cs)
            text = _text(r['title'], r['subject'], r['object'], r['evidence'], ' '.join(x['name'] for x in cs[:20]))
            con.execute('''INSERT OR REPLACE INTO monitor_asset(id,kind,ref,title,summary,text,payload,provenance,
                             confidence,valid_from,valid_to,version,status,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (aid, 'event', r['id'], r['title'], f"{r['type']} · {r['reported_at'] or ''}",
                         text, json.dumps(payload, ensure_ascii=False),
                         json.dumps(dict(source=r['source_key'], record_id=r['record_id'], admission=r['admission']), ensure_ascii=False),
                         0.8, r['reported_at'], None, 'asset_v1', r['knowledge_status'] or 'I', now))
            for c in cs:
                con.execute('INSERT OR REPLACE INTO monitor_asset_link(asset_id,target_type,target_id,relation,weight) VALUES(?,?,?,?,?)',
                            (aid, c['target_type'], c['target'].split(':', 1)[-1], c['role'] or 'concerns', 1))
            counts['event'] += 1

    if 'brief' in kinds:
        for r in con.execute('SELECT * FROM monitor_brief ORDER BY created_at'):
            try:
                points = json.loads(r['points_json'] or '{}')
            except Exception:
                points = {}
            aid = 'BA-' + r['id']
            text = _text(r['title'], points.get('lead') if isinstance(points, dict) else '',
                         ' '.join(x.get('text', '') for x in (points.get('sections') or []) if isinstance(x, dict)))
            con.execute('''INSERT OR REPLACE INTO monitor_asset(id,kind,ref,title,summary,text,payload,provenance,
                             confidence,valid_from,valid_to,version,status,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                        (aid, 'brief', r['id'], r['title'], f"{r['kind']} · {r['scope_type']} {r['scope_id'] or ''}",
                         text, json.dumps(dict(brief=dict(r), points=points), ensure_ascii=False),
                         json.dumps(dict(source=r['source'], model=r['model'], prompt_version=r['prompt_version']), ensure_ascii=False),
                         0.8, r['window_from'], r['window_to'], 'asset_v1', r['source'] if r['source'] != 'r4_seed' else 'S', now))
            counts['brief'] += 1

    con.commit()
    embedded = embed_assets(con, force=True) if embed else 0
    return dict(counts=dict(counts), total=sum(counts.values()), embedded=embedded,
                digest=digest({'counts': dict(counts), 'at': now}))


def asset(con, aid: str) -> dict:
    r = con.execute('SELECT * FROM monitor_asset WHERE id=?', (aid,)).fetchone()
    if not r:
        raise KeyError(aid)
    d = dict(r)
    for k in ('payload', 'provenance'):
        try:
            d[k] = json.loads(d[k] or '{}')
        except Exception:
            d[k] = {}
    d['links'] = [dict(x) for x in con.execute('SELECT * FROM monitor_asset_link WHERE asset_id=?', (aid,))]
    return d


def list_assets(con, kind=None, q=None, limit=30, offset=0) -> dict:
    w, args = [], []
    if kind:
        w.append('kind=?'); args.append(kind)
    if q:
        w.append('(title LIKE ? OR summary LIKE ? OR text LIKE ?)'); args += [f'%{q}%'] * 3
    where = 'WHERE ' + ' AND '.join(w) if w else ''
    rows = [dict(r) for r in con.execute(f'SELECT * FROM monitor_asset {where} ORDER BY created_at DESC LIMIT ? OFFSET ?',
                                         args + [int(limit), int(offset)])]
    total = con.execute(f'SELECT COUNT(*) c FROM monitor_asset {where}', args).fetchone()['c']
    return dict(rows=rows, count=len(rows), total=total)


def impact(con) -> dict:
    q = lambda sql, a=(): con.execute(sql, a).fetchone()['c']
    by_kind = {r['kind']: r['c'] for r in con.execute('SELECT kind,COUNT(*) c FROM monitor_asset GROUP BY kind')}
    usage = [dict(r) for r in con.execute('SELECT * FROM monitor_llm_usage ORDER BY day DESC LIMIT 30')]
    runs = q('SELECT COUNT(*) c FROM monitor_agent_run')
    cites = q("SELECT COUNT(*) c FROM monitor_agent_run WHERE citations_json IS NOT NULL AND citations_json NOT IN ('','[]')")
    return dict(
        assets=dict(total=sum(by_kind.values()), by_kind=by_kind,
                    embeddings=q('SELECT COUNT(*) c FROM monitor_embedding')),
        semantic=dict(terms=q('SELECT COUNT(*) c FROM monitor_semantic_term'),
                      metrics=q('SELECT COUNT(*) c FROM monitor_semantic_metric')),
        agent=dict(runs=runs, citation_runs=cites,
                   citation_rate=round(cites / runs, 3) if runs else 0,
                   tokens=q('SELECT COALESCE(SUM(tokens),0) c FROM monitor_agent_run'),
                   cost=round(q('SELECT COALESCE(SUM(cost),0) c FROM monitor_agent_run'), 4)),
        briefs=dict(total=q('SELECT COUNT(*) c FROM monitor_brief'),
                    platform=q("SELECT COUNT(*) c FROM monitor_brief WHERE source='platform'"),
                    charts=q("SELECT COUNT(*) c FROM monitor_brief WHERE points_json LIKE '%charts%'")),
        subscriptions=dict(total=q('SELECT COUNT(*) c FROM monitor_subscription WHERE active=1'),
                           alerts=q('SELECT COUNT(*) c FROM monitor_alert WHERE read_at IS NULL')),
        usage=usage,
        coverage=dict(chains=q('SELECT COUNT(DISTINCT target_id) c FROM monitor_link WHERE target_type="chain"'),
                      nodes=q('SELECT COUNT(DISTINCT target_id) c FROM monitor_link WHERE target_type="chain_node"'),
                      enterprises=q('SELECT COUNT(DISTINCT target_id) c FROM monitor_link WHERE target_type="enterprise"')),
        cognition=dict(
            coverage_total=q('SELECT COUNT(*) c FROM monitor_coverage'),
            blind=q("SELECT COUNT(*) c FROM monitor_coverage WHERE status='unmonitored'"),
            thin=q("SELECT COUNT(*) c FROM monitor_coverage WHERE status='thin'"),
            conflicts=q('SELECT COUNT(*) c FROM monitor_conflict'),
            hypotheses=q('SELECT COUNT(*) c FROM monitor_hypothesis'),
            active_hypotheses=q("SELECT COUNT(*) c FROM monitor_hypothesis WHERE status='active'"),
            ontology_candidates=q("SELECT COUNT(*) c FROM monitor_ontology_candidate WHERE status='candidate'"),
            ontology_proposals=q("SELECT COUNT(*) c FROM monitor_ontology_proposal WHERE status='candidate'"),
            alignment_active=q("SELECT COUNT(*) c FROM monitor_project_alignment WHERE status='active'"),
            alignment_no_news=q("SELECT COUNT(*) c FROM monitor_project_alignment WHERE status='no_news'"),
        ),
    )

"""seed.py —— 导入老师报告的 335 条动态、8 条因果链、10 篇简报（origin=seed）。

种子只用于首屏演示、口径对照与分类评测；不进入自动因果合成，不当作已核验事实。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from wlp.util import DATA, digest, sha16_bytes
from . import crosswalk
from .search import simhash, title_norm

SEED = DATA / 'seeds'


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _load(name: str) -> dict:
    return json.loads((SEED / name).read_text(encoding='utf-8'))


def _put_item(con, item: dict) -> tuple[int, int]:
    iid = item['id']
    body = item.get('body') or ''
    sh, b0, b1, b2, b3 = simhash(body or item.get('title') or '')
    con.execute("""INSERT OR REPLACE INTO monitor_item(id,title,title_norm,url,canonical_url,source,source_domain,
                     published_at,published_date,date_estimated,first_seen_at,excerpt,content,content_sha,
                     simhash,simhash_b0,simhash_b1,simhash_b2,simhash_b3,origin,provider,content_source,lang,
                     seed_ref,duplicate_of,duplicate_count,content_version,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, (item.get('title') or '')[:300], title_norm(item.get('title') or ''), '', None,
                 item.get('sources') or '老师报告', 'r4_report', (item.get('date') or '') + 'T00:00:00',
                 item.get('date') or '', 0, _now(), body[:600], body[:6000], sha16_bytes(body.encode()),
                 sh, b0, b1, b2, b3, 'seed', 'r4_report', 'report', 'zh', iid, None, 0, 1, _now()))
    chains, best = [], {}
    for name in item.get('chains') or []:
        no, score = crosswalk.map_name(con, name, item.get('board'))
        chains.append(dict(name=name, chain_no=no, score=score))
        if no is not None:
            best[no] = max(best.get(no, 0.0), score)
    mapped = sorted(best.items(), key=lambda x: -x[1])
    con.execute("DELETE FROM monitor_link WHERE item_id=?", (iid,))
    for i, (no, score) in enumerate(mapped):
        con.execute("""INSERT INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,evidence_json,model,version)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                    (iid, 'chain', str(no), score, 'seed', i, '[]', 'r4_report', 'r4_seed'))
    primary = mapped[0][0] if mapped else None
    con.execute("""INSERT INTO monitor_classification(item_id,version,content_sha,primary_chain_no,chains_json,
                     category,impact,summary,industry_impact,zhejiang_impact,entities_json,quotes_json,
                     method,model,confidence,dropped_json,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(item_id) DO UPDATE SET primary_chain_no=excluded.primary_chain_no,
                     chains_json=excluded.chains_json, category=excluded.category, impact=excluded.impact,
                     summary=excluded.summary, industry_impact=excluded.industry_impact,
                     zhejiang_impact=excluded.zhejiang_impact, method=excluded.method,
                     model=excluded.model, confidence=excluded.confidence, created_at=excluded.created_at""",
                (iid, 'r4_seed', sha16_bytes(body.encode()), primary, json.dumps(chains, ensure_ascii=False),
                 item.get('category'), item.get('impact'), (body or item.get('title') or '')[:180],
                 item.get('industry_impact') or '', item.get('zhejiang_impact') or '',
                 '{}', '[]', 'seed', 'r4_report', 1.0, '[]', _now()))
    for field, value in (('board', item.get('board')), ('category', item.get('category')),
                         ('impact', item.get('impact')), ('chains', item.get('chains')),
                         ('date', item.get('date'))):
        con.execute('INSERT OR REPLACE INTO monitor_eval_label(seed_ref,field,value) VALUES(?,?,?)',
                    (iid, field, json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value))
    return len(mapped), 1 if mapped else 0


def import_r4(con) -> dict:
    d = _load('r4_dynamics.json')
    mapped = 0
    for item in d.get('items') or []:
        m, _ = _put_item(con, item)
        mapped += m
    dates = [x.get('date') for x in d.get('items') or [] if x.get('date')]
    wf, wt = (min(dates), max(dates)) if dates else ('', '')

    c = _load('r4_causal.json')
    for ch in c.get('chains') or []:
        doc = dict(id=f"R4-{ch['id']}", title=ch.get('title'), window_from=wf, window_to=wt,
                   thesis=ch.get('thesis'), steps=ch.get('steps') or [], confidence=None,
                   evidence_kind='narrative', status='seed', method='report', model='r4_report',
                   prompt_version='r4_seed', source='r4_seed')
        con.execute("""INSERT OR REPLACE INTO monitor_causal(id,title,window_from,window_to,thesis,steps_json,
                         confidence,evidence_kind,status,method,model,prompt_version,source,digest,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (doc['id'], doc['title'], wf, wt, doc['thesis'], json.dumps(doc['steps'], ensure_ascii=False),
                     None, 'narrative', 'seed', 'report', 'r4_report', 'r4_seed', 'r4_seed', digest(doc), _now()))

    b = _load('r4_briefs.json')
    for br in b.get('briefs') or []:
        doc = dict(id=f"R4-{br['id']}", kind='seed', scope_type='teacher', scope_id=br.get('num'),
                   window_from=wf, window_to=wt, title=br.get('title'),
                   points=dict(lead=br.get('lead'), tag=br.get('tag'), events=br.get('events'),
                               sections=br.get('sections'), chart_svg=br.get('chart_svg')), source='r4_seed')
        refs = sorted({r for e in br.get('events') or [] for r in e.get('refs') or []})
        con.execute("""INSERT OR REPLACE INTO monitor_brief(id,kind,scope_type,scope_id,window_from,window_to,
                         title,points_json,next_json,caveat,model,prompt_version,source,validation_json,digest,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (doc['id'], 'seed', 'teacher', str(br.get('num')), wf, wt, br.get('title'),
                     json.dumps(doc['points'], ensure_ascii=False), '[]',
                     '老师报告原文；引用标签为报告内部编号，未逐条映射到动态库', 'r4_report', 'r4_seed',
                     'r4_seed', json.dumps(dict(raw_refs=refs, verified=False), ensure_ascii=False),
                     digest(doc), _now()))
    con.commit()
    from .stats import refresh_daily
    refresh_daily(con, since=wf, until=wt)
    return dict(items=len(d.get('items') or []), mapped_chain_links=mapped, causal=len(c.get('chains') or []),
                briefs=len(b.get('briefs') or []), window=[wf, wt])


def import_all(con) -> dict:
    cw = crosswalk.build(con)
    res = import_r4(con)
    res['crosswalk'] = cw
    return res


def seed_stats(con) -> dict:
    return dict(seed_items=con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='seed'").fetchone()['c'],
                causal=con.execute("SELECT COUNT(*) c FROM monitor_causal WHERE source='r4_seed'").fetchone()['c'],
                briefs=con.execute("SELECT COUNT(*) c FROM monitor_brief WHERE source='r4_seed'").fetchone()['c'],
                crosswalk=crosswalk.crosswalk_stats(con))

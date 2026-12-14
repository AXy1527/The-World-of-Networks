"""collect.py —— 查询计划、检索、过滤、去重、入库。

设计要点：
- 配额 300/天：链/赛道/宏观固定，L3/链节点/企业/英文按 least-recently-queried 轮转。
- 网络阶段并行、不持事务；入库单线程。
- 每条查询先写 monitor_query（含 query_hash），回补可断点续跑。
- 去重顺序：canonical URL → 标题+日期 → 内容 SHA → SimHash。
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

from wlp.util import canon, sha16_bytes
from . import config, env
from .search import (SearchClient, canonical_url, is_low_value, is_relevant, key_terms,
                     parse_time, simhash, source_domain, title_norm, hamming)
from .taxonomy import MonitorLinker, build_targets


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _target_id(kind: str, ref) -> str:
    return f'{kind}:{ref}'


def _qhash(provider: str, mode: str, since: str, until: str, query: str) -> str:
    return sha16_bytes(canon([provider, mode, since, until, query]).encode())


def _date_range(mode: str) -> tuple[str, str, str]:
    """返回 (查询 after 起点, 截止日, 入库窗口起点)。回补时 after 起点比窗口早一天。"""
    w = config().get('windows') or {}
    if mode == 'backfill':
        f = date.fromisoformat(str(w.get('backfill_from')))
        t = date.fromisoformat(str(w.get('backfill_to')))
        return (f - timedelta(days=1)).isoformat(), t.isoformat(), f.isoformat()
    days = int(w.get('daily_lookback_days') or 2)
    today = _today()
    since = (today - timedelta(days=days)).isoformat()
    return since, today.isoformat(), since


def _query_for(con, row, kind: str) -> str:
    label = row['label'] or ''
    if kind == 'chain':
        nodes = [re.split(r'[（(，,；;]', r['short'])[0].strip() for r in con.execute(
            """SELECT short FROM chain_node WHERE chain_no=? AND short <> ''
               AND short NOT LIKE '%可达%' AND short NOT LIKE '%亿元%' AND length(short) <= 28
               ORDER BY idx LIMIT 2""", (row['ref'],))]
        q = ' '.join([label] + [n for n in nodes if n] + ['最新'])
    elif kind == 'track':
        q = f'{label} AI 最新'
    elif kind == 'macro':
        q = row['query_template'] or label
    elif kind == 'l3':
        terms = (json.loads(row['meta_json'] or '{}').get('terms') or [])[:2]
        q = ' '.join([label] + terms + ['最新'])
    elif kind == 'chain_node':
        q = f'{label} AI 最新'
    elif kind == 'enterprise':
        q = row['query_template'] or f'{label} AI'
    elif kind == 'en':
        q = row['query_template'] or f'{label} AI news'
    else:
        q = f'{label} AI 最新'
    return re.sub(r'\s+', ' ', q).strip()[:140]


def plan_queries(con, mode: str = 'daily', budget: int | None = None, day: str | None = None) -> list[dict]:
    """生成查询计划。预算默认取 config；链/赛道优先，其余按轮转。"""
    cfg = config()
    explicit = budget
    budget = int(budget or (cfg.get('budget') or {}).get('daily_queries') or 300)
    qp = cfg.get('query_plan') or {}
    if mode == 'backfill' and explicit is None:
        budget = int((cfg.get('budget') or {}).get('backfill_queries') or budget)
    since, until, window_from = _date_range(mode)
    if day:
        since = window_from = day
    out, seen = [], set()

    def take(kind: str, limit: int):
        if limit <= 0 or len(out) >= budget:
            return
        cap = max(0, min(limit, budget - len(out)))
        rows = None
        if kind in ('chain_node', 'enterprise'):
            try:
                rows = con.execute(
                    """SELECT t.* FROM monitor_target t
                       LEFT JOIN monitor_coverage mc ON mc.target_type=t.kind AND mc.target_id=t.ref
                       WHERE t.kind=? AND t.enabled=1
                       ORDER BY CASE mc.status WHEN 'unmonitored' THEN 0 WHEN 'thin' THEN 1
                                             WHEN 'queried_empty' THEN 2 ELSE 3 END,
                                COALESCE(mc.score, 1) ASC, COALESCE(t.last_query_at,'') ASC
                       LIMIT ?""", (kind, cap)).fetchall()
            except Exception:
                rows = None
        if rows is None:
            rows = con.execute(
                """SELECT * FROM monitor_target WHERE kind=? AND enabled=1
                   ORDER BY COALESCE(last_query_at,'') ASC, priority DESC, ref ASC LIMIT ?""",
                (kind, cap)).fetchall()
        for row in rows:
            q = _query_for(con, row, kind)
            key = re.sub(r'\s+', '', q).lower()
            if not q or key in seen:
                continue
            if mode == 'backfill' and con.execute(
                    "SELECT 1 FROM monitor_query WHERE query_text=? AND window_from=? AND window_to=? AND status='ok' LIMIT 1",
                    (q, since, until)).fetchone():
                continue
            seen.add(key)
            out.append(dict(target_id=_target_id(kind, row['ref']), kind=kind, ref=row['ref'],
                            label=row['label'], query=q, since=since, until=until, window_from=window_from,
                            mode=mode, priority=row['priority'], meta=json.loads(row['meta_json'] or '{}')))

    take('chain', int(qp.get('chains_per_day') or 104))
    take('track', int(qp.get('tracks_per_day') or 23))
    take('macro', int(qp.get('macro_per_day') or 20))
    take('l3', int(qp.get('l3_per_day') or 57))
    take('chain_node', int(qp.get('chain_nodes_per_day') or 50))
    take('enterprise', int(qp.get('enterprises_per_day') or 25))
    take('en', int(qp.get('english_per_day') or 12))
    take('l4', max(0, budget - len(out)))
    return out[:budget]


# ------------------------------------------------------------------ 去重与入库

def _item_id(canonical: str, title: str, date: str, domain: str) -> str:
    return 'D' + sha16_bytes((canonical or f'{title}|{date}|{domain}').encode())[:16]


def _find_duplicate(con, row: dict) -> dict | None:
    if row.get('canonical'):
        r = con.execute('SELECT * FROM monitor_item WHERE canonical_url=? LIMIT 1', (row['canonical'],)).fetchone()
        if r:
            return dict(r)
    content = row.get('content') or ''
    if len(content) >= 300:
        r = con.execute('SELECT * FROM monitor_item WHERE content_sha=? LIMIT 1', (row.get('content_sha'),)).fetchone()
        if r:
            return dict(r)
    if row.get('title_norm'):
        r = con.execute("""SELECT * FROM monitor_item WHERE title_norm=? AND
                           ABS(julianday(COALESCE(published_date,'1970-01-01')) - julianday(?)) <= 2 LIMIT 1""",
                        (row['title_norm'], row.get('published_date') or row.get('first_seen_at', '')[:10])).fetchone()
        if r:
            return dict(r)
    if row.get('simhash') and len(content) >= 300:
        r = con.execute("""SELECT * FROM monitor_item
                           WHERE simhash_b0=? OR simhash_b1=? OR simhash_b2=? OR simhash_b3=?
                           LIMIT 200""",
                        (row['simhash_b0'], row['simhash_b1'], row['simhash_b2'], row['simhash_b3'])).fetchall()
        for x in r:
            if len(x['content'] or '') >= 300 and hamming(x['simhash'], row['simhash']) <= 3:
                try:
                    if abs((date.fromisoformat(x['published_date'][:10]) -
                            date.fromisoformat(row['published_date'][:10])).days) > 30:
                        continue
                except Exception:
                    pass
                return dict(x)
    return None


def _prepare(candidate: dict, default_date: str) -> dict | None:
    url = canonical_url(candidate.get('url') or '')
    if not url or is_low_value(url, candidate.get('title') or ''):
        return None
    pub_at, pub_date, est = parse_time(candidate.get('published_at') or candidate.get('date') or '', default_date)
    if not pub_date:
        pub_date = default_date
        est = 1
    content = (candidate.get('text') or candidate.get('summary') or candidate.get('snippet') or '').strip()
    excerpt = content[:600]
    tn = title_norm(candidate.get('title') or '')
    sh, b0, b1, b2, b3 = simhash(content[:4000] or candidate.get('title') or '')
    return dict(
        title=(candidate.get('title') or '')[:300],
        title_norm=tn, url=candidate.get('url') or '', canonical_url=url,
        source=(candidate.get('source') or '')[:120], source_domain=source_domain(url),
        published_at=pub_at, published_date=pub_date, date_estimated=est,
        excerpt=excerpt, content=content[:6000], content_sha=sha16_bytes(content.encode()) if len(content) >= 300 else '',
        simhash=sh, simhash_b0=b0, simhash_b1=b1, simhash_b2=b2, simhash_b3=b3,
        origin='web', provider=candidate.get('provider') or '', content_source=candidate.get('content_source') or '',
        lang=candidate.get('lang') or '', seed_ref=None,
    )


def _store_item(con, row: dict, links: list[dict], query_target: dict) -> tuple[str, bool]:
    dup = _find_duplicate(con, row)
    if dup:
        con.execute('UPDATE monitor_item SET duplicate_count=duplicate_count+1 WHERE id=?', (dup['id'],))
        con.execute('INSERT OR IGNORE INTO monitor_item_alias(item_id,url,source,seen_at) VALUES(?,?,?,?)',
                    (dup['id'], row['url'], row['source'], _now()))
        return dup['id'], False
    iid = _item_id(row['canonical_url'], row['title_norm'], row['published_date'], row['source_domain'])
    if con.execute('SELECT 1 FROM monitor_item WHERE id=?', (iid,)).fetchone():
        return iid, False
    now = _now()
    con.execute("""INSERT INTO monitor_item(id,title,title_norm,url,canonical_url,source,source_domain,
                     published_at,published_date,date_estimated,first_seen_at,excerpt,content,content_sha,
                     simhash,simhash_b0,simhash_b1,simhash_b2,simhash_b3,origin,provider,content_source,lang,
                     seed_ref,duplicate_of,duplicate_count,content_version,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, row['title'], row['title_norm'], row['url'], row['canonical_url'], row['source'],
                 row['source_domain'], row['published_at'], row['published_date'], row['date_estimated'], now,
                 row['excerpt'], row['content'], row['content_sha'], row['simhash'], row['simhash_b0'],
                 row['simhash_b1'], row['simhash_b2'], row['simhash_b3'], row['origin'], row['provider'],
                 row['content_source'], row['lang'], row['seed_ref'], None, 0, 1, now))
    # 规则链接
    for x in links:
        con.execute("""INSERT OR REPLACE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,
                         evidence_json,model,version) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (iid, x['target_type'], str(x['target_id']), float(x.get('score') or 0), x.get('method') or 'rule',
                     int(x.get('rank_no') or 0), json.dumps(x.get('evidence') or [], ensure_ascii=False), x.get('model') or '', 'monitor_v1'))
    # 查询目标保底链接
    kind, ref = query_target['kind'], query_target['ref']
    if kind == 'chain':
        con.execute("""INSERT OR IGNORE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,evidence_json,model,version)
                       VALUES(?,?,?,?,?,?,?,?,?)""", (iid, 'chain', str(ref), 0.4, 'query', 90, '[]', '', 'monitor_v1'))
    elif kind == 'track':
        con.execute("""INSERT OR IGNORE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,evidence_json,model,version)
                       VALUES(?,?,?,?,?,?,?,?,?)""", (iid, 'track', str(ref), 0.4, 'query', 90, '[]', '', 'monitor_v1'))
    elif kind in ('chain_node', 'en'):
        cn = query_target.get('meta', {}).get('chain_no')
        if cn:
            con.execute("""INSERT OR IGNORE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,evidence_json,model,version)
                           VALUES(?,?,?,?,?,?,?,?,?)""", (iid, 'chain', str(cn), 0.35, 'query', 91, '[]', '', 'monitor_v1'))
    elif kind == 'macro':
        con.execute("""INSERT OR IGNORE INTO monitor_link(item_id,target_type,target_id,score,method,rank_no,evidence_json,model,version)
                       VALUES(?,?,?,?,?,?,?,?,?)""", (iid, 'macro', str(ref), 0.3, 'query', 92, '[]', '', 'monitor_v1'))
    return iid, True


def _links_from_rule(res: dict) -> list[dict]:
    out = []
    for i, x in enumerate(res.get('chains') or []):
        out.append(dict(target_type='chain', target_id=x['no'], score=x['score'], method='rule', rank_no=i, evidence=x.get('evidence')))
    for i, x in enumerate(res.get('chain_nodes') or []):
        out.append(dict(target_type='chain_node', target_id=x['key'], score=x['score'], method='rule', rank_no=i))
    for i, x in enumerate(res.get('nodes') or []):
        out.append(dict(target_type='industry_node', target_id=x['code'], score=x['score'], method='rule', rank_no=i))
    for i, x in enumerate(res.get('enterprises') or []):
        out.append(dict(target_type='enterprise', target_id=x['code'], score=x['score'], method='rule', rank_no=i))
    return out


# ------------------------------------------------------------------ 运行

def _run_id() -> str:
    return 'RUN-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(3)


def run_plan(con, plan: list[dict], *, mode: str = 'daily', trigger: str = 'manual',
             client: SearchClient | None = None, linker: MonitorLinker | None = None,
             llm=None, fetch_limit: int | None = None, progress=None) -> dict:
    cfg = config()
    client = client or SearchClient()
    linker = linker or MonitorLinker(con)
    run_id = _run_id()
    con.execute("""INSERT INTO monitor_run(id,kind,trigger,started_at,status,owner,stats_json)
                   VALUES(?,?,?,?,?,?,?)""", (run_id, mode, trigger, _now(), 'running', env('WLP_MONITOR_OWNER') or 'local', '{}'))
    con.commit()
    stats = Counter()
    errors = []
    started = time.time()
    provider = client.provider
    fetch_limit = int(fetch_limit if fetch_limit is not None else (cfg.get('provider') or {}).get('max_fetch_per_run') or 220)
    results: list[tuple[dict, dict]] = []

    # 1) 逐查询检索（并行，不写库）
    def do_search(t: dict):
        t0 = time.time()
        try:
            rows = client.search(t['query'], limit=int((cfg.get('provider') or {}).get('results_per_query') or 6),
                                 since=t['since'], default_date=t['until'])
            return t, rows, None, int((time.time() - t0) * 1000)
        except Exception as exc:
            return t, [], str(exc)[:300], int((time.time() - t0) * 1000)

    with ThreadPoolExecutor(max_workers=int((cfg.get('provider') or {}).get('concurrency') or 5)) as ex:
        futs = [ex.submit(do_search, t) for t in plan]
        for fut in as_completed(futs):
            t, rows, err, ms = fut.result()
            qh = _qhash(provider, mode, t['since'], t['until'], t['query'])
            done = con.execute("SELECT 1 FROM monitor_query WHERE query_hash=? AND status='ok' LIMIT 1", (qh,)).fetchone()
            if done:
                stats['skipped'] += 1
                continue
            stats['searches'] += 1
            kept = []
            terms = key_terms(t.get('meta', {}).get('short') or t['label']) + key_terms(t['query'])
            terms = list(dict.fromkeys(terms))
            for c in rows:
                stats['raw'] += 1
                url = canonical_url(c.get('url') or '')
                if not url or is_low_value(url, c.get('title') or ''):
                    stats['dropped_low_value'] += 1
                    continue
                pub_at, pub_date, est = parse_time(c.get('published_at') or c.get('date') or '', t['until'])
                if mode == 'backfill':
                    if not pub_date or est or not (t['window_from'] <= pub_date <= t['until']):
                        stats['dropped_date'] += 1
                        continue
                else:
                    if pub_date and pub_date < t['window_from']:
                        stats['dropped_stale'] += 1
                        continue
                    if est and not pub_date:
                        c['published_date'] = t['until']
                if (c.get('score') or 0) and (c.get('score') or 0) < float((cfg.get('provider') or {}).get('rerank_floor') or 0):
                    stats['dropped_score'] += 1
                    continue
                if (not is_relevant(c.get('title') or '', c.get('text') or c.get('summary') or c.get('snippet') or '', terms)
                        and (c.get('score') or 0) < 1.0):
                    stats['dropped_irrelevant'] += 1
                    continue
                kept.append(c)
            # 每域最多 N 条
            cap = int((cfg.get('provider') or {}).get('domain_cap') or 2)
            per = Counter(source_domain(c.get('url') or '') for c in kept)
            kept2 = []
            for c in kept:
                d = source_domain(c.get('url') or '')
                if per[d] > cap:
                    per[d] -= 1
                    stats['dropped_domain'] += 1
                    continue
                kept2.append(c)
            con.execute("""INSERT INTO monitor_query(id,run_id,target_id,query_text,provider,window_from,window_to,
                             n_results,n_new,n_dup,n_dropped,status,error,ms,cost_estimate,query_hash)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (f'Q-{sha16_bytes((run_id + t["query"]).encode())}', run_id, t['target_id'], t['query'],
                         provider, t['since'], t['until'], len(rows), 0, 0, len(rows) - len(kept2),
                         'ok' if not err else 'error', err, ms, 0.0, qh))
            stats['candidates'] += len(kept2)
            for c in kept2:
                results.append((t, c))
            if err:
                errors.append(f'{t["query"][:60]}: {err}')
            if progress:
                progress(len(results))
    con.commit()

    # 2) 内存去重 + 抓取（并行）
    dedup, seen = [], set()
    for t, c in results:
        u = canonical_url(c.get('url') or '')
        if not u or u in seen:
            stats['dropped_duplicate'] += 1
            continue
        seen.add(u)
        dedup.append((t, c))

    need = []
    for t, c in dedup:
        text = (c.get('text') or '').strip()
        if len(text) < 200 and fetch_limit > 0:
            need.append((t, c))
            fetch_limit -= 1
    fetched = 0
    def do_fetch(item):
        t, c = item
        text, src = client.fetch(c.get('url') or '')
        c['text'] = text or c.get('text') or ''
        c['content_source'] = src or 'snippet'
        return c
    if need:
        with ThreadPoolExecutor(max_workers=int((cfg.get('provider') or {}).get('concurrency') or 5)) as ex:
            for c in ex.map(do_fetch, need):
                fetched += 1
                stats['fetches'] += 1
        for t, c in dedup:
            if not c.get('text'):
                c['text'] = c.get('summary') or c.get('snippet') or ''
                c['content_source'] = c.get('content_source') or 'snippet'
            elif not c.get('content_source'):
                c['content_source'] = 'search'

    # 3) 入库（单线程）；分类在批次结束后统一做，避免每条一次 LLM 调用
    new_ids = []
    for t, c in dedup:
        row = _prepare(c, t['until'])
        if not row:
            stats['dropped_invalid'] += 1
            continue
        if mode == 'backfill' and (not row['published_date'] or row['published_date'] < t['window_from'] or row['published_date'] > t['until']):
            stats['dropped_date'] += 1
            continue
        res = linker.link(row['title'], row['content'] or row['excerpt'])
        links = _links_from_rule(res)
        iid, new = _store_item(con, row, links, t)
        if new:
            stats['new'] += 1
            new_ids.append(iid)
            if res.get('zhejiang', {}).get('relevance') == 'high':
                stats['zhejiang'] += 1
        else:
            stats['duplicate'] += 1
    if llm is not None and new_ids:
        try:
            from .enrich import classify_pending
            r = classify_pending(con, llm, ids=new_ids)
            stats['classified'] += int(r.get('classified') or 0)
            errors += r.get('errors') or []
        except Exception as exc:
            errors.append(f'classify_batch: {str(exc)[:200]}')
    # 4) 目标调度状态
    for t in plan:
        con.execute("""UPDATE monitor_target SET last_query_at=?, next_due_at=datetime(?, '+' || cadence_hours || ' hours')
                       WHERE kind=? AND ref=?""", (_now(), _now(), t['kind'], str(t['ref'])))
    finished = time.time()
    status = 'done' if not errors else ('partial' if stats['new'] or stats['candidates'] else 'failed')
    doc = dict(searches=stats['searches'], fetches=stats['fetches'], raw=stats['raw'],
               candidates=stats['candidates'], new=stats['new'], duplicate=stats['duplicate'],
               classified=stats['classified'], skipped=stats['skipped'],
               dropped=dict(low_value=stats['dropped_low_value'], date=stats['dropped_date'],
                            stale=stats['dropped_stale'], irrelevant=stats['dropped_irrelevant'],
                            domain=stats['dropped_domain'], score=stats['dropped_score'],
                            duplicate=stats['dropped_duplicate'], invalid=stats['dropped_invalid']),
               provider=provider, errors=errors[:20])
    con.execute('UPDATE monitor_run SET finished_at=?, status=?, stats_json=?, error=? WHERE id=?',
                (_now(), status, json.dumps(doc, ensure_ascii=False), ('；'.join(errors[:5]) or None), run_id))
    con.commit()
    from .stats import refresh_daily
    refresh_daily(con, since=(plan[0]['window_from'] if plan else None), until=(plan[0]['until'] if plan else None))
    return dict(run_id=run_id, status=status, elapsed_s=round(finished - started, 1), **doc)


def run(mode: str = 'daily', db=None, budget: int | None = None, trigger: str = 'manual', llm=None,
        client: SearchClient | None = None, fetch_limit: int | None = None) -> dict:
    from wlp.hub import store
    con = store.connect(db)
    n = build_targets(con)
    plan = plan_queries(con, mode=mode, budget=budget)
    res = run_plan(con, plan, mode=mode, trigger=trigger, client=client, llm=llm, fetch_limit=fetch_limit)
    res['targets'] = n
    res['planned'] = len(plan)
    return res

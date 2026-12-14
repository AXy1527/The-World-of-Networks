"""evidence.py —— 证据独立性、转载聚类与数字争议。

- 内容簇：同内容 SHA/标题归为一簇，独立信源 = 不同 source_domain；
- Claim：从标题/摘要中抽取“主体 + 指标 + 数值 + 单位 + 期间”；
- 争议：同一主体/指标/期间出现不同数值。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from collections import defaultdict

NUM = re.compile(r'(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>%|亿元|万美元|亿美元|万台|万颗|万套|万辆|台|颗|倍|ms|毫秒|TOPS|tokens/s|token/s)?')
METRIC = re.compile(r'(营收|收入|利润|净利|出货|交付|销量|产能|价格|份额|增长|下降|同比|环比|融资|估值|参数量|时延|利用率|良率|订单|装机|采购)')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _norm(s: str) -> str:
    return re.sub(r'[\s，。；：,.;:、“”"\'（）()【】\[\]|/]+', '', str(s or '')).lower()


def _subject(text: str, start: int) -> str:
    s = text[max(0, start - 36):start]
    s = re.sub(r'^.*[，。；：,.;:\n]', '', s)
    s = re.sub(r'(的|在|称|表示|宣布|发布|同比|环比)$', '', s.strip())
    return s[-24:].strip() or '未识别主体'


def _claims_for(item: dict) -> list[dict]:
    text = (item['title'] or '') + '。' + (item['summary'] or item['excerpt'] or '')[:2000]
    out = []
    for m in NUM.finditer(text):
        unit = m.group('unit') or ''
        if not unit and len(out) >= 2:
            continue
        subject = _subject(text, m.start())
        if len(subject) < 2:
            continue
        before = text[max(0, m.start() - 60):m.start() + 10]
        mm = METRIC.search(before)
        metric = mm.group(1) if mm else '数值'
        if re.search(r'(市值|成交额|股价|涨幅|跌幅|换手|主力资金|融资余额|总资产|净资产|同比|环比|增长|下降|净利|涨|跌|约$)', subject):
            continue
        if re.search(r'(未识别|公司|预计|年达|前三季|季度|报告|数据|市场|行业|指数)', subject) or any(c.isdigit() for c in subject):
            continue
        if subject in {'公司', '市场', '行业', '同比', '环比', '总市值', '成交额', '股价', '指数'} or len(subject) < 3:
            continue
        try:
            val = float(m.group('num'))
        except ValueError:
            continue
        out.append(dict(subject=subject, metric=metric, value_text=m.group(0), value_num=val,
                        unit=unit, period=(item['published_date'] or '')[:7],
                        quote=text[max(0, m.start() - 50):m.start() + 70]))
        if len(out) >= 6:
            break
    return out


def build(con, days=60, claim_days=30) -> dict:
    since = (date.today() - timedelta(days=int(days))).isoformat()
    csince = (date.today() - timedelta(days=int(claim_days))).isoformat()
    items = [dict(r) for r in con.execute('''SELECT i.id,i.title,i.title_norm,i.source,i.source_domain,i.published_date,
                                                    i.content_sha,i.simhash,c.summary,i.excerpt,c.impact
                                             FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                             WHERE i.published_date>=?''', (since,))]
    groups = defaultdict(list)
    for x in items:
        key = ('sha:' + x['content_sha']) if x.get('content_sha') else ('title:' + (x['title_norm'] or _norm(x['title'])))
        groups[hashlib.sha256(key.encode()).hexdigest()[:16]].append(x)
    con.execute('DELETE FROM monitor_evidence_member')
    con.execute('DELETE FROM monitor_evidence_cluster')
    clusters = 0
    for key, xs in groups.items():
        if len(xs) < 1:
            continue
        xs.sort(key=lambda x: (-(x.get('impact') or 0), x.get('published_date') or ''))
        primary = xs[0]
        sources = {x['source_domain'] or x['source'] for x in xs if x['source_domain'] or x['source']}
        cid = 'EVC-' + key
        con.execute('''INSERT OR REPLACE INTO monitor_evidence_cluster(id,canonical_item_id,cluster_key,method,item_count,
                         independent_sources,first_seen,last_seen,summary,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (cid, primary['id'], key, 'content_sha' if primary.get('content_sha') else 'title',
                     len(xs), len(sources), min((x['published_date'] or '') for x in xs),
                     max((x['published_date'] or '') for x in xs), primary['title'], _now()))
        for i, x in enumerate(xs):
            con.execute('INSERT OR REPLACE INTO monitor_evidence_member(cluster_id,item_id,source_domain,source,published_date,is_primary) VALUES(?,?,?,?,?,?)',
                        (cid, x['id'], x['source_domain'] or '', x['source'] or '', x['published_date'] or '', 1 if i == 0 else 0))
        clusters += 1
    con.execute('DELETE FROM monitor_claim')
    claims = 0
    for x in items:
        if (x['published_date'] or '') < csince:
            continue
        for c in _claims_for(x):
            cid = 'CLM-' + hashlib.sha256((x['id'] + c['subject'] + c['metric'] + c['value_text']).encode()).hexdigest()[:14]
            con.execute('''INSERT OR REPLACE INTO monitor_claim(id,item_id,subject,metric,value_text,value_num,unit,period,quote,method,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                        (cid, x['id'], c['subject'][:60], c['metric'], c['value_text'][:40], c['value_num'], c['unit'],
                         c['period'], c['quote'][:240], 'regex', _now()))
            claims += 1
    con.execute('DELETE FROM monitor_conflict')
    groups2 = defaultdict(list)
    for r in con.execute('SELECT * FROM monitor_claim WHERE unit <> ""'):
        groups2[(r['subject'], r['metric'], r['unit'], r['period'])].append(dict(r))
    conflicts = 0
    for (subject, metric, unit, period), rows in groups2.items():
        vals = [r['value_num'] for r in rows if r['value_num'] is not None]
        if len(vals) < 2:
            continue
        lo, hi = min(vals), max(vals)
        if hi <= 0 or (hi - lo) / max(hi, 1e-6) < 0.1:
            continue
        sev = 'high' if (hi - lo) / max(hi, 1e-6) >= 0.3 else 'medium'
        cid = 'CF-' + hashlib.sha256((subject + metric + unit + period).encode()).hexdigest()[:14]
        con.execute('''INSERT OR REPLACE INTO monitor_conflict(id,subject,metric,period,severity,status,summary,claims_json,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (cid, subject, metric, period, sev, 'open',
                     f'{subject} · {metric}：{lo:g}{unit} ~ {hi:g}{unit}（{len(rows)} 条说法）',
                     json.dumps(rows, ensure_ascii=False), _now(), _now()))
        conflicts += 1
    con.commit()
    return dict(items=len(items), clusters=clusters, claims=claims, conflicts=conflicts)


def clusters(con, limit=50) -> list[dict]:
    rows = [dict(r) for r in con.execute(
        'SELECT * FROM monitor_evidence_cluster ORDER BY item_count DESC, independent_sources ASC LIMIT ?', (int(limit),))]
    if rows:
        ids = [r['id'] for r in rows]
        marks = ','.join('?' * len(ids))
        members = defaultdict(list)
        for m in con.execute(f'''SELECT m.cluster_id,i.id,i.title,i.source,i.source_domain,i.published_date,m.is_primary
                                 FROM monitor_evidence_member m JOIN monitor_item i ON i.id=m.item_id
                                 WHERE m.cluster_id IN ({marks})
                                 ORDER BY m.is_primary DESC, i.published_date DESC''', ids):
            if len(members[m['cluster_id']]) < 6:
                members[m['cluster_id']].append(dict(m))
        for r in rows:
            r['members'] = members.get(r['id'], [])
    return rows


def conflicts(con, limit=50) -> list[dict]:
    rows = []
    for r in con.execute('SELECT * FROM monitor_conflict ORDER BY updated_at DESC LIMIT ?', (int(limit),)):
        d = dict(r)
        try:
            d['claims'] = json.loads(d.pop('claims_json') or '[]')
        except Exception:
            d['claims'] = []
        ids = sorted({c.get('item_id') for c in d['claims'] if c.get('item_id')})
        info = {}
        if ids:
            marks = ','.join('?' * len(ids))
            for x in con.execute(f'''SELECT i.id,i.title,i.url,i.source,i.source_domain,i.published_date,i.excerpt,
                                            c.summary,c.impact,m.cluster_id,
                                            cl.summary AS cluster_summary, cl.independent_sources
                                     FROM monitor_item i
                                     LEFT JOIN monitor_classification c ON c.item_id=i.id
                                     LEFT JOIN monitor_evidence_member m ON m.item_id=i.id
                                     LEFT JOIN monitor_evidence_cluster cl ON cl.id=m.cluster_id
                                     WHERE i.id IN ({marks})''', ids):
                info[x['id']] = dict(x)
        for c in d['claims']:
            c['item'] = info.get(c.get('item_id'), {})
        d['items'] = list(info.values())
        d['item_count'] = len(info)
        rows.append(d)
    rows.sort(key=lambda x: 0 if x['severity'] == 'high' else 1)
    return rows


def item_evidence(con, item_id: str) -> dict:
    mem = con.execute('SELECT * FROM monitor_evidence_member WHERE item_id=?', (item_id,)).fetchone()
    if not mem:
        return dict(cluster_id=None, item_count=1, independent_sources=1)
    cl = con.execute('SELECT * FROM monitor_evidence_cluster WHERE id=?', (mem['cluster_id'],)).fetchone()
    return dict(cluster_id=mem['cluster_id'], item_count=cl['item_count'] if cl else 1,
                independent_sources=cl['independent_sources'] if cl else 1)

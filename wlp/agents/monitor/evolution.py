"""evolution.py —— 本体自演化：从监测语料发现本体外术语，生成候选供人工确认。"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

STOP_EN = {'the','this','that','with','from','for','and','new','how','why','what','when','where','who','dec','data','agent','news','abstract','skip','open','december','november','october','september','august','july','june','may','april','march','february','january','monday','tuesday','wednesday','thursday','friday','saturday','sunday','inc','corp','ltd','ai','api','ceo','cto','we','you','our','their','its','his','her','they','them','there','here','about','after','before','into','over','under','more','most','other','some','such','than','then','only','also','just','like','using','used','use','can','could','should','would','will','has','have','had','was','were','are','is','be','been','being'}
STOP = {'人工智能', '大模型', '智能体', '数据中心', '服务器', '机器人', '智能终端', '产业链', '技术', '平台', '系统', '模型', '芯片', '数据', '网络', '软件', '设备', '材料', '行业', '市场', '企业', '公司', '产品', '应用', '方案', '能力', '生态', '全球', '中国', '美国'}
SUFFIX = re.compile(r'([一-鿿]{2,10}(?:芯片|模型|平台|系统|技术|算法|架构|封装|存储|机器人|终端|网络|数据|智能体|框架|材料|设备|软件|集群))')
ACRONYM = re.compile(r'\b[A-Z][A-Za-z0-9]{2,7}\b')


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _examples(con, term, limit=3):
    rows = con.execute('''SELECT id,title,published_date FROM monitor_item
                          WHERE (title LIKE ? OR COALESCE(excerpt,"") LIKE ?)
                          ORDER BY published_date DESC LIMIT ?''', (f'%{term}%', f'%{term}%', int(limit))).fetchall()
    return [dict(r) for r in rows]


def _suggest(con, term):
    """共现最多的链节点/链作为挂接建议。"""
    cnt = Counter()
    for l in con.execute('''SELECT l.target_type,l.target_id FROM monitor_link l
                            WHERE l.item_id IN (SELECT id FROM monitor_item WHERE title LIKE ? OR COALESCE(excerpt,"") LIKE ?)''',
                         (f'%{term}%', f'%{term}%')):
        if l['target_type'] in ('chain_node', 'chain'):
            cnt[(l['target_type'], l['target_id'])] += 1
    if not cnt:
        return None, None
    (typ, tid), _ = cnt.most_common(1)[0]
    return typ, tid


def build(con, days=60, limit=50) -> dict:
    since = (date.today() - timedelta(days=int(days))).isoformat()
    rows = [dict(r) for r in con.execute('''SELECT i.id,i.title,c.summary,i.excerpt,i.published_date,i.source_domain
                                            FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                            WHERE i.published_date>=?''', (since,))]
    existing = {r['term'].lower() for r in con.execute('SELECT term FROM monitor_semantic_term')}
    freq, sources, examples = Counter(), defaultdict(set), defaultdict(list)
    for x in rows:
        text = f"{x['title']} {x['summary'] or ''} {x['excerpt'] or ''}"
        found = set()
        for m in ACRONYM.finditer(text):
            t = m.group(0)
            upper = sum(1 for c in t if c.isupper())
            if (len(t) >= 3 and t.lower() not in STOP_EN
                    and (any(c.isdigit() for c in t) or upper / max(1, len(t)) >= 0.6)
                    and t not in {'AIGC', 'HTTP', 'HTTPS', 'JSON', 'API', 'APIKEY'}):
                found.add(t)
        for m in SUFFIX.finditer(text):
            t = m.group(1)
            if 3 <= len(t) <= 14 and t not in STOP:
                found.add(t)
        for t in found:
            if t.lower() in STOP_EN or t.lower() in existing:
                continue
            freq[t] += 1
            sources[t].add(x['source_domain'] or x['source'] or '')
            if len(examples[t]) < 3:
                examples[t].append(x['title'])
    con.execute("DELETE FROM monitor_ontology_candidate WHERE status='candidate'")
    made = 0
    for term, n in freq.most_common(limit * 3):
        if n < 3:
            continue
        kind = 'technology' if ACRONYM.fullmatch(term) else 'concept'
        typ, tid = (None, None) if kind == 'technology' else _suggest(con, term)
        score = round(n + len(sources[term]) * 0.5, 2)
        cid = 'OT-' + hashlib.sha256(term.encode()).hexdigest()[:10]
        con.execute('''INSERT INTO monitor_ontology_candidate(id,term,kind,score,evidence_count,examples_json,
                         suggested_parent,suggested_target,status,note,created_at,reviewed_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, score=excluded.score,
                         evidence_count=excluded.evidence_count, examples_json=excluded.examples_json,
                         suggested_parent=excluded.suggested_parent, suggested_target=excluded.suggested_target,
                         note=excluded.note, created_at=excluded.created_at
                       WHERE monitor_ontology_candidate.status='candidate' ''',
                    (cid, term[:80], kind, score, n, json.dumps(examples[term], ensure_ascii=False),
                     typ or '', tid or '', 'candidate', f'{len(sources[term])} 个来源', _now(), None))
        made += 1
        if made >= limit:
            break
    con.commit()
    return dict(candidates=made, scanned=len(rows))


def list_all(con, status='candidate', limit=100) -> list[dict]:
    w, args = '', []
    if status:
        w = 'WHERE status=?'; args.append(status)
    rows = []
    for r in con.execute(f'SELECT * FROM monitor_ontology_candidate {w} ORDER BY score DESC LIMIT ?', args + [int(limit)]):
        d = dict(r)
        try:
            d['examples'] = json.loads(d.pop('examples_json') or '[]')
        except Exception:
            d['examples'] = []
        rows.append(d)
    return rows


def decide(con, cid: str, status: str, note='') -> dict:
    if status not in ('accepted', 'rejected'):
        raise ValueError('status must be accepted/rejected')
    r = con.execute('SELECT * FROM monitor_ontology_candidate WHERE id=?', (cid,)).fetchone()
    if not r:
        raise KeyError(cid)
    con.execute('UPDATE monitor_ontology_candidate SET status=?, note=?, reviewed_at=? WHERE id=?',
                (status, note[:200], _now(), cid))
    if status == 'accepted':
        target_type = r['suggested_parent'] or 'discovered'
        target_id = r['suggested_target'] or r['term']
        con.execute('''INSERT OR REPLACE INTO monitor_semantic_term(term,kind,target_type,target_id,weight,source,version)
                       VALUES(?,?,?,?,?,?,?)''',
                    (r['term'], 'discovered', target_type, target_id, 0.6, 'ontology_evolution', 'evolution_v1'))
    con.commit()
    return dict(id=cid, status=status, term=r['term'])

"""ontology_evolution.py —— 本体演化全谱：实体、关系、链节点、技术趋势提案。

与 evolution.py（术语候选）互补：
- entity：新企业/机构
- relation：供应链/合作/投资关系
- node：新的产业链环节
- trend：链节点的主力/新兴技术迁移

所有提案都带证据动态；人工接受/驳回，接受后进入语义层或提案记录，不自动改核心本体。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone

from . import semantic as SEM

COMPANY_CN = re.compile(r'([一-鿿]{2,20}(?:有限公司|股份有限公司|集团|研究院|实验室))')
COMPANY_EN = re.compile(r'\b([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,3}\s+'
                        r'(?:Inc|Corp|Ltd|LLC|Technologies|Labs|Systems|Group|Holdings|GmbH))\b')
REL_PATTERNS = [
    (re.compile(r'([一-鿿A-Za-z0-9]{2,20})(?:向|为|给)([一-鿿A-Za-z0-9]{2,20})(?:供应|供货|提供|交付|代工)'), '供应'),
    (re.compile(r'([一-鿿A-Za-z0-9]{2,20})(?:与)([一-鿿A-Za-z0-9]{2,20})(?:达成|签署|合作|共建|合资)'), '合作'),
    (re.compile(r'([一-鿿A-Za-z0-9]{2,20})(?:收购|投资|入股)([一-鿿A-Za-z0-9]{2,20})'), '投资'),
]
# 只保留硬件/技术环节类后缀，避免“数据/平台/技术”这类泛词
TECH_SUFFIX = re.compile(r'([一-鿿]{2,12}(?:芯片|模型|架构|封装|存储|材料|设备|器件|机器人|终端|光模块|'
                         r'工艺|制程|软件|算法|集群|系统))')
GENERIC = {'公司', '企业', '集团', '研究院', '实验室', '市场', '行业', '平台', '系统', '技术', '产品', '方案', '项目',
           '联合创新实验室', '创新实验室', '科技有限公司'}
# 名词短语里不该出现的动词/程度词/连接词（命中即判为抽取噪声）
BAD_SUBSTR = ('批准', '组建', '宣布', '发布', '推出', '计划', '签署', '签订', '达成', '表示', '显示', '实现',
              '完成', '推动', '建设', '打造', '加快', '加速', '支持', '提出', '围绕', '覆盖', '面向', '基于',
              '未见', '等', '在', '让', '更', '将', '已', '是', '为', '与', '和', '或', '而', '被', '于',
              '从', '对', '向', '约', '总', '拟', '随着', '通过', '其中', '目前', '近日', '未来', '预计',
              '同比', '环比', '达到', '超过', '进行', '开始', '继续', '首次', '正式', '成功', '进入', '成为',
              '扩大', '增长', '下降', '提升', '上调', '下调', '记录', '伙伴', '生态', '及', '头部', '企业')
BAD_START = ('有限', '股份', '科技', '集团', '公司', '经', '据', '个', '高质量', '高精尖', '高水平',
             '依托', '共建', '者', '年', '亿', '系列', '国内', '海外', '全球', '部分', '多家', '首批', '首个', '由')
BAD_END = ('的', '了', '等', '中', '后', '前', '上', '下', '内', '外', '余', '多', '个', '者', '们', '吗', '呢', '吧',
           '项目', '计划', '报告', '协议', '平台', '系统', '集群', '产能', '能力', '重点', '峰会', '大会', '论坛',
           '年会', '基建', '表示', '表', '记录', '头部', '伙伴', '生态', '增速', '份额', '周报', '日报', '月报', '年报')
STOP_NAMES = {'labs', 'inc', 'corp', 'ltd', 'llc', 'group', 'holdings', 'ai', 'gpu', 'cpu', 'aidc', '重点',
              'ai让', '国产', '国内', '海外', '全球', 'oem', '大型', '中型', '小型'}
TRIM_TAIL = re.compile(r'(签署|签订|达成|宣布|发布|推出|计划|拟|将|已|在|表示|显示|完成|实现|推动|建设|打造|'
                       r'投资|收购|入股).*$')


def _name_like(s) -> bool:
    s = str(s or '').strip()
    if not (2 <= len(s) <= 20):
        return False
    low = s.lower()
    if low in STOP_NAMES or s in STOP_NAMES:
        return False
    if any(b in s for b in BAD_SUBSTR):
        return False
    if s.startswith(BAD_START):
        return False
    if s.endswith(BAD_END):
        return False
    if re.match(r'^\d', s) or re.search(r'\d+(亿|万|元|%|％|年|月|日|家|个)', s):
        return False
    if re.search(r'\d{2,}$', s):
        return False
    if re.match(r'^[a-z]', s):
        return False
    if s.isascii() and len(s) < 3:
        return False
    return True


def _endpoint(s) -> str:
    """去掉抽取时带进来的尾部动词，再判是否像名字。"""
    s = TRIM_TAIL.sub('', str(s or '')).strip()
    s = re.sub(r'(的|了|等)$', '', s).strip()
    return s if _name_like(s) else ''


def _node_ok(t) -> bool:
    if not (3 <= len(t) <= 14) or t in GENERIC:
        return False
    if t.startswith(BAD_START) or any(b in t for b in BAD_SUBSTR):
        return False
    return not re.match(r'^\d', t)


def _known_enterprises(con) -> set[str]:
    known = set()
    for r in con.execute('SELECT name FROM enterprise'):
        name = str(r['name'] or '')
        known.add(_norm(name))
        known.add(_norm(re.sub(r'(有限公司|股份有限公司|有限责任公司|集团|控股)$', '', name)))
    known.discard('')
    return known


def _is_known(name: str, known: set[str]) -> bool:
    n = _norm(name)
    if n in known:
        return True
    if any(n in k or k in n for k in known if len(k) >= 4):
        return True
    # 品牌名（去掉集团/研究院等后缀）出现在任一已知企业全称里，也视为已知
    brand = re.sub(r'(集团|有限公司|股份有限公司|有限责任公司|研究院|实验室)$', '', n)
    if len(brand) >= 2:
        return any(brand in k for k in known)
    return False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _norm(s: str) -> str:
    return re.sub(r'[\s（）()、，,。；;：:]+', '', str(s or '')).lower()


def _items(con, days=60):
    since = (date.today() - timedelta(days=int(days))).isoformat()
    return [dict(r) for r in con.execute('''SELECT i.id,i.title,i.content,i.excerpt,c.summary,c.impact,i.published_date,i.source_domain
                                             FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                             WHERE i.published_date>=?''', (since,))]


def _suggest_node(con, term: str):
    cnt = Counter()
    for l in con.execute('''SELECT l.target_type,l.target_id FROM monitor_link l
                            WHERE l.item_id IN (SELECT id FROM monitor_item WHERE title LIKE ? OR COALESCE(excerpt,"") LIKE ?)''',
                         (f'%{term}%', f'%{term}%')):
        if l['target_type'] == 'chain_node':
            cnt[l['target_id']] += 1
    if not cnt:
        return None, None
    key, _ = cnt.most_common(1)[0]
    r = con.execute('SELECT chain_no,name,short FROM chain_node WHERE key=?', (key,)).fetchone()
    return (key, (r['short'] or r['name'])) if r else (None, None)


def _proposal(con, pid, kind, title, subject, payload, evidence, score):
    # 候选每天重建，但 Agent 已补全的定义/上下游要保留
    row = con.execute('SELECT payload_json FROM monitor_ontology_proposal WHERE id=?', (pid,)).fetchone()
    if row:
        try:
            old = json.loads(row['payload_json'] or '{}')
            if isinstance(old.get('agent'), dict):
                payload = dict(payload, agent=old['agent'])
        except Exception:
            pass
    # 已审阅（accepted/rejected）的提案不被重建覆盖，保留人工结论
    con.execute('''INSERT INTO monitor_ontology_proposal(id,kind,title,subject,payload_json,evidence_json,
                     score,status,created_at,reviewed_at,note)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET title=excluded.title, subject=excluded.subject,
                     payload_json=excluded.payload_json, evidence_json=excluded.evidence_json,
                     score=excluded.score, created_at=excluded.created_at
                   WHERE monitor_ontology_proposal.status='candidate' ''',
                (pid, kind, title[:200], subject[:160], json.dumps(payload, ensure_ascii=False),
                 json.dumps(evidence[:6], ensure_ascii=False), float(score), 'candidate', _now(), None, ''))


def build_entities(con, items) -> int:
    known = _known_enterprises(con)
    seen = defaultdict(list)
    for x in items:
        text = f"{x['title']} {x['summary'] or x['excerpt'] or ''}"
        for m in COMPANY_CN.finditer(text):
            name = m.group(1)
            if not name.startswith(BAD_START) and not any(b in name for b in BAD_SUBSTR):
                seen[name].append(x)
        for m in COMPANY_EN.finditer(text):
            seen[m.group(1)].append(x)
    n = 0
    for name, xs in seen.items():
        if name in GENERIC or len(name) < 4 or _is_known(name, known):
            continue
        sources = {x['source_domain'] for x in xs if x['source_domain']}
        if len(xs) < 2 or len(sources) < 2:
            continue
        key, node = _suggest_node(con, name)
        pid = 'ENT-' + hashlib.sha256(name.encode()).hexdigest()[:12]
        _proposal(con, pid, 'entity', f'新企业：{name}', name,
                  dict(entity_type='enterprise', name=name, suggested_node=key, suggested_node_name=node),
                  [x['id'] for x in xs[:6]], len(xs) + len(sources) * 0.5)
        n += 1
        if n >= 30:
            break
    return n


def build_relations(con, items) -> int:
    seen = defaultdict(list)
    for x in items:
        text = f"{x['title']} {x['summary'] or x['excerpt'] or ''}"
        for pat, rel in REL_PATTERNS:
            for m in pat.finditer(text):
                a, b = _endpoint(m.group(1)), _endpoint(m.group(2))
                if not a or not b or a == b:
                    continue
                seen[(a, b, rel)].append(x)
    n = 0
    for (a, b, rel), xs in seen.items():
        if len(xs) < 2:
            continue
        pid = 'REL-' + hashlib.sha256((a + b + rel).encode()).hexdigest()[:12]
        _proposal(con, pid, 'relation', f'{a} → {b}（{rel}）', f'{a}|{b}',
                  dict(from_name=a, to_name=b, relation=rel, quote=(xs[0].get('summary') or xs[0]['title'])[:200]),
                  [x['id'] for x in xs[:6]], len(xs))
        n += 1
        if n >= 30:
            break
    return n


def build_nodes(con, items) -> int:
    known = {_norm(r['short'] or r['name']) for r in con.execute('SELECT name,short FROM chain_node')}
    firms = _known_enterprises(con)
    known_cache = {}
    counts = Counter()
    examples = defaultdict(list)
    for x in items:
        text = f"{x['title']} {x['summary'] or x['excerpt'] or ''}"
        for m in TECH_SUFFIX.finditer(text):
            t = m.group(1)
            start = m.start(1)
            # 要求词从边界开始，避免把前一个词/动词粘进来
            if start > 0 and re.match(r'[一-鿿]', text[start - 1]):
                continue
            if t not in known_cache:
                known_cache[t] = _is_known(t, firms)
            if _norm(t) in known or known_cache[t] or not _node_ok(t) or t.endswith('大模型'):
                continue
            counts[t] += 1
            if len(examples[t]) < 3:
                examples[t].append(x['title'])
    n = 0
    for term, c in counts.most_common(100):
        if c < 5:
            continue
        key, node = _suggest_node(con, term)
        pid = 'NODE-' + hashlib.sha256(term.encode()).hexdigest()[:12]
        _proposal(con, pid, 'node', f'新链节点候选：{term}', term,
                  dict(name=term, suggested_node=key, suggested_node_name=node, examples=examples[term][:3],
                       definition=f'从监测语料发现的候选环节：{term}；需人工补充定义与上下游位置。'),
                  [], c)
        n += 1
        if n >= 30:
            break
    return n


def build_trends(con, items) -> int:
    recent_since = (date.today() - timedelta(days=30)).isoformat()
    prev_since = (date.today() - timedelta(days=60)).isoformat()
    terms = [r['term'] for r in con.execute("SELECT DISTINCT term FROM monitor_semantic_term WHERE length(term) >= 3")]
    by_prefix = defaultdict(list)
    for t in terms:
        by_prefix[t[:2]].append(t)
    # 按链节点聚合动态文本：一次 JOIN 取回，避免逐条查询
    by_node = defaultdict(list)
    by_id = {x['id']: x for x in items}
    for l in con.execute("""SELECT l.item_id,l.target_id FROM monitor_link l
                            JOIN monitor_item i ON i.id=l.item_id
                            WHERE l.target_type='chain_node' AND i.published_date>=?""",
                         (prev_since,)):
        x = by_id.get(l['item_id'])
        if x:
            by_node[l['target_id']].append(x)
    n = 0
    for key, xs in by_node.items():
        if len(xs) < 5:
            continue
        recent = [x for x in xs if (x['published_date'] or '') >= recent_since]
        prev = [x for x in xs if prev_since <= (x['published_date'] or '') < recent_since]
        if len(recent) < 5:
            continue
        def counts(xs2):
            c = Counter()
            for x in xs2:
                text = f"{x['title']} {x['summary'] or x['excerpt'] or ''}"
                cand = set()
                for bg in {text[i:i + 2] for i in range(max(0, len(text) - 1))}:
                    cand.update(by_prefix.get(bg, ()))
                for t in cand:
                    if t in text:
                        c[t] += 1
            return c
        cr, cp = counts(recent), counts(prev)
        emerging = [t for t, c in cr.items() if c >= 3 and cp.get(t, 0) <= max(1, c * 0.4)]
        main = [t for t, _ in cr.most_common(3)]
        watch = [t for t, c in cp.most_common(3) if cr.get(t, 0) < c * 0.5]
        if not emerging and not watch:
            continue
        r = con.execute('SELECT chain_no,name,short FROM chain_node WHERE key=?', (key,)).fetchone()
        if not r:
            continue
        chain = con.execute('SELECT name FROM roadmap_chain WHERE no=?', (r['chain_no'],)).fetchone()
        chain_name = re.sub(r'产业链$', '', chain['name']) if chain else ''
        node_name = r['short'] or r['name']
        title = f'技术趋势迁移：{node_name}' + (f'（{chain_name}）' if chain_name else '')
        pid = 'TREND-' + hashlib.sha256(key.encode()).hexdigest()[:12]
        _proposal(con, pid, 'trend', title, key,
                  dict(node_key=key, node_name=node_name, chain_no=r['chain_no'], chain_name=chain_name,
                       main=main[:5], emerging=emerging[:5], watch=watch[:5]),
                  [x['id'] for x in recent[:6]], len(recent))
        n += 1
        if n >= 30:
            break
    return n


def build(con, days=60) -> dict:
    # 候选每天重建；先把 Agent 补全结果存下来，重建后按稳定 ID 还原
    saved = {}
    for r in con.execute("SELECT id,payload_json FROM monitor_ontology_proposal WHERE status='candidate'"):
        try:
            p = json.loads(r['payload_json'] or '{}')
            if isinstance(p.get('agent'), dict):
                saved[r['id']] = p['agent']
        except Exception:
            pass
    con.execute("DELETE FROM monitor_ontology_proposal WHERE status='candidate'")
    items = _items(con, days)
    out = dict(entities=build_entities(con, items), relations=build_relations(con, items),
               nodes=build_nodes(con, items), trends=build_trends(con, items))
    for pid, agent in saved.items():
        row = con.execute("SELECT payload_json FROM monitor_ontology_proposal WHERE id=? AND status='candidate'",
                          (pid,)).fetchone()
        if not row:
            continue
        try:
            p = json.loads(row['payload_json'] or '{}')
        except Exception:
            p = {}
        p['agent'] = agent
        con.execute('UPDATE monitor_ontology_proposal SET payload_json=? WHERE id=?',
                    (json.dumps(p, ensure_ascii=False), pid))
    con.commit()
    return dict(items=len(items), **out)


def list_all(con, kind=None, status='candidate', limit=100) -> list[dict]:
    w, args = [], []
    if kind:
        w.append('kind=?'); args.append(kind)
    if status:
        w.append('status=?'); args.append(status)
    where = 'WHERE ' + ' AND '.join(w) if w else ''
    rows = []
    for r in con.execute(f'SELECT * FROM monitor_ontology_proposal {where} ORDER BY score DESC LIMIT ?', args + [int(limit)]):
        d = dict(r)
        for k in ('payload_json', 'evidence_json'):
            try:
                d[k.replace('_json', '')] = json.loads(d.pop(k) or '{}')
            except Exception:
                d[k.replace('_json', '')] = {}
        rows.append(d)
    return rows


def decide(con, pid: str, status: str, note='') -> dict:
    if status not in ('accepted', 'rejected'):
        raise ValueError('status must be accepted/rejected')
    r = con.execute('SELECT * FROM monitor_ontology_proposal WHERE id=?', (pid,)).fetchone()
    if not r:
        raise KeyError(pid)
    con.execute('UPDATE monitor_ontology_proposal SET status=?, note=?, reviewed_at=? WHERE id=?',
                (status, note[:200], _now(), pid))
    if status == 'accepted' and r['kind'] in ('entity', 'node'):
        target_type = 'discovered_entity' if r['kind'] == 'entity' else 'discovered_node'
        con.execute('''INSERT OR REPLACE INTO monitor_semantic_term(term,kind,target_type,target_id,weight,source,version)
                       VALUES(?,?,?,?,?,?,?)''',
                    (r['subject'], 'discovered', target_type, r['subject'], 0.6, 'ontology_evolution', 'evolution_v2'))
    # 提案被接受/驳回时，同步它产生的图边；已审阅的边不被后续 Agent 重建覆盖
    con.execute('UPDATE monitor_ontology_edge SET status=?, reviewed_at=?, note=? WHERE proposal_id=?',
                (status, _now(), note[:200], pid))
    con.commit()
    return dict(id=pid, status=status, kind=r['kind'], title=r['title'])

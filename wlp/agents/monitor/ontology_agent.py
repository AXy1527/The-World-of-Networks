"""ontology_agent.py —— 本体演化 Agent。

职责：
1. 给新链节点补全定义、类别、别名、上下游（使用 LLM，但只允许从该链现有节点里选 key）；
2. 给新实体补全定义、类型、产品和挂接节点；
3. 给关系候选做端点规范化、关系类型归类。

Agent 不直接改平台核心本体：结果写回 monitor_ontology_proposal.payload_json['agent']，
并写入 monitor_ontology_edge（proposed）。人工接受后边变 accepted；高置信度可由配置自动接受。
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone

from . import config
from . import ontology_evolution as OE

SYS = '''你是 AI 产业链本体编辑 Agent。你的工作是补全链节点定义和上下游，或规范化实体/关系候选。
规则：
1. 只能使用用户给出的链节点 key，不得发明 key；
2. 上下游必须有产业逻辑，不确定就留空；
3. 只输出 JSON，不要输出解释性文字。'''

REL_TYPES = {'供应', '合作', '投资', '竞争', '子公司', '其他'}
CATEGORIES = {'上游', '中游', '下游', '支撑', '应用', '待定'}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _llm(llm, con):
    if llm is not None and hasattr(llm, 'cfg'):
        from .gateway import Gateway
        if not isinstance(llm, Gateway):
            return Gateway(con, llm)
    return llm


def _agent_cfg():
    return config().get('ontology_agent') or {}


def _evidence(prop, limit=5):
    return [str(x) for x in (prop.get('evidence') or [])][:limit]


def _examples(con, ids, limit=6):
    if not ids:
        return []
    marks = ','.join('?' * len(ids))
    return [dict(r) for r in con.execute(
        f'SELECT id,title,published_date FROM monitor_item WHERE id IN ({marks}) ORDER BY published_date DESC LIMIT ?',
        ids + [int(limit)])]


def _chain_context(con, prop):
    payload = prop.get('payload') or {}
    chain_no = None
    key = payload.get('suggested_node')
    if key:
        r = con.execute('SELECT chain_no FROM chain_node WHERE key=?', (key,)).fetchone()
        if r:
            chain_no = r['chain_no']
    ids = _evidence(prop, 10)
    if chain_no is None and ids:
        marks = ','.join('?' * len(ids))
        r = con.execute(f'''SELECT l.target_id,COUNT(*) n FROM monitor_link l
                            WHERE l.item_id IN ({marks}) AND l.target_type='chain'
                            GROUP BY l.target_id ORDER BY n DESC LIMIT 1''', ids).fetchone()
        if r:
            try:
                chain_no = int(r['target_id'])
            except Exception:
                chain_no = None
    # 已有 Agent 图边的节点：用边的对端节点反推所在链，便于补定义
    if chain_no is None and prop.get('id'):
        e = con.execute("SELECT to_id FROM monitor_ontology_edge WHERE proposal_id=? AND to_type='chain_node' LIMIT 1",
                        (prop['id'],)).fetchone()
        if e:
            r = con.execute('SELECT chain_no FROM chain_node WHERE key=?', (e['to_id'],)).fetchone()
            if r:
                chain_no = r['chain_no']
    if chain_no is None:
        return None
    chain = con.execute('SELECT no,name,board,track FROM roadmap_chain WHERE no=?', (chain_no,)).fetchone()
    if not chain:
        return None
    nodes = [dict(r) for r in con.execute(
        'SELECT key,name,short,category,idx,share FROM chain_node WHERE chain_no=? ORDER BY idx LIMIT ?',
        (chain_no, int(_agent_cfg().get('max_context_nodes') or 50)))]
    return dict(chain=dict(chain), nodes=nodes)


def _pick_nodes(raw, allowed):
    out = []
    seen = set()
    for x in raw or []:
        if not isinstance(x, dict):
            continue
        k = str(x.get('key') or '').strip()
        if k not in allowed or k in seen:
            continue
        seen.add(k)
        out.append(dict(key=k, name=allowed[k]['short'] or allowed[k]['name'],
                        reason=str(x.get('reason') or '')[:160]))
        if len(out) >= 3:
            break
    return out


def _put_edge(con, pid, from_type, from_id, from_name, to_type, to_id, to_name,
              relation, source, confidence, evidence):
    eid = 'OE-' + hashlib.sha256(f'{pid}|{from_id}|{relation}|{to_id}'.encode()).hexdigest()[:12]
    con.execute('''INSERT INTO monitor_ontology_edge(id,from_type,from_id,from_name,to_type,to_id,to_name,
                     relation,source,proposal_id,confidence,evidence_json,status,created_at,reviewed_at,note)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET from_name=excluded.from_name,to_name=excluded.to_name,
                     confidence=excluded.confidence,evidence_json=excluded.evidence_json,
                     created_at=excluded.created_at
                   WHERE monitor_ontology_edge.status='proposed' ''',
                (eid, from_type, str(from_id), from_name[:160], to_type, str(to_id), to_name[:160],
                 relation, source, pid, float(confidence or 0), json.dumps(evidence[:6], ensure_ascii=False),
                 'proposed', _now(), None, ''))
    return eid


def _save_agent(con, prop, agent):
    payload = dict(prop.get('payload') or {})
    payload['agent'] = agent
    con.execute('UPDATE monitor_ontology_proposal SET payload_json=? WHERE id=?',
                (json.dumps(payload, ensure_ascii=False), prop['id']))


def _maybe_accept(con, prop, agent, auto_accept, min_evidence):
    if auto_accept is None or float(agent.get('confidence') or 0) < float(auto_accept):
        return False
    if len(prop.get('evidence') or []) < int(min_evidence or 0):
        return False
    OE.decide(con, prop['id'], 'accepted', note='agent:auto')
    return True


def enrich_node(con, llm, prop, auto_accept=None):
    ctx = _chain_context(con, prop)
    if not ctx:
        return None
    name = prop.get('subject') or (prop.get('payload') or {}).get('name') or ''
    ex = _examples(con, _evidence(prop), 6)
    allowed = {x['key']: x for x in ctx['nodes']}
    lines = '\n'.join(f"- {x['key']} | {x['name']} | {x['short'] or ''} | {x['category'] or ''} | idx={x['idx']}"
                      for x in ctx['nodes'])
    facts = '\n'.join(f"- [{x['id']}] {x['title']}" for x in ex) or '- 无'
    user = f'''任务：为新链节点候选补全定义和上下游。
候选节点：{name}
所在链：{ctx['chain']['no']} {ctx['chain']['name']}
证据动态：
{facts}
该链现有节点（上下游只能从这份清单选 key）：
{lines}
输出 JSON：
{{"definition":"80-160字，说明它是什么、解决什么问题、在产业链中承担什么功能",
 "category":"上游|中游|下游|支撑|应用",
 "aliases":["别名1"],
 "upstream":[{{"key":"节点key","reason":"为什么是上游"}}],
 "downstream":[{{"key":"节点key","reason":"为什么是下游"}}],
 "confidence":0.0,
 "rationale":"简短理由"}}'''
    res = llm.chat('monitor_ontology_curator.v1', [dict(role='system', content=SYS),
                                                   dict(role='user', content=user)],
                   tier='deep', json_mode=True, max_tokens=1800)
    d = res.get('data') if isinstance(res.get('data'), dict) else {}
    definition = str(d.get('definition') or '').strip()[:400]
    if not definition:
        return None
    category = str(d.get('category') or '待定')
    if category not in CATEGORIES:
        category = '待定'
    agent = dict(definition=definition, category=category,
                 aliases=[str(x)[:40] for x in (d.get('aliases') or [])][:6],
                 upstream=_pick_nodes(d.get('upstream'), allowed),
                 downstream=_pick_nodes(d.get('downstream'), allowed),
                 confidence=max(0.0, min(1.0, float(d.get('confidence') or 0.5))),
                 rationale=str(d.get('rationale') or '')[:200], model=res.get('model') or '',
                 enriched_at=_now())
    _save_agent(con, prop, agent)
    ev = _evidence(prop, 6)
    for x in agent['upstream']:
        _put_edge(con, prop['id'], 'proposal', prop['id'], name, 'chain_node', x['key'], x['name'],
                  '上游', 'agent_node', agent['confidence'], ev)
    for x in agent['downstream']:
        _put_edge(con, prop['id'], 'proposal', prop['id'], name, 'chain_node', x['key'], x['name'],
                  '下游', 'agent_node', agent['confidence'], ev)
    auto = _maybe_accept(con, prop, agent, auto_accept, _agent_cfg().get('min_evidence') or 2)
    return dict(id=prop['id'], kind='node', confidence=agent['confidence'], auto=auto,
                upstream=len(agent['upstream']), downstream=len(agent['downstream']))


def enrich_entity(con, llm, prop, auto_accept=None):
    payload = prop.get('payload') or {}
    name = prop.get('subject') or payload.get('name') or ''
    ex = _examples(con, _evidence(prop), 5)
    ids = _evidence(prop, 10)
    ctx = _chain_context(con, dict(prop, payload=dict(payload, suggested_node=payload.get('suggested_node'))))
    nodes = ctx['nodes'] if ctx else []
    allowed = {x['key']: x for x in nodes}
    lines = '\n'.join(f"- {x['key']} | {x['name']} | {x['short'] or ''}" for x in nodes) or '- 无可选链节点'
    facts = '\n'.join(f"- [{x['id']}] {x['title']}" for x in ex) or '- 无'
    user = f'''任务：为新实体候选补全定义，并判断它在产业链中的位置。
候选实体：{name}
证据动态：
{facts}
可选链节点（suggested_node 只能从这里选，或留空）：
{lines}
输出 JSON：
{{"definition":"60-120字，说明它是什么、主要产品/方向","entity_type":"企业|研究院|实验室|机构|其他",
 "main_products":["产品1"],"suggested_node":"链节点key 或 空字符串",
 "confidence":0.0,"rationale":"简短理由"}}'''
    res = llm.chat('monitor_ontology_curator.v1', [dict(role='system', content=SYS),
                                                   dict(role='user', content=user)],
                   tier='deep', json_mode=True, max_tokens=1200)
    d = res.get('data') if isinstance(res.get('data'), dict) else {}
    definition = str(d.get('definition') or '').strip()[:300]
    if not definition:
        return None
    node_key = str(d.get('suggested_node') or '').strip()
    if node_key not in allowed:
        node_key = ''
    agent = dict(definition=definition, entity_type=str(d.get('entity_type') or '其他')[:20],
                 main_products=[str(x)[:40] for x in (d.get('main_products') or [])][:6],
                 suggested_node=node_key,
                 suggested_node_name=(allowed[node_key]['short'] or allowed[node_key]['name']) if node_key else '',
                 confidence=max(0.0, min(1.0, float(d.get('confidence') or 0.5))),
                 rationale=str(d.get('rationale') or '')[:200], model=res.get('model') or '',
                 enriched_at=_now())
    _save_agent(con, prop, agent)
    if node_key:
        a = allowed[node_key]
        _put_edge(con, prop['id'], 'proposal', prop['id'], name, 'chain_node', node_key,
                  a['short'] or a['name'], '属于', 'agent_entity', agent['confidence'], _evidence(prop, 6))
    auto = _maybe_accept(con, prop, agent, auto_accept, _agent_cfg().get('min_evidence') or 2)
    return dict(id=prop['id'], kind='entity', confidence=agent['confidence'], auto=auto,
                suggested_node=node_key)


def _match_enterprise(con, name):
    n = OE._norm(name)
    if not n:
        return None
    best = None
    for r in con.execute('SELECT code,name FROM enterprise WHERE name LIKE ? LIMIT 20', (f'%{name[:12]}%',)):
        full = OE._norm(r['name'])
        if n in full or full in n:
            score = len(set(n) & set(full))
            if best is None or score > best[0]:
                best = (score, dict(r))
    return best[1] if best else None


def enrich_relation(con, llm, prop, auto_accept=None):
    payload = prop.get('payload') or {}
    a, b, rel = payload.get('from_name') or '', payload.get('to_name') or '', payload.get('relation') or ''
    ex = _examples(con, _evidence(prop), 5)
    facts = '\n'.join(f"- [{x['id']}] {x['title']}" for x in ex) or '- 无'
    ea, eb = _match_enterprise(con, a), _match_enterprise(con, b)
    known = []
    if ea:
        known.append(f'- {a} → 企业库：{ea["name"]}（{ea["code"]}）')
    if eb:
        known.append(f'- {b} → 企业库：{eb["name"]}（{eb["code"]}）')
    user = f'''任务：规范化一条企业关系候选。
候选关系：{a} → {b}（原类型：{rel}）
原文引句：{payload.get('quote') or ''}
证据动态：
{facts}
平台企业库匹配：
{chr(10).join(known) or '- 无'}
输出 JSON：
{{"from_name":"规范名","to_name":"规范名","relation":"供应|合作|投资|竞争|子公司|其他",
 "direction":"from_to|to_from|bidirectional","confidence":0.0,"rationale":"简短理由"}}'''
    res = llm.chat('monitor_ontology_curator.v1', [dict(role='system', content=SYS),
                                                   dict(role='user', content=user)],
                   tier='deep', json_mode=True, max_tokens=900)
    d = res.get('data') if isinstance(res.get('data'), dict) else {}
    fa = str(d.get('from_name') or a)[:80]
    fb = str(d.get('to_name') or b)[:80]
    rtype = str(d.get('relation') or rel)
    if rtype not in REL_TYPES:
        rtype = rel if rel in REL_TYPES else '其他'
    if str(d.get('direction') or '') == 'to_from':
        fa, fb = fb, fa
    margin = float(d.get('confidence') or 0.5)
    agent = dict(from_name=fa, to_name=fb, relation=rtype,
                 direction=str(d.get('direction') or 'from_to')[:20],
                 confidence=max(0.0, min(1.0, margin)),
                 rationale=str(d.get('rationale') or '')[:200], model=res.get('model') or '',
                 enriched_at=_now())
    _save_agent(con, prop, agent)
    mfa, mfb = _match_enterprise(con, fa), _match_enterprise(con, fb)
    from_type, from_id = ('enterprise', mfa['code']) if mfa else ('entity', OE._norm(fa))
    to_type, to_id = ('enterprise', mfb['code']) if mfb else ('entity', OE._norm(fb))
    _put_edge(con, prop['id'], from_type, from_id, mfa['name'] if mfa else fa,
              to_type, to_id, mfb['name'] if mfb else fb, rtype, 'agent_relation', agent['confidence'],
              _evidence(prop, 6))
    auto = _maybe_accept(con, prop, agent, auto_accept, _agent_cfg().get('min_evidence') or 2)
    return dict(id=prop['id'], kind='relation', confidence=agent['confidence'], auto=auto,
                relation=rtype, from_name=fa, to_name=fb)


def run(con, llm=None, max_nodes=None, max_relations=None, max_entities=None,
        auto_accept=None, force=False) -> dict:
    llm = _llm(llm, con)
    cfg = _agent_cfg()
    if cfg.get('enabled') is False:
        return dict(skipped='disabled')
    if not llm or not getattr(llm, 'available', False):
        return dict(skipped='llm_unavailable')
    if auto_accept is None:
        auto_accept = cfg.get('auto_accept')
    if auto_accept is None:
        auto_accept = 0.9
    max_nodes = int(max_nodes if max_nodes is not None else (cfg.get('max_nodes_per_run') or 8))
    max_relations = int(max_relations if max_relations is not None else (cfg.get('max_relations_per_run') or 8))
    max_entities = int(max_entities if max_entities is not None else (cfg.get('max_entities_per_run') or 5))
    out = dict(nodes=0, relations=0, entities=0, auto=0, skipped=0, failed=0)
    plural = {'node': 'nodes', 'entity': 'entities', 'relation': 'relations'}
    for kind, fn, limit in (('node', enrich_node, max_nodes),
                            ('entity', enrich_entity, max_entities),
                            ('relation', enrich_relation, max_relations)):
        rows = [dict(r) for r in con.execute(
            'SELECT * FROM monitor_ontology_proposal WHERE kind=? AND status=\'candidate\' ORDER BY score DESC LIMIT ?',
            (kind, max(limit * 3, limit)))]
        done = 0
        for r in rows:
            try:
                r['payload'] = json.loads(r.get('payload_json') or '{}')
                r['evidence'] = json.loads(r.get('evidence_json') or '[]')
            except Exception:
                r['payload'], r['evidence'] = {}, []
            if not force and isinstance(r['payload'].get('agent'), dict):
                out['skipped'] += 1
                continue
            try:
                res = fn(con, llm, r, auto_accept=auto_accept)
            except Exception:
                res = None
            if res:
                out[plural[kind]] += 1
                out['auto'] += 1 if res.get('auto') else 0
                done += 1
            else:
                out['failed'] += 1
            if done >= limit:
                break
    con.commit()
    return out


def list_edges(con, status='accepted', relation=None, limit=500):
    w, args = [], []
    if status and status != 'all':
        w.append('status=?'); args.append(status)
    if relation:
        w.append('relation=?'); args.append(relation)
    where = ('WHERE ' + ' AND '.join(w)) if w else ''
    rows = []
    for r in con.execute(f'SELECT * FROM monitor_ontology_edge {where} ORDER BY confidence DESC, created_at DESC LIMIT ?',
                         args + [int(limit)]):
        d = dict(r)
        try:
            d['evidence'] = json.loads(d.pop('evidence_json') or '[]')
        except Exception:
            d['evidence'] = []
        d['from_key'] = f"{d['from_type']}:{d['from_id']}"
        d['to_key'] = f"{d['to_type']}:{d['to_id']}"
        rows.append(d)
    return rows


def graph(con, status='accepted', limit=500):
    edges = list_edges(con, status=status, limit=limit)
    nodes = {}
    for e in edges:
        nodes.setdefault(e['from_key'], dict(key=e['from_key'], type=e['from_type'], id=e['from_id'],
                                             name=e['from_name']))
        nodes.setdefault(e['to_key'], dict(key=e['to_key'], type=e['to_type'], id=e['to_id'],
                                           name=e['to_name']))
    if status and status != 'all':
        props = [dict(r) for r in con.execute(
            "SELECT id,kind,subject,title,payload_json,status FROM monitor_ontology_proposal "
            "WHERE status=? ORDER BY score DESC LIMIT ?", (status, int(limit)))]
    else:
        props = [dict(r) for r in con.execute(
            "SELECT id,kind,subject,title,payload_json,status FROM monitor_ontology_proposal "
            "ORDER BY score DESC LIMIT ?", (int(limit),))]
    for p in props:
        try:
            payload = json.loads(p.get('payload_json') or '{}')
        except Exception:
            payload = {}
        agent = payload.get('agent') or {}
        key = f"proposal:{p['id']}"
        nodes.setdefault(key, dict(key=key, type='proposal', id=p['id'], kind=p['kind'],
                                   name=p.get('subject') or p.get('title') or '',
                                   definition=agent.get('definition') or '',
                                   category=agent.get('category') or '',
                                   upstream=agent.get('upstream') or [],
                                   downstream=agent.get('downstream') or [],
                                   status=p.get('status')))
    by_status = {}
    for e in edges:
        by_status[e['status']] = by_status.get(e['status'], 0) + 1
    by_relation = {}
    for e in edges:
        by_relation[e['relation']] = by_relation.get(e['relation'], 0) + 1
    return dict(nodes=sorted(nodes.values(), key=lambda x: (x['type'], x['name'])),
                edges=edges, summary=dict(edges=len(edges), nodes=len(nodes),
                                          by_status=by_status, by_relation=by_relation))


def _proposal_chain(con, prop, payload):
    """提案最可能属于哪条链：Agent 建议节点 → 提案建议节点 → 证据链链接。"""
    agent = payload.get('agent') or {}
    key = agent.get('suggested_node') or payload.get('suggested_node')
    if key:
        r = con.execute('SELECT chain_no FROM chain_node WHERE key=?', (key,)).fetchone()
        if r:
            return r['chain_no'], key
    ctx = _chain_context(con, prop)
    if ctx:
        return ctx['chain']['no'], key
    return None, key


def _node_id(chain_no, key):
    return f'chain:{chain_no}:node:{key}'


def visual_graph(con, status='all', max_chains=8, max_edges=160, chain=None):
    """可视化数据：现有链节点（按链分组）+ 待审/已入图的新节点 + Agent 上下游/属于/企业关系边。

    新节点标 existing=False，前端用浅色/虚线区分；现有链节点 existing=True。
    """
    statuses = ['candidate', 'accepted'] if status in (None, '', 'all') else [status]
    marks = ','.join('?' * len(statuses))
    edge_statuses = ['proposed', 'accepted'] if status in (None, '', 'all') else (
        ['accepted'] if status == 'accepted' else ['proposed'])
    emarks = ','.join('?' * len(edge_statuses))
    props = [dict(r) for r in con.execute(
        f"SELECT * FROM monitor_ontology_proposal WHERE kind IN ('node','entity') AND status IN ({marks}) "
        f"ORDER BY score DESC LIMIT 200", statuses)]
    edge_by_prop = defaultdict(list)
    for e in con.execute(
            f"SELECT * FROM monitor_ontology_edge WHERE proposal_id IS NOT NULL AND status IN ({emarks})",
            edge_statuses):
        edge_by_prop[e['proposal_id']].append(dict(e))
    chain_props = defaultdict(list)
    unresolved = 0
    unenriched = 0
    for p in props:
        try:
            payload = json.loads(p.get('payload_json') or '{}')
        except Exception:
            payload = {}
        p['payload'] = payload
        has_agent = isinstance(payload.get('agent'), dict) and bool(payload.get('agent'))
        if not has_agent and not edge_by_prop.get(p['id']) and p.get('status') != 'accepted':
            unenriched += 1
            continue
        chain_no, suggested = _proposal_chain(con, p, payload)
        p['chain_no'], p['suggested'] = chain_no, suggested
        if chain_no is None:
            unresolved += 1
            continue
        chain_props[chain_no].append(p)
    if chain:
        try:
            chain_nos = [int(chain)]
        except Exception:
            chain_nos = []
    else:
        chain_nos = sorted(chain_props, key=lambda no: (-len(chain_props[no]), no))[:int(max_chains)]
    nodes, edges, chains = [], [], []
    seen = {}

    def add_node(n):
        if n['id'] not in seen:
            seen[n['id']] = n
            nodes.append(n)
        return seen[n['id']]

    for no in chain_nos:
        ch = con.execute('SELECT no,name,board,track FROM roadmap_chain WHERE no=?', (no,)).fetchone()
        if not ch:
            continue
        group = f'chain:{no}'
        cnodes = [dict(r) for r in con.execute(
            'SELECT key,name,short,category,idx,share FROM chain_node WHERE chain_no=? ORDER BY idx', (no,))]
        node_keys = {c['key'] for c in cnodes}
        chains.append(dict(dict(ch), group=group, node_count=len(cnodes), new_count=len(chain_props[no])))
        for c in cnodes:
            add_node(dict(id=_node_id(no, c['key']), type='chain_node', name=c['short'] or c['name'],
                          full=c['name'], category=c['category'] or '待定', idx=int(c['idx'] or 0),
                          share=c.get('share'), chain_no=no, group=group, existing=True, status='existing'))
        for a, b in zip(cnodes, cnodes[1:]):
            edges.append(dict(id=f'seq:{no}:{a["key"]}:{b["key"]}', source=_node_id(no, a['key']),
                              target=_node_id(no, b['key']), relation='链序', kind='chain_seq',
                              status='existing'))
        for p in chain_props[no]:
            pid = f'proposal:{p["id"]}'
            agent = p['payload'].get('agent') or {}
            try:
                evidence = json.loads(p.get('evidence_json') or '[]')[:3]
            except Exception:
                evidence = []
            add_node(dict(id=pid, pid=p['id'], type='new_node' if p['kind'] == 'node' else 'new_entity',
                          name=p.get('subject') or p.get('title') or '', kind=p['kind'],
                          status=p.get('status'), existing=False, group=group, chain_no=no,
                          definition=agent.get('definition') or '', category=agent.get('category') or '',
                          confidence=agent.get('confidence'), score=p.get('score'),
                          suggested=p.get('suggested'), agent=agent, examples=evidence,
                          note=p.get('note') or ''))
            stored = edge_by_prop.get(p['id'], [])
            if p['kind'] == 'node':
                used = False
                for e in stored:
                    if e['relation'] in ('上游', '下游') and e['to_id'] in node_keys:
                        edges.append(dict(id=e['id'], source=pid, target=_node_id(no, e['to_id']),
                                          relation=e['relation'],
                                          kind='upstream' if e['relation'] == '上游' else 'downstream',
                                          status=e['status'], confidence=e.get('confidence')))
                        used = True
                if not used:
                    for direction, label in (('upstream', '上游'), ('downstream', '下游')):
                        for x in agent.get(direction) or []:
                            if not x.get('key') or x['key'] not in node_keys:
                                continue
                            edges.append(dict(id=f'{p["id"]}:{direction}:{x["key"]}', source=pid,
                                              target=_node_id(no, x['key']), relation=label,
                                              kind=direction, status=p.get('status'),
                                              confidence=agent.get('confidence')))
                    if not (agent.get('upstream') or agent.get('downstream')) and p.get('suggested'):
                        edges.append(dict(id=f'{p["id"]}:suggest', source=pid,
                                          target=_node_id(no, p['suggested']), relation='候选挂接',
                                          kind='candidate_link', status=p.get('status'),
                                          confidence=agent.get('confidence')))
            else:
                used = False
                for e in stored:
                    if e['relation'] == '属于' and e['to_id'] in node_keys:
                        edges.append(dict(id=e['id'], source=pid, target=_node_id(no, e['to_id']),
                                          relation='属于', kind='belongs', status=e['status'],
                                          confidence=e.get('confidence')))
                        used = True
                if not used:
                    key = agent.get('suggested_node') or p.get('suggested')
                    if key and key in node_keys:
                        edges.append(dict(id=f'{p["id"]}:belongs', source=pid,
                                          target=_node_id(no, key), relation='属于', kind='belongs',
                                          status=p.get('status'), confidence=agent.get('confidence')))
    # 企业关系单独成簇；单链视图不混入
    rel_rows = [] if chain else [dict(r) for r in con.execute(
        f"SELECT * FROM monitor_ontology_edge WHERE source='agent_relation' AND status IN ({emarks}) "
        f"ORDER BY confidence DESC LIMIT ?", edge_statuses + [int(max_edges)])]
    for e in rel_rows:
        for side in ('from', 'to'):
            eid = f"entity:{e[side + '_type']}:{e[side + '_id']}"
            add_node(dict(id=eid, type='entity', name=e[side + '_name'], existing=False,
                          group='relations', status=e['status'], entity_type=e[side + '_type'],
                          definition='', confidence=e.get('confidence')))
        edges.append(dict(id=e['id'], source=f"entity:{e['from_type']}:{e['from_id']}",
                          target=f"entity:{e['to_type']}:{e['to_id']}", relation=e['relation'],
                          kind='relation', status=e['status'], confidence=e.get('confidence'),
                          proposal_id=e.get('proposal_id')))
    return dict(chains=chains, nodes=nodes, edges=edges,
                summary=dict(chains=len(chains), nodes=len(nodes), edges=len(edges),
                             new_nodes=sum(1 for n in nodes if not n['existing']),
                             existing_nodes=sum(1 for n in nodes if n['existing']),
                             unresolved=unresolved, unenriched=unenriched))


def focus_graph(con, pid, status='all'):
    """单个新增本体项的局部图：只返回该链节点 + 选中项 + 它的上下游/属于/关系边。

    页面上先看左侧文字列表，选中一项后再调用这里，避免一次渲染全部新增项。
    """
    r = con.execute('SELECT * FROM monitor_ontology_proposal WHERE id=?', (pid,)).fetchone()
    if not r:
        return dict(focus=None, nodes=[], edges=[], chains=[], summary=dict(nodes=0, edges=0))
    p = dict(r)
    try:
        payload = json.loads(p.get('payload_json') or '{}')
    except Exception:
        payload = {}
    agent = payload.get('agent') or {}
    try:
        evidence = json.loads(p.get('evidence_json') or '[]')[:5]
    except Exception:
        evidence = []
    nodes, edges, chains = [], [], []
    seen = set()

    def add(n):
        if n['id'] not in seen:
            seen.add(n['id'])
            nodes.append(n)

    base_id = f'proposal:{pid}'
    if p['kind'] != 'relation':
        add(dict(id=base_id, pid=pid,
                 type='new_node' if p['kind'] == 'node' else 'new_entity',
                 name=p.get('subject') or p.get('title') or '', kind=p['kind'], status=p.get('status'),
                 existing=False, group='focus', definition=agent.get('definition') or '',
                 category=agent.get('category') or '', confidence=agent.get('confidence'),
                 score=p.get('score'), agent=agent, examples=evidence, note=p.get('note') or ''))
    if p['kind'] in ('node', 'entity'):
        chain_no, suggested = _proposal_chain(con, p, payload)
        if chain_no:
            ch = con.execute('SELECT no,name,board,track FROM roadmap_chain WHERE no=?', (chain_no,)).fetchone()
            cnodes = [dict(x) for x in con.execute(
                'SELECT key,name,short,category,idx,share FROM chain_node WHERE chain_no=? ORDER BY idx', (chain_no,))]
            if ch and cnodes:
                group = f'chain:{chain_no}'
                keys = {c['key'] for c in cnodes}
                for n in nodes:
                    if n['id'] == base_id:
                        n['group'] = group
                chains.append(dict(dict(ch), group=group, node_count=len(cnodes), new_count=1))
                for c in cnodes:
                    add(dict(id=_node_id(chain_no, c['key']), type='chain_node',
                             name=c['short'] or c['name'], full=c['name'], category=c['category'] or '待定',
                             idx=int(c['idx'] or 0), share=c.get('share'), chain_no=chain_no,
                             group=group, existing=True, status='existing'))
                for a, b in zip(cnodes, cnodes[1:]):
                    edges.append(dict(id=f'seq:{chain_no}:{a["key"]}:{b["key"]}',
                                      source=_node_id(chain_no, a['key']), target=_node_id(chain_no, b['key']),
                                      relation='链序', kind='chain_seq', status='existing'))
                stored = [dict(e) for e in con.execute(
                    "SELECT * FROM monitor_ontology_edge WHERE proposal_id=? AND status IN ('proposed','accepted')",
                    (pid,))]
                used = False
                for e in stored:
                    if e['to_type'] == 'chain_node' and e['to_id'] in keys:
                        kind = ('upstream' if e['relation'] == '上游' else
                                'downstream' if e['relation'] == '下游' else
                                'belongs' if e['relation'] == '属于' else 'candidate_link')
                        edges.append(dict(id=e['id'], source=base_id, target=_node_id(chain_no, e['to_id']),
                                          relation=e['relation'], kind=kind, status=e['status'],
                                          confidence=e.get('confidence')))
                        used = True
                if not used:
                    for direction, label in (('upstream', '上游'), ('downstream', '下游')):
                        for x in agent.get(direction) or []:
                            if x.get('key') in keys:
                                edges.append(dict(id=f'{pid}:{direction}:{x["key"]}', source=base_id,
                                                  target=_node_id(chain_no, x['key']), relation=label,
                                                  kind=direction, status=p.get('status'),
                                                  confidence=agent.get('confidence')))
                                used = True
                    key = agent.get('suggested_node') or suggested
                    if not used and key in keys:
                        edges.append(dict(id=f'{pid}:belongs', source=base_id,
                                          target=_node_id(chain_no, key),
                                          relation='属于' if p['kind'] == 'entity' else '候选挂接',
                                          kind='belongs' if p['kind'] == 'entity' else 'candidate_link',
                                          status=p.get('status'), confidence=agent.get('confidence')))
    if p['kind'] == 'relation' or (p['kind'] in ('node', 'entity') and not chains):
        rows = [dict(e) for e in con.execute(
            "SELECT * FROM monitor_ontology_edge WHERE proposal_id=? AND source='agent_relation' "
            "AND status IN ('proposed','accepted')", (pid,))]
        if rows:
            for e in rows:
                fid = f"entity:{e['from_type']}:{e['from_id']}"
                tid = f"entity:{e['to_type']}:{e['to_id']}"
                add(dict(id=fid, type='entity', name=e['from_name'], existing=False, group='relations',
                         status=e['status'], entity_type=e['from_type'], definition='',
                         confidence=e.get('confidence')))
                add(dict(id=tid, type='entity', name=e['to_name'], existing=False, group='relations',
                         status=e['status'], entity_type=e['to_type'], definition='',
                         confidence=e.get('confidence')))
                edges.append(dict(id=e['id'], source=fid, target=tid, relation=e['relation'],
                                  kind='relation', status=e['status'], confidence=e.get('confidence'),
                                  proposal_id=pid))
        elif p['kind'] == 'relation':
            fa = agent.get('from_name') or payload.get('from_name') or ''
            fb = agent.get('to_name') or payload.get('to_name') or ''
            if fa and fb:
                fid = f"entity:entity:{OE._norm(fa)}"
                tid = f"entity:entity:{OE._norm(fb)}"
                add(dict(id=fid, type='entity', name=fa, existing=False, group='relations',
                         status=p.get('status'), definition='', confidence=agent.get('confidence')))
                add(dict(id=tid, type='entity', name=fb, existing=False, group='relations',
                         status=p.get('status'), definition='', confidence=agent.get('confidence')))
                edges.append(dict(id=f'{pid}:relation', source=fid, target=tid,
                                  relation=agent.get('relation') or payload.get('relation') or '关系',
                                  kind='relation', status=p.get('status'),
                                  confidence=agent.get('confidence'), proposal_id=pid))
    return dict(focus=dict(id=pid, kind=p['kind'], title=p.get('title'), status=p.get('status'),
                           agent=agent, evidence=evidence),
                nodes=nodes, edges=edges, chains=chains,
                summary=dict(nodes=len(nodes), edges=len(edges), chains=len(chains),
                             chain_nodes=sum(1 for n in nodes if n['existing'])))

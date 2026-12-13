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

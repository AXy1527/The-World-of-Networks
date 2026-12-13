"""semantic.py —— 监测语义层：术语/别名、指标口径、版本。

这一层不复制数据，只给平台本体对象建立可检索的“监测语义”：
链、链节点、产业节点、企业、类别、事件类型、指标定义。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from wlp.util import canon, digest
from . import aliases, config


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _clean_name(name: str) -> str:
    s = re.sub(r'[（(].*?[）)]', '', str(name or '')).strip()
    return s or str(name or '').strip()


def _add(out: list, term: str, kind: str, target_type: str, target_id, weight=1.0, source='ontology'):
    term = re.sub(r'\s+', ' ', str(term or '')).strip()
    if len(term) < 2:
        return
    out.append(dict(term=term, kind=kind, target_type=target_type, target_id=str(target_id or ''),
                    weight=float(weight), source=source))


def _terms(con) -> list[dict]:
    out = []
    for r in con.execute('SELECT no,name,board,track FROM roadmap_chain ORDER BY no'):
        short = re.sub(r'产业链$', '', r['name']).strip()
        _add(out, r['name'], 'chain', 'chain', r['no'], 2.0)
        _add(out, short, 'chain', 'chain', r['no'], 2.0)
        _add(out, r['track'], 'track', 'track', r['track'], 1.0)
        _add(out, r['board'], 'board', 'board', r['board'], 0.8)
    for r in con.execute('SELECT key,chain_no,name,short,category FROM chain_node'):
        _add(out, r['short'] or _clean_name(r['name']), 'chain_node', 'chain_node', r['key'], 1.5)
        _add(out, _clean_name(r['name']), 'chain_node', 'chain_node', r['key'], 1.2)
    for r in con.execute('SELECT code,name FROM industry_node WHERE level<=4'):
        _add(out, r['name'], 'industry_node', 'industry_node', r['code'], 1.2 if r['code'].count('.') <= 2 else 0.8)
    for r in con.execute('SELECT code,name,province FROM enterprise'):
        short = _clean_name(r['name'])
        _add(out, short, 'enterprise', 'enterprise', r['code'], 1.0)
        stripped = re.sub(r'(有限公司|股份有限公司|有限责任公司|集团|控股)$', '', short).strip()
        if stripped != short:
            _add(out, stripped, 'enterprise_alias', 'enterprise', r['code'], 0.8)
    for c in (config().get('classification') or {}).get('categories') or []:
        _add(out, c, 'category', 'category', c, 1.0)
    # 英文/全球别名
    for name, en in (aliases().get('chains') or {}).items():
        row = con.execute('SELECT no FROM roadmap_chain WHERE name=? OR name LIKE ? LIMIT 1',
                          (name + '产业链', re.sub(r'产业链$', '', name) + '%')).fetchone()
        if row:
            _add(out, en, 'chain_alias', 'chain', row['no'], 0.9, 'aliases')
    for name, en in (aliases().get('enterprises') or {}).items():
        row = con.execute('SELECT code FROM enterprise WHERE name LIKE ? LIMIT 1', (f'%{name}%',)).fetchone()
        if row:
            _add(out, en, 'enterprise_alias', 'enterprise', row['code'], 0.8, 'aliases')
    return out


METRICS = [
    dict(key='impact', label='影响力', unit='1-10',
         definition='模型按统一 rubric 对动态产业重要性的评分；种子条目的分来自老师报告，不参与自动评分。',
         formula='LLM：8-10 全球级拐点/重大管制/头部突破；6-7 重要进展；4-5 常规；1-3 低信号'),
    dict(key='coverage', label='覆盖', unit='个',
         definition='近 30 天有动态挂接的产业链/链节点/企业数量。',
         formula='COUNT(DISTINCT monitor_link.target_id) WHERE target_type=...'),
    dict(key='zhejiang', label='浙江关联', unit='',
         definition='动态挂到浙江企业，或正文出现浙江城市；只作摸排线索。',
         formula='rule: enterprise.province=浙江省 或 text 命中浙江城市'),
    dict(key='knowledge_status', label='知识状态', unit='',
         definition='S=老师报告种子（未核验）；I=平台推断（LLM/规则）；U=未分类；F/C/H 为平台其他模块。',
         formula='method=seed -> S; llm/rule -> I; 无分类 -> U'),
    dict(key='causal_min_impact', label='因果链选材门槛', unit='分',
         definition='只有影响力不低于该值的动态进入因果链合成。',
         formula='config.monitor.synthesis.causal_min_impact'),
]


def build(con, note='semantic v1') -> dict:
    terms = _terms(con)
    data = canon(terms) + canon(METRICS)
    version = 'SEM-' + digest({'terms': terms, 'metrics': METRICS})
    con.execute("DELETE FROM monitor_semantic_term WHERE source <> 'ontology_evolution'")
    con.executemany('''INSERT OR REPLACE INTO monitor_semantic_term
                       (term,kind,target_type,target_id,weight,source,version) VALUES(?,?,?,?,?,?,?)''',
                    [(x['term'], x['kind'], x['target_type'], x['target_id'], x['weight'], x['source'], version) for x in terms])
    con.execute('DELETE FROM monitor_semantic_metric')
    con.executemany('INSERT OR REPLACE INTO monitor_semantic_metric(key,label,definition,formula,unit,version) VALUES(?,?,?,?,?,?)',
                    [(x['key'], x['label'], x['definition'], x['formula'], x['unit'], version) for x in METRICS])
    con.execute('INSERT OR REPLACE INTO monitor_semantic_version(id,digest,note,created_at) VALUES(?,?,?,?)',
                (version, digest({'terms': terms, 'metrics': METRICS}), note, _now()))
    con.commit()
    return dict(version=version, terms=len(terms), metrics=len(METRICS), by_kind=_by_kind(terms))


def _by_kind(terms):
    out = {}
    for x in terms:
        out[x['kind']] = out.get(x['kind'], 0) + 1
    return out


def current_version(con) -> dict | None:
    r = con.execute('SELECT * FROM monitor_semantic_version ORDER BY created_at DESC LIMIT 1').fetchone()
    return dict(r) if r else None


def expand(con, text: str, limit=30) -> list[dict]:
    """从问题/正文中召回语义术语（最长匹配优先，去重）。"""
    t = str(text or '').lower()
    rows = con.execute('SELECT term,kind,target_type,target_id,weight,source FROM monitor_semantic_term').fetchall()
    found = {}
    for r in rows:
        term = (r['term'] or '').lower()
        if term and term in t:
            key = (r['target_type'], r['target_id'])
            if key not in found or len(term) > len(found[key]['term']):
                found[key] = dict(term=r['term'], kind=r['kind'], target_type=r['target_type'],
                                  target_id=r['target_id'], weight=float(r['weight'] or 1), source=r['source'])
    return sorted(found.values(), key=lambda x: (-len(x['term']), -x['weight']))[:limit]


def context(con, chain=None, node=None, enterprise=None, q=None) -> dict:
    out = dict(version=current_version(con), metrics={r['key']: dict(r) for r in con.execute('SELECT * FROM monitor_semantic_metric')})
    if q:
        out['expanded'] = expand(con, q)
    if chain:
        r = con.execute('SELECT no,name,board,track,tier,target FROM roadmap_chain WHERE no=?', (int(chain),)).fetchone()
        if r:
            out['chain'] = dict(r)
            out['nodes'] = [dict(r) for r in con.execute(
                'SELECT key,name,short,category,rating FROM chain_node WHERE chain_no=? ORDER BY idx LIMIT 80', (int(chain),))]
            out['aliases'] = [dict(r) for r in con.execute(
                "SELECT term,target_type,target_id FROM monitor_semantic_term WHERE target_type='chain' AND target_id=?", (str(chain),))]
    if node:
        r = con.execute('SELECT * FROM industry_node WHERE code=?', (str(node),)).fetchone()
        out['node'] = dict(r) if r else None
        out['aliases'] = [dict(r) for r in con.execute(
            "SELECT term,target_type,target_id FROM monitor_semantic_term WHERE target_type='industry_node' AND target_id=?", (str(node),))]
    if enterprise:
        r = con.execute('SELECT * FROM enterprise WHERE code=? OR name LIKE ? LIMIT 1', (str(enterprise), f'%{enterprise}%')).fetchone()
        out['enterprise'] = dict(r) if r else None
        if r:
            out['aliases'] = [dict(x) for x in con.execute(
                "SELECT term,target_type,target_id FROM monitor_semantic_term WHERE target_type='enterprise' AND target_id=?", (r['code'],))]
    out['counts'] = dict(terms=con.execute('SELECT COUNT(*) c FROM monitor_semantic_term').fetchone()['c'],
                         assets=con.execute('SELECT COUNT(*) c FROM monitor_asset').fetchone()['c'])
    return out

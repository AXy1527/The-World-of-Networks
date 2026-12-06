"""scenario.py —— 信号 → 情景（按产业事件本体 config/industry_event_ontology.yaml）

三步，每步留痕；阻断时情景仍生成（写明缺什么），但不进推演：
  1. 小类：本体默认 subtype；有 direction_cues 时用原文动作词覆盖（停产 → S1，扩产 → S2）
  2. 锚点：信号挂接的平台节点（L4 优先，且优先事件客体 / 标题提到的产品）→ 身份对照 → 产品概念
  3. 参数：强度与持续期从原文抽；「停产」未说占比取本体默认值（假设 H）；抽不到为 missing
大模型抽取（wlp/agents/event_agent/extract.py，可选）参与三步，每项都带原文引用，知识状态 I：
  类型   规则判为不可推演 / 其他，而模型给出可推演类型时，改用模型类型
  方向   优先级：人工 > 原文动作词 > 模型 > 本体默认
  锚点   模型从规则给出的候选产品概念中选定（不能新造）；规则锚点缺失时补上
  参数   规则抽不到或只能取默认值时，用模型的值
没有大模型时行为与规则版完全一致（等价性测试覆盖）。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from functools import lru_cache

from wlp.util import digest, load_yaml

CN = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10, '十二': 12}
NEG = {'S1', 'S3', 'D2', 'T3', 'C1', 'L1', 'L3'}


@lru_cache
def ontology():
    o = load_yaml('industry_event_ontology.yaml')
    bad = [t['awareness_type'] for t in o['types'] if t.get('simulable') not in ('yes', 'conditional', 'no')]
    if bad:   # YAML 1.1 会把裸 yes/no 解析成布尔值
        raise ValueError(f'产业事件本体 simulable 必须是带引号的 "yes"/"conditional"/"no"：{bad}')
    return o


def type_def(t: str):
    return next((x for x in ontology()['types'] if x['awareness_type'] == t), None)


def _num(s: str):
    return int(s) if s.isdigit() else CN.get(s)


def extract_params(text: str, subtype: str | None) -> dict:
    P = ontology()['params']
    mag = dict(value=None, source='missing', status='H', basis='原文未给出冲击强度')
    for pat in P['magnitude']['evidence_patterns']:
        m = re.search(pat, text)
        if not m:
            continue
        if m.groups():
            mag = dict(value=round(min(100, int(m.group(1))) / 100, 2), source='evidence', status='I', basis=f'原文「{m.group(0)}」')
        elif subtype == 'S1':
            d = P['magnitude']['default_when_total_stop']
            mag = dict(value=d, source='default', status='H', basis=f'原文「{m.group(0)}」未说明占比，按全面停供取我方设定 {d}')
        break
    dur = dict(value=None, source='missing', status='H', basis='原文未给出持续时间')
    for pat in P['duration']['evidence_patterns']:
        m = re.search(pat, text)
        if not m or _num(m.group(1)) is None:
            continue
        n = _num(m.group(1))
        months = n * 3 if '季度' in m.group(0) else max(1, round(n / 30)) if re.search(r'天|日', m.group(0)) else n
        dur = dict(value=months, source='evidence', status='I', basis=f'原文「{m.group(0)}」→ {months} 期（一期 = 一月）')
        break
    return dict(magnitude=mag, duration=dur)


def anchor_of(W, binding: dict, ev: dict) -> dict:
    focus = ' '.join(x for x in [ev.get('object'), ev.get('title')] if x)
    l4_of = lambda n: n['code'] if n['level'] == 4 else '.'.join(n['code'].split('.')[:4]) if n['level'] > 4 else None
    mentioned = lambda n: any(W.concepts[c]['name'] in focus for c in W.l4_concepts.get(l4_of(n) or '', []))
    for n in sorted(binding['platform_nodes'], key=lambda n: not mentioned(n)):
        l4 = l4_of(n)
        if l4 and l4 in W.l4_concepts:
            cid = max(W.l4_concepts[l4], key=lambda c: W.concept_anchor[c]['score'])
            a = W.concept_anchor[cid]
            return dict(platform_node=n['code'], platform_name=n['name'], concept=cid, concept_name=W.concepts[cid]['name'], status=a['status'], score=a['score'],
                        path=f"平台 {n['code']} {n['name']}（经 {n['via']}）→ 产品概念 {cid} {W.concepts[cid]['name']}（相似度 {a['score']}，{a['status']}）")
    top = binding['platform_nodes'][0] if binding['platform_nodes'] else None
    return dict(platform_node=top['code'] if top else None, platform_name=top['name'] if top else None, concept=None, concept_name=None, status='unmapped', score=None,
                path='平台节点没有对应的产品概念' if top else '信号未挂接到平台节点')


def candidates(W, binding: dict) -> list:
    """大模型选锚点用的候选产品概念：信号挂接的 L4（及 L5 的上级）优先，其次挂接 L3 下的全部概念"""
    out, seen = [], set()
    l4s = [n['code'] if n['level'] == 4 else '.'.join(n['code'].split('.')[:4]) for n in binding['platform_nodes'] if n['level'] >= 4]
    l3s = ['.'.join(n['code'].split('.')[:3]) for n in binding['platform_nodes'] if n['level'] >= 3]
    for l4 in l4s:
        for c in W.l4_concepts.get(l4, []):
            if c not in seen:
                seen.add(c); out.append(c)
    for l3 in l3s:
        for c, a in sorted(W.concept_anchor.items()):
            if a['l4'].startswith(l3 + '.') and c not in seen:
                seen.add(c); out.append(c)
    return [dict(id=c, name=W.concepts[c]['name'], l4_name=W.concept_anchor[c]['l4_name']) for c in out]


def build(W, sig: dict, created_at: str | None = None, override: dict | None = None, llm: dict | None = None) -> dict:
    """override：人工补充 {magnitude, duration, subtype, concept}，来源记为 manual；llm：extract.extract 的结果（可选）"""
    O, ev = ontology(), sig['event']
    text = '\n'.join([ev['title']] + [e['quote'] for e in sig['evidence']] + [sig.get('context') or ''])
    L = llm or {}
    etype, type_src = ev['type'], 'rule'
    t0 = type_def(etype)
    if L.get('event_type') and L['event_type']['value'] != etype:
        tl = type_def(L['event_type']['value'])
        if tl and (not t0 or (t0['simulable'] == 'no' and tl['simulable'] != 'no') or etype == '其他'):
            etype, type_src = L['event_type']['value'], 'llm'
    td = type_def(etype)
    blocking, warns, subtype, src, cue = [], [], None, 'none', None
    simulable = td['simulable'] if td else 'no'
    if not td:
        blocking.append(f"事件类型「{etype}」不在产业事件本体中")
    elif simulable == 'no':
        blocking.append(f"「{etype}」不可推演：{td.get('reason', '')}")
    else:
        subtype, src = (td.get('scenario') or {}).get('subtype'), 'default'
        for st, words in (td.get('direction_cues') or {}).items():
            hit = next((w for w in words if w in text), None)
            if hit:
                subtype, src, cue = st, 'direction_cue', hit
                break
        if src != 'direction_cue' and L.get('subtype') is not None and L['subtype'] in O['subtypes']:
            subtype, src, cue = L['subtype'], 'llm', L['direction']['quote']
        if subtype is None:
            blocking.append(f"「{etype}」的方向需由动作词判定，原文没有可判定的动作词")
    ov = override or {}
    if ov.get('subtype'):
        subtype, src, cue = ov['subtype'], 'manual', None
        blocking = [b for b in blocking if '方向需由动作词' not in b]
    sd = O['subtypes'].get(subtype) if subtype else None
    computable = bool(sd and sd['computable'] in (True, 'partial'))
    if sd and not computable:
        blocking.append(f"情景小类 {subtype}「{sd['label']}」暂不可计算：{sd.get('missing', '')}")
    if sd and sd['computable'] == 'partial':
        warns.append(f"情景小类 {subtype}「{sd['label']}」只部分可算")
    anchor = anchor_of(W, sig['object_binding'], ev)
    if L.get('concept') and L['concept']['value'] in W.concepts and not (override or {}).get('concept'):
        cid = L['concept']['value']
        a = W.concept_anchor.get(cid, {})
        if cid != anchor['concept']:
            anchor = dict(anchor, concept=cid, concept_name=W.concepts[cid]['name'], status=a.get('status', 'candidate'), score=a.get('score'),
                          path=f"大模型从候选中选定产品概念 {cid} {W.concepts[cid]['name']}（依据「{L['concept']['quote']}」；对照 {a.get('status', '—')}）"
                               + (f"；规则原锚点 {anchor['concept_name']}" if anchor['concept'] else ''))
    if ov.get('concept') and ov['concept'] in W.concepts:
        a = W.concept_anchor.get(ov['concept'], {})
        anchor = dict(anchor, concept=ov['concept'], concept_name=W.concepts[ov['concept']]['name'], status='manual', score=None, path=f"人工指定产品概念 {ov['concept']}")
    if simulable != 'no':
        if not anchor['concept'] and sig['object_binding']['status'] == 'unbound':
            blocking.append('信号没有落到世界里的对象上（unbound），留给人确认')
        elif not anchor['concept']:
            blocking.append(f"锚点无法落到产品依赖图：{anchor['path']}")
        elif anchor['status'] == 'candidate':
            warns.append(f"锚点对照为候选（相似度 {anchor['score']}），结论为推断")
    params = extract_params(text, subtype)
    for k in ('magnitude', 'duration'):
        if L.get(k) and params[k]['source'] in ('missing', 'default'):
            params[k] = dict(value=L[k]['value'], source='llm', status='I', basis=f"大模型据原文「{L[k]['quote']}」")
    for k in ('magnitude', 'duration'):
        if ov.get(k) is not None:
            params[k] = dict(value=ov[k], source='manual', status='H', basis='人工补充')
    if computable:
        for k, lab in (('magnitude', '冲击强度'), ('duration', '持续期')):
            if params[k]['source'] == 'missing':
                blocking.append(f"缺少{lab}：{params[k]['basis']}，需人工补充")
            elif params[k]['source'] == 'default':
                warns.append(f"{lab}取我方设定值：{params[k]['basis']}")
    ks = max([sig['knowledge_status'], 'I' if anchor['status'] in ('candidate', 'manual') else 'C'] + [params[k]['status'] for k in params if params[k]['value'] is not None], key='FCIH'.index)
    sc = dict(kind='wlp.scenario', id=sig['id'].replace('SIG-', 'SCN-') + ('-M' if ov else ''), created_at=created_at or datetime.now(timezone.utc).isoformat(timespec='seconds'),
              signal_ref=dict(id=sig['id'], digest=sig['digest']), ontology=dict(event_ontology=O['version'], crosswalk=W.crosswalk_version, world=W.version),
              mapping=dict(type=etype, type_source=type_src, subtype=subtype, subtype_label=sd['label'] if sd else None, subtype_source=src, cue=cue, simulable=simulable, computable=computable,
                           engine=sd['engine'] if sd else None, polarity=-1 if subtype in NEG else 1 if subtype else 0, anchor_role=td.get('anchor_role') if td else None),
              anchor=anchor, params=params, override=ov or None,
              llm=dict(model=L.get('model'), error=L.get('error'), rationale=L.get('rationale'), dropped=L.get('dropped'),
                       fields={k: L[k] for k in ('event_type', 'subject', 'object', 'direction', 'concept', 'magnitude', 'duration') if L.get(k)}) if llm else None, readiness=dict(ready=not blocking, blocking=blocking, warnings=warns), knowledge_status=ks)
    sc['digest'] = digest(sc)
    return sc

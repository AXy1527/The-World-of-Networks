"""perceive.py —— 产业事件智能体 · 感知：原库记录 → 事件提案（交中枢准入）

1127：感知「持续观察真实世界，记录发生的事情。只记录，不评判。产出信号，每条都落到世界里具体的对象上」。
三层架构下，感知的产出拆成两部分（split_proposal）：
  进中枢   事件属性（类型、主体、客体、时间、证据引用、复核状态）+ 涉及的对象（concerns：节点 / 企业，带识别方式）
  留智能体 识别过程（候选得分、命中词、企业角色判定、识别器版本）→ ag_perception
信号文档（signal）是两者合在一起的视图，供情景构建和前端使用；它可以随时由中枢事件 + 智能体记录重新拼出来。
对象识别三路来源，各自留痕：
  linker              文本 → 平台节点 / 企业（本平台 linker.py）
  enterprise_product  主体企业 → 其挂接节点中、产品词在原文出现的 L4
  concept_vocab       链见产品概念名在原文出现 → 经身份对照回到平台 L4（补「资讯用语 ≠ 本体用语」）
都没有命中 → unbound：信号保留，不进推演，留给人确认。
事件类型用本平台词表 config/event_types.yaml 归一（初值来自态势感知）。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from wlp.util import digest, load_yaml

VERSION = 'wlp.sense/0.1(linker+enterprise_product+concept_vocab)'
EV = 'EV-'          # 中枢事件 ID 前缀


def normalize_type(raw: str | None, text: str = '', title: str = '') -> str:
    """有抽取类型时：别名精确匹配 → 关键词包含 → 其他；无抽取类型时按文本中的别名判定（标题命中优先，再最早，再最长）"""
    v = load_yaml('event_types.yaml')
    key = lambda s: re.sub(r'[\s_]+', '', str(s or '')).lower()
    if raw:
        k = key(raw)
        for t in v['types']:
            if k == key(t['canonical']) or k in {key(a) for a in t['aliases']}:
                return t['canonical']
        for t in v['types']:
            if any(key(a) and key(a) in k for a in t['aliases']):
                return t['canonical']
    hits = [(a not in title, text.find(a), -len(a), t['canonical'])
            for t in v['types'] if t['canonical'] != '其他' for a in [t['canonical']] + list(t['aliases']) if len(a) >= 2 and a in text]
    return min(hits)[3] if hits else (v.get('default') or '其他')


def bind(W, L, title: str, text: str, subject: str | None, object_: str | None) -> dict:
    res = L.link(text, title)
    nodes, ents = {}, []
    for n in res['nodes']:
        nodes[n['code']] = dict(code=n['code'], name=n['name'], level=n['level'], via='linker', score=round(n['score'], 2), terms=n['terms'])
    for e in res['enterprises']:
        role = 'subject' if subject and (e['name'] in subject or subject in e['name']) else \
               'object' if object_ and (e['name'] in object_ or object_ in e['name']) else \
               'subject' if e['name'] in title else 'mentioned'
        ents.append(dict(code=e['code'], name=e['name'], role=role, province=e['province'] or None, node_codes=sorted(set(e['node_codes']))))
    for e in ents:
        if e['role'] != 'subject':
            continue
        for code in e['node_codes']:
            if code not in W.nodes:
                continue
            l4 = W.ancestor_at_level(code, 4) or W.nodes[code]
            keys = [t for t in re.split(r'[与和、及]', l4['name'].replace('机器人', '')) if len(t) >= 2]
            if any(t[:2] in text or t[:2] in title for t in keys) and l4['code'] not in nodes:
                nodes[l4['code']] = dict(code=l4['code'], name=l4['name'], level=4, via='enterprise_product', score=None, terms=[e['name']])
    body = title + '\n' + text
    for cid in sorted(W.concept_anchor, key=lambda c: -len(W.concepts[c]['name'])):
        a = W.concept_anchor[cid]
        if W.concepts[cid]['name'] in body and a['l4'] not in nodes:
            nodes[a['l4']] = dict(code=a['l4'], name=a['l4_name'], level=4, via='concept_vocab', score=None, terms=[W.concepts[cid]['name']])
    deep = [n for n in nodes.values() if n['level'] >= 4]
    order = {'linker': 0, 'enterprise_product': 1, 'concept_vocab': 2}
    return dict(status='bound' if deep else 'partial' if nodes else 'unbound', is_digest=res['is_digest'],
                platform_nodes=sorted(nodes.values(), key=lambda n: (-n['level'], order[n['via']], n['code'])), enterprises=ents, linker_version=VERSION)


def quote_of(text: str, cues: list) -> str:
    for s in re.split(r'(?<=[。！？；])', text):
        if any(c in s for c in cues):
            return s.strip()[:240]
    return text.strip()[:240]


def from_article(W, L, a: dict, observed_at: str | None = None) -> dict:
    title, text = a['title'], a.get('content') or ''
    et = normalize_type(a.get('event_type'), title + '\n' + text, title)
    b = bind(W, L, title, text, a.get('subject'), a.get('object'))
    subj, obj = a.get('subject'), a.get('object')
    if not subj:
        subj = next((e['name'] for e in b['enterprises'] if e['name'] in title), None)
    cues = [n['terms'][0] for n in b['platform_nodes'] if n['terms']] + ['停产', '断供', '暂停', '扩产', '减产']
    at = observed_at or datetime.now(timezone.utc).isoformat(timespec='seconds')
    sig = dict(kind='wlp.signal', id=f"{EV}{a['id']}", created_at=at,
               source=dict(record=a.get('record') or 'article', record_id=a['id'], corpus=a.get('corpus'), review_status=a.get('review_status') or 'unreviewed'),
               event=dict(type=et, title=title, subject=subj, object=obj, participants=[e['name'] for e in b['enterprises']], event_status=a.get('event_status') or 'unknown',
                          occurred_at=a.get('occurred_at'), reported_at=a.get('publish_time'), observed_at=at),
               object_binding=b,
               evidence=[dict(title=title, url=a.get('url'), source=a.get('source'), publish_time=a.get('publish_time'), quote=quote_of(text, cues))],
               context=text[:1200], knowledge_status='F' if a.get('review_status') in ('reviewed_confirmed', 'confirmed_same_event') else 'I')
    sig['digest'] = digest(sig)
    return sig


def from_cluster(W, L, c: dict, observed_at: str | None = None) -> dict:
    """态势感知 EventCluster（含 mentions）→ 信号：正文取前 3 条提及的摘录，证据保留每条提及"""
    ms = c.get('mentions') or []
    rep = next((m for m in ms if m.get('mention_id') == c.get('representative_mention_id')), ms[0] if ms else {})
    a = dict(id=c['cluster_id'], title=c.get('title') or rep.get('title') or '', content='\n'.join(m.get('content_excerpt') or '' for m in ms[:3]),
             publish_time=rep.get('publish_time'), url=rep.get('url'), source=rep.get('source'), event_type=c.get('event_type'),
             subject=c.get('subject'), object=c.get('object'), event_status=c.get('event_status'), occurred_at=str(c.get('event_time_start') or '') or None,
             review_status=c.get('status'), record='EventCluster', corpus='event_cluster')
    s = from_article(W, L, a, observed_at)
    s['evidence'] = [dict(title=m.get('title') or a['title'], url=m.get('url'), source=m.get('source'), publish_time=m.get('publish_time'),
                          quote=(m.get('content_excerpt') or m.get('title') or '')[:240]) for m in ms[:5]] or s['evidence']
    s['digest'] = digest(s)
    return s


# ---------------------------------------------------------------- 事件提案：拆成「进中枢」与「留智能体」两部分
def split_proposal(sig: dict, store_key: str) -> tuple[dict, list, dict]:
    """信号 → (中枢事件行, 中枢 concerns 关系, 智能体识别记录)"""
    ev, src, b = sig['event'], sig['source'], sig['object_binding']
    event = dict(id=sig['id'], type=ev['type'], title=ev['title'], subject=ev['subject'], object=ev['object'], participants=ev['participants'],
                 event_status=ev['event_status'], occurred_at=ev['occurred_at'], reported_at=ev['reported_at'], admitted_at=sig['created_at'],
                 source_key=store_key, record_id=src['record_id'], record_kind=src['record'], corpus=src.get('corpus'), review_status=src['review_status'],
                 evidence=sig['evidence'], context=sig.get('context') or '', binding_status=b['status'], is_digest=bool(b.get('is_digest')),
                 knowledge_status=sig['knowledge_status'])
    concerns = [dict(target='P:' + n['code'], target_type='IndustryNode', name=n['name'], level=n['level'], role='mentioned', via=n['via'], ord=i)
                for i, n in enumerate(b['platform_nodes'])]
    concerns += [dict(target='E:' + e['code'], target_type='Enterprise', name=e['name'], level=None, role=e['role'], via='linker', ord=100 + i)
                 for i, e in enumerate(b['enterprises'])]
    perception = dict(linker_version=b.get('linker_version'), nodes={n['code']: dict(score=n['score'], terms=n['terms']) for n in b['platform_nodes']},
                      enterprises={e['code']: dict(province=e['province'], node_codes=e['node_codes']) for e in b['enterprises']})
    return event, concerns, perception


def assemble(event: dict, concerns: list, perception: dict | None) -> dict:
    """中枢事件 + concerns + 智能体识别记录 → 信号文档（与感知直接产出的逐字一致，摘要因此也一致）"""
    pc = perception or {}
    nodes = [dict(code=c['target'][2:], name=c['name'], level=c['level'], via=c['via'], score=(pc.get('nodes', {}).get(c['target'][2:]) or {}).get('score'),
                  terms=(pc.get('nodes', {}).get(c['target'][2:]) or {}).get('terms') or []) for c in concerns if c['target_type'] == 'IndustryNode']
    ents = [dict(code=c['target'][2:], name=c['name'], role=c['role'], province=(pc.get('enterprises', {}).get(c['target'][2:]) or {}).get('province'),
                 node_codes=(pc.get('enterprises', {}).get(c['target'][2:]) or {}).get('node_codes') or []) for c in concerns if c['target_type'] == 'Enterprise']
    sig = dict(kind='wlp.signal', id=event['id'], created_at=event['admitted_at'],
               source=dict(record=event['record_kind'], record_id=event['record_id'], corpus=event['corpus'], review_status=event['review_status'], store=event['source_key']),
               event=dict(type=event['type'], title=event['title'], subject=event['subject'], object=event['object'], participants=event['participants'],
                          event_status=event['event_status'], occurred_at=event['occurred_at'], reported_at=event['reported_at'], observed_at=event['admitted_at']),
               object_binding=dict(status=event['binding_status'], is_digest=bool(event['is_digest']), platform_nodes=nodes, enterprises=ents, linker_version=pc.get('linker_version')),
               evidence=event['evidence'], context=event['context'], knowledge_status=event['knowledge_status'])
    sig['digest'] = digest(sig)
    return sig

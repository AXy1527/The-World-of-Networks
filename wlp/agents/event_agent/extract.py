"""extract.py —— 感知：大模型事件抽取

输入：资讯标题与正文、规则给出的候选（事件类型、候选产品概念）。
输出（每项必须附原文引用，引用在原文里找不到就丢弃该项）：
  event_type   24 个规范类型之一
  subject / object
  direction    supply_cut / capacity_cut / capacity_expand / demand_up / demand_down / tech_substitution / policy_support / migration / none
  concept      候选产品概念中最贴切的一个（只能从候选里选，不能新造）
  magnitude    0—1 冲击强度；duration 持续月数
  rationale    一句话判断理由
未配置大模型、调用失败或不启用时返回 None，调用方保持规则结果。
"""
from __future__ import annotations

import re

from wlp.util import load_yaml

PURPOSE = 'extract.v1'
DIRECTIONS = {'supply_cut': 'S1', 'capacity_cut': 'S3', 'capacity_expand': 'S2', 'demand_up': 'D1', 'demand_down': 'D2',
              'tech_substitution': 'T1', 'policy_support': 'P1', 'migration': 'L1', 'cost_up': 'C1', 'cost_down': 'C2', 'none': None}

SYSTEM = '''你是产业事件分析员。任务：从一条产业资讯中抽取「可推演的事件要素」，供产业链冲击推演使用。
规则：
1. 只依据原文。每个要素都要给出 quote：从原文中逐字摘取的一小段（≤40 字），必须能在原文里原样找到；找不到依据的要素填 null。
2. event_type 必须从给定的 24 个类型中选一个。
3. direction 表示事件对所涉产品供给/需求的作用方向，从给定枚举中选；与产业链传导无关的事件（融资、人事、获奖等）填 none。
4. concept 只能从「候选产品概念」中选一个 id；都不贴切填 null。不要自己造。
5. magnitude 是 0—1 的冲击强度：全面停产/断供≈0.8—1，减产 30%≈0.3，扩产以新增产能占比估计；原文没有可推断的依据就填 null。
6. duration 是持续月数（整数）：原文写「三个月」填 3，「一季度」填 3，「半年」填 6；没有依据填 null。
7. 只输出 JSON，不要多余文字。'''

SCHEMA_HINT = '''输出 JSON 格式：
{"event_type": {"value": "...", "quote": "..."},
 "subject": {"value": "...", "quote": "..."}, "object": {"value": "...", "quote": "..."},
 "direction": {"value": "supply_cut|capacity_cut|capacity_expand|demand_up|demand_down|tech_substitution|policy_support|migration|cost_up|cost_down|none", "quote": "..."},
 "concept": {"value": "候选id或null", "quote": "..."},
 "magnitude": {"value": 0.0, "quote": "..."}, "duration": {"value": 0, "quote": "..."},
 "rationale": "一句话说明判断理由"}'''


def _norm(s: str) -> str:
    return re.sub(r'[\s，。、；：“”"\'（）()\-—·]', '', s or '')


def quote_ok(quote, text: str) -> bool:
    """引用必须能在原文里找到（忽略空白与常见标点差异）；至少 2 个字"""
    q = _norm(quote or '')
    return len(q) >= 2 and q in _norm(text)


def extract(client, title: str, text: str, rule_type: str, candidates: list) -> dict | None:
    """candidates：[{id, name, l4_name}] —— 由规则对象识别给出的候选产品概念"""
    if client is None or not client.enabled('extract'):
        return None
    types = [t['canonical'] for t in load_yaml('event_types.yaml')['types']]
    body = (text or '')[:2400]
    user = (f'事件类型（24 选 1）：{"、".join(types)}\n规则初判类型：{rule_type}\n'
            f'候选产品概念：{"; ".join(c["id"] + " " + c["name"] + "（" + c["l4_name"] + "）" for c in candidates[:12]) or "无"}\n\n'
            f'【标题】{title}\n【正文】{body}\n\n{SCHEMA_HINT}')
    r = client.chat(PURPOSE, [dict(role='system', content=SYSTEM), dict(role='user', content=user)], json_mode=True)
    d = r['data'] if isinstance(r.get('data'), dict) else {}
    full = title + '\n' + body
    out, dropped = dict(model=r['model'], cached=r['cached'], rationale=str(d.get('rationale') or '')[:200]), []

    def field(k, valid=lambda v: v not in (None, '', 'null')):
        x = d.get(k)
        if not isinstance(x, dict):
            return None
        v, q = x.get('value'), x.get('quote')
        if not valid(v):
            return None
        if not quote_ok(q, full):
            dropped.append(f'{k}：引用「{str(q)[:30]}」在原文中找不到')
            return None
        return dict(value=v, quote=str(q)[:80])

    out['event_type'] = field('event_type', lambda v: v in types)
    out['subject'] = field('subject')
    out['object'] = field('object')
    out['direction'] = field('direction', lambda v: v in DIRECTIONS)
    ids = {c['id'] for c in candidates}
    out['concept'] = field('concept', lambda v: v in ids)

    def num(v, lo, hi):
        try:
            return lo <= float(v) <= hi
        except (TypeError, ValueError):
            return False
    out['magnitude'] = field('magnitude', lambda v: num(v, 0.01, 1))
    out['duration'] = field('duration', lambda v: num(v, 1, 60))
    if out['magnitude']:
        out['magnitude']['value'] = round(float(out['magnitude']['value']), 2)
    if out['duration']:
        out['duration']['value'] = int(round(float(out['duration']['value'])))
    out['subtype'] = DIRECTIONS.get(out['direction']['value']) if out['direction'] else None
    out['dropped'] = dropped
    return out

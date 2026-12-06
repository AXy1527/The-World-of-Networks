"""env.py —— 环境搭建：推演结论 → 主体（画像）+ 推演配置

对应 MiroFish 的 Step2「环境搭建」（实体 → Agent 人设 + 模拟配置）。区别：
  - MiroFish 的主体来自大模型从文档里抽出的实体；这里的主体来自世界本体里真实挂接的企业（企业产品表）和政府，
    冲击传导到哪些环节，就从哪些环节选企业——主体有据可查，不是编出来的。
  - 主体的数值属性（产能份额、库存月数、切换时滞）全部由数据和规则算出；大模型只可选地补一段画像描述
    （persona），用于访谈，不进入任何计算。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from wlp.hub.sim import engine as E
from wlp.hub.sim import network as N
from wlp.hub.sim import net_of
from wlp.hub.sim.rules import SCENARIO_TYPES
from wlp.util import digest
from wlp.agents.swarm import rules as RULES
from wlp.agents.swarm.rules import ACTIONS, P, ROLES


def _det(code: str, lo: int, hi: int) -> int:
    """按企业编码确定性取值（同一企业每次相同，可复现）"""
    h = int(hashlib.sha256(code.encode()).hexdigest()[:8], 16)
    return lo + h % (hi - lo + 1)


def _features(e: dict) -> list:
    """企业特征：World 视图里已解析为 list；兼容原始 JSON 字符串"""
    import json
    x = e.get('features') or []
    if isinstance(x, str):
        try:
            x = json.loads(x)
        except ValueError:
            x = [x]
    return [str(v) for v in x if v] if isinstance(x, list) else []


def node_switch_lag(view_net, concept: str, rels) -> int:
    """切换供应商的见效时滞：该环节受影响入边的平均可替代度 → IOPE 切换周期（与影响推演同一公式）"""
    ins = [e for _, e in view_net.up.get(concept, []) if N.edge_in_rels(e, rels)]
    if not ins:
        return E.switch_period(0.5)
    return max(1, E.switch_period(sum(e.substitutability for e in ins) / len(ins)))


def build(W, outcome: dict, subject: str | None = None, llm_persona=None) -> dict:
    """返回推演环境 doc：{agents[], config, premises}。outcome 是影响推演结论（wlp.outcome）"""
    req, res = outcome['request'], outcome['result']
    src = req['concept']
    rels = SCENARIO_TYPES[req['engine']]['rels']
    view = N.derive_view(net_of(W), src, req['engine'])
    vn = view['net']
    subject = subject or req.get('subject')
    hits = {h['concept']: h for h in res['hits']}
    per, cap = P('agents.per_node'), P('agents.max')
    agents, seen = [], set()

    def add(code, role, concept, exposure_row):
        if code in seen or len(agents) >= cap:
            return
        e = W.enterprises.get(code)
        if not e:
            return
        seen.add(code)
        a = W.concept_anchor.get(concept) or {}
        l4 = a.get('l4')
        firms = W.firms_by_l4.get(l4, {}) if l4 else {}
        total = sum(firms.values()) or 1
        feats = _features(e)
        capable = any('专精特新' in f or '小巨人' in f for f in feats)
        lo, hi = P('inventory.months.range')
        agents.append(dict(
            id=f'A{len(agents) + 1:02d}', kind='enterprise', role=role, role_label=ROLES[role], code=code, name=e['name'], city=e['city'] or '',
            concept=concept, concept_name=W.concepts[concept]['name'], node=l4, node_name=a.get('l4_name'),
            capacity_share=round(firms.get(code, 0) / total, 4), products=firms.get(code, 0), features=feats, capable=capable,
            inventory_months=0 if role in ('subject', 'alt_supplier') else _det(code, lo, hi),
            switch_lag=node_switch_lag(vn, concept, rels) if role == 'downstream' else None,
            first_exposed=hits[concept]['first_period'] if concept in hits else 0,
            exposure_peak=hits[concept]['peak'] if concept in hits else req['magnitude'],
            actions=list(ACTIONS['enterprise']) if role != 'subject' else ['report_gov', 'wait'],
            persona=None, source=dict(table='企业产品表', l4=l4, verified=False)))

    # 冲击源环节：事件主体 + 同环节替代供给方
    for row in res.get('local_exposure') or []:
        if row['is_source']:
            for f in row['zj_firms']:
                if f['is_subject']:
                    add(f['code'], 'subject', row['concept'], row)
            alts = sorted([f for f in row['zj_firms'] if not f['is_subject']], key=lambda f: (-f['products'], f['code']))
            for f in alts[:per]:
                add(f['code'], 'alt_supplier', row['concept'], row)
    # 下游受影响环节：按冲击到达先后、强度取企业
    downs = sorted([r for r in res.get('local_exposure') or [] if not r['is_source']], key=lambda r: (r['first_period'], -r['impact'], r['concept']))
    for row in downs:
        for f in sorted(row['zj_affected'], key=lambda f: (-f['products'], f['code']))[:per]:
            add(f['code'], 'downstream', row['concept'], row)
    gov = dict(id='G01', kind='government', role='government', role_label=ROLES['government'], code='GOV', name='省级产业主管部门', city='',
               concept=None, concept_name=None, node=None, node_name=None, actions=list(ACTIONS['government']), persona=None,
               source=dict(table='设定', verified=False))
    agents.append(gov)

    duration = int(req['duration'])
    last_arrival = max([h['first_period'] for h in res['hits']] or [0])
    periods = max(P('periods.min'), min(P('periods.max'), last_arrival + duration + 4))
    config = dict(periods=periods, duration=duration, magnitude=req['magnitude'], engine=req['engine'], concept=src, polarity=req['polarity'],
                  policy='rule', injections=[],
                  params={k: dict(value=v['value'], label=v['label'], calibrated=v['calibrated']) for k, v in RULES.PARAMS.items()})
    if llm_persona:
        try:
            ps = llm_persona(agents, outcome)
            for a in agents:
                if ps.get(a['id']):
                    a['persona'] = ps[a['id']]
        except Exception as ex:  # noqa: BLE001 —— 画像只是描述，失败不影响推演
            config['persona_error'] = str(ex)[:200]
    for a in agents:
        a['persona'] = a['persona'] or default_persona(a)
    env = dict(kind='wlp.swarm_env', outcome_ref=dict(id=outcome['id'], digest=outcome['digest']), agents=agents, config=config,
               view=dict(nodes=len(view['nodes']), edges=len(view['edges'])),
               built_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
    env['digest'] = digest({k: env[k] for k in ('outcome_ref', 'agents', 'config')})
    return env


def default_persona(a: dict) -> str:
    """不用大模型时的画像：只陈述数据里有的事实"""
    if a['kind'] == 'government':
        return '省级产业主管部门：收到企业上报后组织保供协调，必要时出台扶持政策或启动补链招商。'
    feats = '、'.join(a['features']) or '无特殊资质标签'
    inv = f"，按设定库存约可支撑 {a['inventory_months']} 个月" if a['inventory_months'] else ''
    return (f"{a['name']}（{a['city'] or '浙江省'}），{a['role_label']}；挂接环节「{a['node_name']}」，"
            f"在该环节省内挂接产品数 {a['products']}（份额约 {a['capacity_share'] * 100:.1f}%），资质：{feats}{inv}。挂接关系待复核。")

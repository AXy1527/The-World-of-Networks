"""analysis.py —— 推演结果的确定性分析：事实清单（带编号）+ 供报告智能体调用的工具

报告与访谈里的每个数字都来自这里（由引擎结果计算），大模型只能引用事实编号，不能自己算数。
对应 MiroFish ReportAgent 的检索工具层（insight_forge / panorama_search / quick_search / interview_agents）：
那边检索的是模拟后的图谱记忆，这里检索的是逐期推演的结构化记录。
"""
from __future__ import annotations

from collections import Counter, defaultdict

from wlp.agents.swarm.rules import ACTIONS, ROLES

EFFECT_ACTIONS = {'draw_inventory', 'switch_supplier', 'expand_capacity', 'coordinate_supply', 'issue_policy', 'launch_recruit'}


def _sum(xs):
    return sum(xs or [])


def summarize(W, env: dict, run: dict, base: dict) -> dict:
    """推演结果摘要：主体行动效果、时机、节点与主体两个口径的对比"""
    agents = {a['id']: a for a in env['agents']}
    cfg = env['config']
    acts = run['actions']
    by_action = Counter(x['action'] for x in acts)
    by_role = defaultdict(Counter)
    for x in acts:
        by_role[x['role']][x['action']] += 1
    # 只统计会改变冲击的动作（上报、观望不改变冲击，不算「生效太晚」）
    late = [x for x in acts if x['action'] in EFFECT_ACTIONS and x['effective_at'] is not None and x['effective_at'] >= cfg['duration']]
    exp_b, exp_r = base['agent_exposure'], run['agent_exposure']
    rows = []
    for aid, sb in exp_b.items():
        sr = exp_r.get(aid, sb)
        a = agents[aid]
        rows.append(dict(id=aid, name=a['name'], node=a['concept_name'], base=round(_sum(sb), 4), run=round(_sum(sr), 4),
                         peak_base=round(max(sb or [0]), 4), peak_run=round(max(sr or [0]), 4),
                         actions=[x['action'] for x in acts if x['agent_id'] == aid]))
    tb, tr = _sum(r['base'] for r in rows), _sum(r['run'] for r in rows)
    nodes = []
    for c, sb in base['series'].items():
        sr = run['series'].get(c, [0.0] * len(sb))
        nodes.append(dict(concept=c, name=W.concepts[c]['name'], peak_base=round(max(sb), 4), peak_run=round(max(sr), 4), sum_base=round(_sum(sb), 4), sum_run=round(_sum(sr), 4)))
    nodes.sort(key=lambda n: -n['sum_base'])
    first_by_action = {}
    for x in acts:
        first_by_action.setdefault(x['action'], x['round'])
    gov = [x for x in acts if x['role'] == 'government']
    return dict(
        periods=cfg['periods'], duration=cfg['duration'], magnitude=cfg['magnitude'], policy=cfg.get('policy', 'rule'),
        agents=len(env['agents']), roles=dict(Counter(a['role'] for a in env['agents'])),
        actions=len(acts), by_action=dict(by_action), by_role={k: dict(v) for k, v in by_role.items()}, first_by_action=first_by_action,
        late_actions=len(late), late_examples=[dict(agent=x['agent'], action=x['action'], effective_at=x['effective_at']) for x in late[:5]],
        exposure_base=round(tb, 4), exposure_run=round(tr, 4), exposure_cut=round(1 - tr / tb, 4) if tb else 0,
        node_peak_base=round(max([n['peak_base'] for n in nodes] or [0]), 4), node_peak_run=round(max([n['peak_run'] for n in nodes] or [0]), 4),
        nodes=nodes, agent_rows=sorted(rows, key=lambda r: -(r['base'] - r['run'])), government=[dict(round=x['round'], action=x['action'], effect=x['effect']) for x in gov],
        cover=run['cover'], sub_bonus=run['sub_bonus'], decided_by=dict(Counter(x['decided_by'] for x in acts)), policy_errors=run.get('policy_errors') or [])


def facts(S: dict, outcome: dict) -> list:
    """编号事实（报告引用用）。只陈述计算结果，不做评价"""
    act_cn = {**ACTIONS['enterprise'], **ACTIONS['government']}
    F = []
    add = lambda text, ref=None: F.append(dict(id=f'F{len(F) + 1}', text=text, ref=ref))
    req = outcome['request']
    add(f"情景：产品概念「{outcome['result']['hits'][0]['path'][0] if outcome['result']['hits'] else req['concept']}」{outcome['result']['engine_label']}，强度 {req['magnitude']}，持续 {req['duration']} 期；推演 {S['periods']} 期", 'config')
    add(f"主体 {S['agents']} 个：" + '、'.join(f"{ROLES[k]} {v}" for k, v in S['roles'].items()), 'agents')
    add(f"共发生 {S['actions']} 个动作：" + '、'.join(f"{act_cn.get(k, k)} {v}" for k, v in sorted(S['by_action'].items(), key=lambda kv: -kv[1])), 'actions')
    add(f"省内下游主体累计承受冲击：不行动基线 {S['exposure_base']}，主体行动后 {S['exposure_run']}，降低 {round(S['exposure_cut'] * 100, 1)}%", 'exposure')
    add(f"产品环节最大冲击：不行动 {S['node_peak_base']}，主体行动后 {S['node_peak_run']}", 'nodes')
    if S['late_actions']:
        add(f"{S['late_actions']} 个动作的生效期不早于冲击结束期（第 {S['duration']} 期），对本次冲击无效，如 " + '；'.join(f"{x['agent']}·{act_cn.get(x['action'], x['action'])}（第 {x['effective_at']} 期生效）" for x in S['late_examples'][:3]), 'timing')
    for g in S['government']:
        add(f"政府第 {g['round']} 期：{act_cn.get(g['action'], g['action'])}——{g['effect']}", 'government')
    for k, r in S['first_by_action'].items():
        add(f"「{act_cn.get(k, k)}」最早出现在第 {r} 期", 'timeline')
    for n in S['nodes'][:5]:
        add(f"{n['name']}：累计冲击 {n['sum_base']} → {n['sum_run']}，峰值 {n['peak_base']} → {n['peak_run']}", 'node:' + n['concept'])
    for r in S['agent_rows'][:5]:
        add(f"{r['name']}（{r['node']}）：累计冲击 {r['base']} → {r['run']}，动作 {'、'.join(act_cn.get(x, x) for x in r['actions']) or '无'}", 'agent:' + r['id'])
    if S['cover']:
        add('替代供给扩产补上的缺口：' + '；'.join(f"第 {c['from_period']} 期起 {c['value']}" for c in S['cover']) + f"（冲击第 {S['duration']} 期结束）", 'cover')
    return F


# ---------------------------------------------------------------- 报告智能体的工具
def tool_specs():
    return [
        dict(name='overview', description='推演总览：情景、主体构成、动作统计、两个口径的冲击对比', parameters={}),
        dict(name='timeline', description='按期查看动作与冲击（参数 from_period, to_period）', parameters={'from_period': 'int', 'to_period': 'int'}),
        dict(name='agent_record', description='某个主体的画像、每期承受冲击和动作（参数 agent：主体编号如 A05 或企业名称）', parameters={'agent': 'str'}),
        dict(name='node_compare', description='某个产品环节不行动 vs 主体行动的逐期冲击（参数 concept：产品名或编号；不给则列出前 5 个）', parameters={'concept': 'str'}),
        dict(name='timing_check', description='哪些动作赶得上本次冲击、哪些生效太晚（对照影响推演的 IOPE 见效窗口）', parameters={}),
        dict(name='interview', description='采访一个主体，听它对本次冲击的说法（参数 agent, question）', parameters={'agent': 'str', 'question': 'str'}),
    ]


def run_tool(name: str, args: dict, ctx: dict) -> str:
    """返回给大模型的文本（带事实来源，便于引用）。ctx = {W, env, run, base, S, outcome, interview}"""
    env, run, base, S = ctx['env'], ctx['run'], ctx['base'], ctx['S']
    agents = {a['id']: a for a in env['agents']}
    act_cn = {**ACTIONS['enterprise'], **ACTIONS['government']}
    find = lambda q: next((a for a in env['agents'] if q and (q == a['id'] or q in a['name'] or a['name'] in q)), None)
    if name == 'overview':
        return '\n'.join(f"[{f['id']}] {f['text']}" for f in ctx['facts'][:6])
    if name == 'timeline':
        a0 = int(args.get('from_period') or 0)
        a1 = int(args.get('to_period') if args.get('to_period') not in (None, '') else min(a0 + 4, S['periods'] - 1))
        out = []
        for rd in run['rounds'][a0:a1 + 1]:
            out.append(f"第 {rd['round']} 期：冲击源 {rd['source_severity']}，环节最大冲击 {rd['max_impact']}，受影响环节 {rd['affected']}，动作 {rd['actions']}，累计上报 {rd['reports']}")
            for x in run['actions']:
                if x['round'] == rd['round']:
                    out.append(f"  · {x['agent']}（{ROLES[x['role']]}）{act_cn.get(x['action'], x['action'])}：{x['reason']} → {x['effect']}")
        return '\n'.join(out) or '该区间没有记录'
    if name == 'agent_record':
        a = find(str(args.get('agent') or ''))
        if not a:
            return '没有找到这个主体。可用主体：' + '、'.join(f"{x['id']} {x['name']}" for x in env['agents'][:12])
        sb, sr = base['agent_exposure'].get(a['id']), run['agent_exposure'].get(a['id'])
        lines = [f"{a['id']} {a['name']}｜{a['role_label']}｜环节：{a.get('node_name') or '—'}｜画像：{a['persona']}"]
        mine = [x for x in run['actions'] if x['agent_id'] == a['id']]
        # 明确写出「做了什么 / 没做什么」：记录里留白，模型会自己补（真实模型访谈中出现过把「无动作」说成「动用了库存」）
        if mine:
            lines.append(f"本主体在推演中共做了 {len(mine)} 个动作（以下是全部，除此之外没有任何动作）：")
            lines += [f"  第 {x['round']} 期 {act_cn.get(x['action'], x['action'])}：{x['reason']} → {x['effect']}" for x in mine]
        else:
            lines.append('本主体在推演中没有采取任何动作（全程观望）。')
        never = [act_cn[k] for k in a['actions'] if k != 'wait' and k not in {x['action'] for x in mine}]
        if never:
            lines.append('没有做过的动作：' + '、'.join(never))
        if sb:
            lines.append('每期承受冲击（不行动 → 推演中）：' + ' '.join(f"{t}:{x}→{y}" for t, (x, y) in enumerate(zip(sb, sr)) if x or y))
            if not mine and sr != sb:
                lines.append('说明：本主体没有行动，承受冲击的变化来自其他主体（如政府保供协调、替代方扩产）改变了整个环节，不是本主体的应对。')
        return '\n'.join(lines)
    if name == 'node_compare':
        q = str(args.get('concept') or '')
        ns = [n for n in S['nodes'] if not q or q in n['name'] or q == n['concept']] or S['nodes'][:5]
        out = []
        for n in ns[:5]:
            sb, sr = base['series'].get(n['concept'], []), run['series'].get(n['concept'], [])
            out.append(f"{n['name']}（{n['concept']}）：峰值 {n['peak_base']}→{n['peak_run']}，累计 {n['sum_base']}→{n['sum_run']}；逐期 " +
                       ' '.join(f"{t}:{x}→{y}" for t, (x, y) in enumerate(zip(sb, sr)) if x or y))
        return '\n'.join(out)
    if name == 'timing_check':
        ok, late = [], []
        for x in run['actions']:
            if x['effective_at'] is None or x['action'] not in EFFECT_ACTIONS:
                continue
            (late if x['effective_at'] >= S['duration'] else ok).append(x)
        out = [f"冲击持续到第 {S['duration']} 期结束。赶得上的动作 {len(ok)} 个，生效太晚的 {len(late)} 个。"]
        out += [f"  赶得上：{x['agent']}·{act_cn.get(x['action'], x['action'])}（第 {x['effective_at']} 期生效）" for x in ok[:8]]
        out += [f"  太晚：{x['agent']}·{act_cn.get(x['action'], x['action'])}（第 {x['effective_at']} 期生效）" for x in late[:8]]
        return '\n'.join(out)
    if name == 'interview':
        a = find(str(args.get('agent') or ''))
        if not a:
            return '没有找到这个主体'
        r = ctx['interview'](a['id'], str(args.get('question') or '你如何应对这次冲击？'))
        return f"{a['name']}答：{r['answer']}"
    return f'未知工具 {name}'

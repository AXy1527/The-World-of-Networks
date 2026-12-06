"""planner_agent.py —— 推演：项目策划智能体（参照 industrial_agentic_rag_web/js/plan_agent.js 的工具调用思路重写）

智能体负责「想方案」：读链图、达标缺口、事件冲击和原清单项目，提出 2—3 套替代方案；
每套方案必须调用 evaluate_plan，由策划引擎（wlp/hub/plan.py）算出逐年评级与达标概率——数值全部来自引擎，不由模型给出。
最后输出比较与推荐，引用的数字只能来自工具结果（对数字做核对，不一致的标出）。

工具：
  get_chain        链概况：现评级、目标、得分、节点（序号、简称、环节、价值占比、评级、已有项目数）、达标缺口
  list_projects    原清单项目（id、名称、节点、性质、类别、代际、城市）
  get_shock        当前叠加的事件冲击（哪些节点降几档）
  evaluate_plan    评估一个方案：保留哪些原项目 + 新增哪些项目 → 逐年评级、2030 达标概率、敏感性
"""
from __future__ import annotations

import json
import re

PURPOSE = 'planner.v1'

SYSTEM = '''你是产业链项目策划智能体，服务对象是省级产业主管部门。
目标：在给定的产业链上，提出能让 2030 年达到目标评级的项目组合，并说明理由。
工作方式：
1. 先调用 get_chain、list_projects、get_shock 了解现状（如有事件冲击，要把冲击考虑进去）。
2. 提出 2—3 套有区别的方案（例如：精简原清单、补强靶点节点、针对冲击节点招引），每套都必须调用 evaluate_plan 评估。
   新增项目要写明落在哪个节点（序号）、性质（新建/招引/续建）、类别（制造/研发/应用服务）、代际（当前主流/下一代/颠覆性）。
3. 所有数字（达标概率、评级、得分）只能引用 evaluate_plan 的返回值，不能自己估算。
4. 最后输出 JSON：
plans[].name 必须与调用 evaluate_plan 时的 name 一字不差（不要加「方案一：」「（推荐）」等前后缀），否则视为未评估。
{"summary": "两三句结论", "plans": [{"name": "方案名", "idea": "思路", "keep": ["保留的原项目id"...], "add": [{"name":..,"node":..,"nature":..,"cat":..,"gen":..}], "p_target": 引擎返回的达标概率, "why": "为什么这样做"}], "recommend": "推荐的方案名", "risks": ["风险或前提"...]}
只输出这个 JSON，不要多余文字。'''

TOOLS = [
    dict(name='get_chain', description='产业链概况：现评级、2030 目标、链得分、各节点（序号 idx、简称、环节、价值占比%、评级、已有项目数）与达标缺口（最少需抬升的节点与档数）',
         parameters=dict(type='object', properties={}, required=[])),
    dict(name='list_projects', description='原清单项目：id、名称、落点节点序号（null 表示链级、不抬升节点）、性质、类别、代际、城市',
         parameters=dict(type='object', properties={}, required=[])),
    dict(name='get_shock', description='当前叠加的事件冲击：受冲击节点序号与降档数；没有冲击时返回空',
         parameters=dict(type='object', properties={}, required=[])),
    dict(name='evaluate_plan', description='用策划引擎评估一个方案，返回逐年评级（现状/2027/2029/2030）、2030 达标概率、保守/基准/乐观三组参数下的结果',
         parameters=dict(type='object', properties=dict(
             name=dict(type='string', description='方案名'),
             keep=dict(type='array', items=dict(type='string'), description='保留的原清单项目 id；不填表示全部保留'),
             add=dict(type='array', description='新增项目', items=dict(type='object', properties=dict(
                 name=dict(type='string'), node=dict(type='integer', description='节点序号 idx'), nature=dict(type='string', enum=['新建', '招引', '续建']),
                 cat=dict(type='string', enum=['制造', '研发', '应用服务']), gen=dict(type='string', enum=['当前主流', '下一代', '颠覆性'])), required=['name', 'node'])),
         ), required=['name'])),
]


def run(platform, client, chain_no: int, shock_outcome: str | None = None, brief: str = '', on_event=None) -> dict:
    P = platform
    ch = P.W.chains[chain_no]
    projects = P.projects_of(chain_no)
    evaluated = []

    def tool(name, a):
        if name == 'get_chain':
            from wlp.hub import plan as PL
            doc = P.chain_doc(chain_no)
            sf = PL.shortfall(doc)
            return dict(name=ch['name'], rating=ch['rating'], target_2030=ch['target'], score=round(PL.chain_score(doc), 3), thresholds='一般≥1.85 较强≥2.65 领先≥3.45，有缺位节点不评领先',
                        nodes=[dict(idx=i, short=n['short'], category=n['category'], share=n['share'], rating=n['rating'], projects=sum(1 for p in projects if p['node'] == i)) for i, n in enumerate(ch['nodes'])],
                        shortfall=dict(reached=sf['reached'], steps=sf['steps'], nodes={ch['nodes'][k]['short'] + f'(idx {k})': v for k, v in sf['nodes'].items()}))
        if name == 'list_projects':
            return [dict(id=p['id'], name=p['name'], node=p['node'], nature=p['nature'], cat=p['cat'], gen=p['gen'], city=p['city']) for p in projects]
        if name == 'get_shock':
            sh = P.shock_of(shock_outcome, chain_no) if shock_outcome else None
            return dict(outcome=shock_outcome, nodes=[dict(idx=k, short=ch['nodes'][k]['short'], downgrade=v) for k, v in (sh or {}).items()]) if sh else dict(nodes=[])
        if name == 'evaluate_plan':
            keep = a.get('keep')
            ids = [p['id'] for p in projects] if keep is None else [i for i in keep if any(p['id'] == i for p in projects)]
            add = [dict(x, node=int(x['node'])) for x in (a.get('add') or []) if isinstance(x, dict) and x.get('node') is not None and 0 <= int(x['node']) < len(ch['nodes'])]
            r = P.plan_evaluate(chain_no, ids, add, shock_outcome)
            rec = dict(name=a.get('name') or f'方案{len(evaluated) + 1}', keep=ids, add=add, p_target=r['p_target'], reached=r['reached'],
                       years=[f"{y['year']}:{y['rating']}" for y in r['years']], score_2030=r['years'][-1]['score'],
                       sensitivity={k: r['sensitivity'][k]['p_target'] for k in ('保守', '基准', '乐观')}, robust=r['sensitivity']['robust'], projects=r['projects'])
            evaluated.append(rec)
            return rec
        raise ValueError(f'未知工具 {name}')

    user = f'产业链：{ch["name"]}（编号 {chain_no}）。' + (f'已叠加事件冲击（结论 {shock_outcome}），请在冲击下策划。' if shock_outcome else '') + (f'\n用户要求：{brief}' if brief else '')
    out = client.tools_loop(PURPOSE, [dict(role='system', content=SYSTEM), dict(role='user', content=user)], TOOLS, tool, max_steps=12, on_event=on_event)
    try:
        from wlp.agents.llm import parse_json
        final = parse_json(out['content'])
    except Exception:  # noqa: BLE001
        final = dict(summary=out['content'][:800], plans=[], recommend=None, risks=[])
    # 核对：方案里的达标概率必须与引擎评估一致；没评估过的方案标出
    by = {e['name']: e for e in evaluated}
    checks = []
    norm = lambda x: re.sub(r'[\s（）()「」“”"：:·\-—_]|推荐|方案[一二三四五1-5]?', '', str(x or ''))
    plans = final.get('plans') or []

    def match(k, pl):
        # 模型汇报时常改写方案名（如加「方案二：」「（推荐）」）：先精确，再规范化后互相包含且唯一
        nm = pl.get('name')
        if nm in by:
            return by[nm]
        a = norm(nm)
        hit = [e for e in evaluated if a and (norm(e['name']) in a or a in norm(e['name']))]
        return hit[0] if len(hit) == 1 else None   # 不按顺序猜：对不上就标为未评估
    for k, pl in enumerate(plans):
        e = match(k, pl)
        if not e:
            checks.append(f"方案「{pl.get('name')}」没有经过引擎评估，数字不可信")
            pl['engine'] = None
            continue
        pl['engine'] = e
        if final.get('recommend') == pl.get('name'):
            final['recommend'] = pl['name']
        if pl.get('p_target') is not None and abs(float(pl['p_target']) - e['p_target']) > 0.005:
            checks.append(f"方案「{pl['name']}」写的达标概率 {pl['p_target']} 与引擎 {e['p_target']} 不一致，以引擎为准")
            pl['p_target'] = e['p_target']
    nums = re.findall(r'(\d{1,3}(?:\.\d+)?)\s*%', final.get('summary') or '')
    known = {round(e['p_target'] * 100) for e in evaluated} | {round(v * 100) for e in evaluated for v in e['sensitivity'].values()}
    bad = [n for n in nums if round(float(n)) not in known]
    if bad:
        checks.append(f"结论里的百分数 {', '.join(bad)}% 在引擎结果中找不到")
    return dict(chain_no=chain_no, shock_outcome=shock_outcome, model=client.cfg['model'], result=final, evaluated=evaluated, steps=[dict(tool=s['tool'], args=s['args']) for s in out['steps']],
                checks=checks, text_mode=out['text_mode'])

"""advise.py —— 推演结果落到现实：本地暴露（省内谁受影响）与建议（只从推演事实生成，每条带依据，action 取自 12 类行动）

参考 world_bridge/bridge/sim_core.js 的 localExposure / advise 重写，文字与数值格式一致（JS toFixed 用 util.fixed）。
"""
from __future__ import annotations

from wlp.util import fixed

f3 = lambda x: fixed(x, 3)


def local_exposure(W, hits: list, source: str, magnitude: float, subject: str | None) -> list:
    rows = []
    for cid, z, first in [(source, magnitude, 0)] + [(h['concept'], h['peak'], h['first_period']) for h in hits]:
        a = W.concept_anchor.get(cid)
        if not a:
            continue
        firms = sorted(W.firms_by_l4.get(a['l4'], {}).items(), key=lambda x: (-x[1], x[0]))
        zj = []
        for f, k in firms:
            e = W.enterprises[f]
            if e['province'] != '浙江省':
                continue
            is_subj = bool(subject and (subject in e['name'] or e['name'] in subject))
            zj.append(dict(code=f, name=e['name'], city=e['city'], products=k, verified=0, is_subject=is_subj))
        rows.append(dict(concept=cid, concept_name=W.concepts[cid]['name'], platform_l4=a['l4'], platform_l4_name=a['l4_name'], impact=z, first_period=first,
                         is_source=cid == source, firms=len(firms), firms_zj=len(zj), zj_firms=zj, zj_affected=[f for f in zj if not f['is_subject']]))
    return rows


def advise(sc: dict, res: dict, exposure: list) -> tuple[list, list]:
    dur = sc['duration']
    opts = [dict(id=s['id'], label=s['label'], max_peak=s['max_peak'], applicable=s['applicable'], in_time=s['iope']['status'] == 'ok', reason=s['iope']['reason']) for s in res['strategies']]
    adv, base = [], res['max_peak']
    timely = [o for o in opts if o['applicable'] and o['in_time']]
    later = [o for o in opts if o['applicable'] and not o['in_time']]
    best = lambda xs: min(xs, key=lambda o: o['max_peak'])   # 同值取先出现者，与 JS reduce(<) 一致
    if timely:
        b = best(timely)
        adv.append(dict(text=f"应急：{b['label']}，可把最大影响强度从 {f3(base)} 降到 {f3(b['max_peak'])}，且见效期短于本次持续期（{dur} 期）。",
                        basis=[f"推演：措施 {b['id']} 后最大影响强度 {f3(b['max_peak'])}", f"IOPE：{b['reason']}"], action='supplier-substitute'))
    else:
        adv.append(dict(text=f'本次冲击持续 {dur} 期，现有三类措施（备份供应、补链招商、扶持政策）都赶不上：应急只能靠库存与订单排产，优先盯住首批受影响的产品。',
                        basis=[f"IOPE：{o['label']} —— {o['reason']}" for o in opts], action='risk-handling'))
    if later:
        b = best(later)
        adv.append(dict(text=f"中长期：{b['label']}能把最大影响强度降到 {f3(b['max_peak'])}，作为降低该环节单点依赖的结构性安排。",
                        basis=[f"推演：措施 {b['id']} 后最大影响强度 {f3(b['max_peak'])}", f"IOPE：{b['reason']}"], action='recruitment' if b['id'] == 'reshore' else 'policy-execute'))
    keys = (res.get('resilience') or {}).get('key_nodes') or []
    if keys:
        k = keys[0]
        adv.append(dict(text=f"监测：{k['label']}是本次传导的枢纽（向下游扇出 {k['fanout']} 个产品），把它列为持续监测对象，跟踪交期与价格。",
                        basis=[f"推演：{k['label']} 影响峰值 {f3(k['peak'])}，扇出 {k['fanout']}", '韧性评估：关键节点排序'], action='emergency-coordinate'))
    src = next((e for e in exposure if e['is_source']), None)
    if src and src['zj_affected']:
        names = '、'.join(f['name'] for f in src['zj_affected'][:4])
        adv.append(dict(text=f"替代来源：同一环节（{src['platform_l4_name']}）省内还挂接 {len(src['zj_affected'])} 家其他企业，如 {names}，可作为替代供给的摸排对象。挂接尚未复核，需先核实产能与规格。",
                        basis=[f"企业产品表：{src['platform_l4']} 挂接 {src['firms']} 家，其中浙江 {src['firms_zj']} 家（挂接状态待复核）", '事件主体已从名单中剔除'], action='supplier-substitute'))
    down = [e for e in exposure if not e['is_source'] and e['zj_affected']]
    if down:
        e0 = down[0]
        for e in down[1:]:
            if e['impact'] > e0['impact'] or (e['impact'] == e0['impact'] and e['first_period'] < e0['first_period']):
                e0 = e
        names = '、'.join(f['name'] for f in e0['zj_affected'][:4])
        src_name = (src and src['concept_name']) or '上游产品'
        adv.append(dict(text=f"下游：{e0['platform_l4_name']}最先受冲击（第 {e0['first_period']} 期，影响强度 {f3(e0['impact'])}），省内挂接 {e0['firms_zj']} 家，如 {names}；建议摸排其{src_name}库存与在手订单。",
                        basis=[f"推演：{e0['concept_name']} 第 {e0['first_period']} 期到达，峰值 {f3(e0['impact'])}", f"企业产品表：{e0['platform_l4']} 浙江挂接 {e0['firms_zj']} 家（待复核）"], action='supply-match'))
    drops = [c for c in res['roadmap_chains'] if c['rating_drop'] > 0]
    if drops:
        adv.append(dict(text='链位势：' + '；'.join(f"{c['chain']}在冲击下由{c['rating_now']}降为{c['rating_after']}" for c in drops) + '。应在项目策划中把对应节点列入韧性检验。',
                        basis=[f"链位势模型：{c['chain']} 得分 {fixed(c['score_before'], 2)} → {fixed(c['score_after'], 2)}" for c in drops], action='task-supervise'))
    return opts, adv

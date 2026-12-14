"""test_run.py —— 统一推演内核（wlp/hub/sim/loop.py）的等价性与性质测试

必须先 `python -m wlp import`（或将仓库自带的 data/world_seed.db 复制成 data/world.db）。
  <python> tests/test_run.py

四条：
  一、等价性：不注入、不改边时，逐期口径与一次性引擎（sim.run）的 impact 序列、峰值、到达期完全相同
  二、干预：shock 注入使冲击更强、sub 干预使冲击更弱；时滞正确（at 之前不生效）
  三、图：注入落到子图外时，图按需长大；图坐标与全图视角一致
  四、无源：target=None 时能跑、且不产生任何 hit（项目出发的推演不靠传导）
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wlp.hub import sim  # noqa: E402
from wlp.hub.sim import loop  # noqa: E402
from wlp.platform import Platform  # noqa: E402

RESULTS = []


def case(name):
    def deco(fn):
        try:
            RESULTS.append((name, True, fn() or ''))
        except Exception as e:  # noqa: BLE001
            RESULTS.append((name, False, f'{type(e).__name__}: {e}\n{traceback.format_exc(limit=4)}'))
        return fn
    return deco


P = Platform()
W = P.W
CONCEPTS = [c for c in W.concepts if c in {d['upstream'] for d in W.dependencies} | {d['downstream'] for d in W.dependencies}]
ANCHOR = 'B4.02.04.U02' if 'B4.02.04.U02' in W.concepts else CONCEPTS[0]
CASES = [(ANCHOR, 'supply_cut', 0.75, 3, -1), (CONCEPTS[3], 'supply_cut', 0.5, 6, -1), (CONCEPTS[5], 'capacity_expand', 0.6, 6, 1),
         (CONCEPTS[7], 'demand_shift', 0.6, 6, 1), (CONCEPTS[9], 'tech_substitution', 0.6, 8, 1), (CONCEPTS[11], 'policy_support', 0.4, 9, 1),
         (CONCEPTS[2], 'firm_migration', 0.7, 6, -1), (ANCHOR, 'supply_cut', 1.0, 24, -1)]


@case('等价性：8 组情景下，统一内核与一次性引擎的 impact 序列逐数一致（含峰值、到达期、排序）')
def _():
    bad = []
    for concept, engine, mag, dur, pol in CASES:
        ref = sim.run(W, dict(concept=concept, engine=engine, magnitude=mag, duration=dur, polarity=pol))
        # 期数口径：一次性引擎恒按 conduct.maxPeriod 推演（duration 只影响 IOPE 窗口判断），内核默认同
        new = loop.run(W, dict(target=concept, engine=engine, severity=mag, duration=dur, polarity=pol))
        # 参考实现的 impact 不对外暴露，用 hits + 节点集合 + 峰值对齐
        rh = {h['concept']: h for h in ref['hits']}
        nh = {h['id']: h for h in new['hits']}
        if set(rh) != set(nh):
            bad.append(f'{concept}/{engine} 节点集不同：参考 {len(rh)} 内核 {len(nh)}，多 {sorted(set(nh) - set(rh))[:3]} 少 {sorted(set(rh) - set(nh))[:3]}')
            continue
        for c, h in rh.items():
            n = nh[c]
            # 参考结果统一取 3 位（util.round_tree），内核保留原值 → 按同一精度比对
            if round(n['peak'], 3) != h['peak'] or h['first_period'] != n['firstAt'] or h['peak_period'] != n['peakAt']:
                bad.append(f'{concept}/{engine} {c}: 参考 {h["peak"]}/{h["first_period"]}/{h["peak_period"]} 内核 {n["peak"]}/{n["firstAt"]}/{n["peakAt"]}')
                break
        # 排序：参考按峰值降序，内核亦然
        if [h['concept'] for h in ref['hits']] != [h['id'] for h in new['hits']]:
            bad.append(f'{concept}/{engine} hits 排序不同')
    assert not bad, '；'.join(bad[:6])


@case('等价性：图的边数与全图视角一致（无注入时不长图）')
def _():
    r = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.75, duration=3, polarity=-1, periods=3))
    v = sim.network.derive_view(sim.net_of(W), ANCHOR, 'supply_cut')
    assert r['view']['nodes'] == len(v['nodes']), f"节点 {r['view']['nodes']} vs {len(v['nodes'])}"
    assert r['view']['edges'] == len(v['edges']), f"边 {r['view']['edges']} vs {len(v['edges'])}"
    assert r['grown'] == [], f'不该长图：{r["grown"]}'


@case('干扰 · 冲击注入：第 4 期在冲击源再注入一份冲击，最大峰值不低于原结果，该期 timeline 有注入记录')
def _():
    base = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.5, duration=6, polarity=-1, periods=8))
    inj = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.5, duration=6, polarity=-1, periods=8),
                   interventions=[dict(at=4, kind='shock', node=ANCHOR, value=0.5, why='态势感知又发现一处停产')])
    p0 = base['hits'][0]['peak'] if base['hits'] else 0
    p1 = inj['hits'][0]['peak'] if inj['hits'] else 0
    assert p1 >= p0, f'注入后峰值应不低于原结果：{p0} → {p1}'
    assert any(x['injected'] for x in inj['timeline'] if x['t'] == 4), '第 4 期应有注入记录'


@case('干扰 · 可替代度：对受影响环节的入边做 sub，峰值下降；at 之前不生效')
def _():
    base = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.9, duration=8, polarity=-1, periods=8))
    top = base['hits'][0]['id'] if base['hits'] else None
    assert top, '应有受影响环节'
    net = sim.net_of(W)
    edges = [e for v, e in net.up.get(top, []) if v in set(base['impacts'])]
    assert edges, '受影响环节应有图内入边'
    late = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.9, duration=8, polarity=-1, periods=8),
                    interventions=[dict(at=7, kind='sub', node=top, value=0.5, why='补链项目投产')])
    assert late['hits'] and abs(late['hits'][0]['peak'] - base['hits'][0]['peak']) < 1e-9, '生效期在推演末尾，前几期峰值不该变'
    early = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.9, duration=8, polarity=-1, periods=8),
                     interventions=[dict(at=0, kind='sub', node=top, value=0.9, why='立即切换供应商')])
    assert early['view']['edges'] == base['view']['edges'], '边不应增减'
    assert (early['hits'][0]['peak'] if early['hits'] else 0) < base['hits'][0]['peak'], '第 0 期生效应压低峰值'


@case('干扰 · 图外注入：把冲击注入到圈层以外的环节，图按需长大，新增环节进图并可继续传导')
def _():
    full = sim.net_of(W)
    src = ANCHOR
    view = sim.network.derive_view(full, src, 'supply_cut')
    outside = [d['downstream'] for d in W.dependencies if d['downstream'] not in set(view['nodes']) and d['downstream'] in full.nodes]
    assert outside, '应存在圈层外的环节'
    node = outside[0]
    r = loop.run(W, dict(target=src, engine='supply_cut', severity=0.6, duration=4, polarity=-1, periods=6),
                 interventions=[dict(at=2, kind='shock', node=node, value=0.6, why='外部注入')])
    assert node in [n['id'] for n in r['nodes']], '注入环节应进图'
    assert node in r['grown'], '应记为 grown'


@case('无源推演：target=None 时不传导、无 hit，干预仍被记录（项目出发的推演）')
def _():
    r = loop.run(W, dict(target=None, engine='supply_cut', severity=0, duration=0, polarity=1, periods=5),
                 interventions=[dict(at=1, kind='sub', node=ANCHOR, value=0.3, why='项目投产')])
    assert r['hits'] == [], '没有冲击源不该有 hit'
    assert r['timeline'] and all(x['peak'] == 0 for x in r['timeline']), '全程峰值应为 0'


@case('链位势落地：冲击强度换算成链内节点降档与链评级变化，且与一次性引擎同口径')
def _():
    ref = sim.run(W, dict(concept=ANCHOR, engine='supply_cut', magnitude=0.9, duration=6, polarity=-1))
    r = loop.run(W, dict(target=ANCHOR, engine='supply_cut', severity=0.9, duration=6, polarity=-1, periods=6))
    got = loop.chains_under_impact(W, {h['id']: h['peak'] for h in r['hits']} | {ANCHOR: 0.9}, -1)
    a = sorted((c['chain_no'], c['rating_after'], c['rating_drop']) for c in ref['roadmap_chains'])
    b = sorted((c['chain_no'], c['rating_after'], c['rating_drop']) for c in got['roadmap_chains'])
    assert a == b, f'链位势不一致：{a} vs {b}'


if __name__ == '__main__':
    n = len(RESULTS)
    for name, ok, info in RESULTS:
        print(('  ✓ ' if ok else '  ✗ ') + name + ('' if ok else '\n      ' + info.replace('\n', '\n      ')))
    bad = [r for r in RESULTS if not r[1]]
    print(f'\n{n} 条通过 {n - len(bad)}，失败 {len(bad)}')
    sys.exit(1 if bad else 0)

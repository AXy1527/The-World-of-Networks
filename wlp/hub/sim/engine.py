"""engine.py —— 推演引擎：冲击传导、应对措施（IOPE）、韧性、谱半径、链位势降档

参考实现（只作对照，不加载）：
  industrial_agentic_rag_web/js/simulation.js   simConduct · simBuildPaths · simEvaluateStrategies · simCheckStrategyIOPE · simResilience
  industrial_agentic_rag_web/js/sim_theory.js   simInputMatrix · simSpectralRadius
  industrial_agentic_rag_web/js/plan_engine.js  chainScore · hasGap · classify（链位势）
  industrial_agentic_rag_web/js/wse_core.js     downgrade（κ↓）· planUnderShock（不行动基线）
口径与参考实现一致：浮点运算顺序、迭代顺序、取整方式（JS Math.round = 半数向上）都对齐，tests/test_parity.py 逐项比对。
"""
from __future__ import annotations

import math
from dataclasses import replace

from wlp.hub.sim.network import Network, derive_view, edge_in_rels
from wlp.hub.sim.rules import CHAIN_TH, NODE_SCORE, R4, SCENARIO_TYPES, STRATEGIES, P, impact_level, resilience_grade

jround = lambda x: math.floor(x + 0.5)          # JS Math.round
clamp01 = lambda x: max(0.0, min(1.0, x))


# ---------------------------------------------------------------- 冲击传导（逐期）
def conduct(net: Network, sc: dict, relief: float = 0.0) -> dict:
    """逐期推进：t 期强度超过阈值的节点，沿关系把 强度 × 依赖度 × (1 − 可替代度) × 衰减 传给邻居，时滞后到达。
    同期先快照再传，避免同期互相放大。"""
    st = SCENARIO_TYPES[sc['type']]
    sev = clamp01(sc['severity'] if sc.get('severity') is not None else 0.7)
    att, th, T = P('conduct.attenuation'), P('conduct.threshold'), P('conduct.maxPeriod')
    impact, arrival, first_hop, used = {}, {}, {}, set()
    src = sc['target']

    def series(i):
        if i not in impact:
            impact[i] = [0.0] * (T + 1)
        return impact[i]
    series(src)[0] = sev
    arrival[src] = 0
    for t in range(T + 1):
        snap = {i: s[t] for i, s in impact.items() if s[t] > th}
        for u, cur in snap.items():
            d = st['direction']
            nbs = net.up.get(u, []) if d == 'upstream' else (net.down.get(u, []) + net.up.get(u, [])) if d == 'both' else net.down.get(u, [])
            for v, e in nbs:
                if not edge_in_rels(e, st['rels']):
                    continue
                sub = clamp01(e.substitutability + relief)
                trans = cur * e.dependency * (1 - sub) * att
                if trans <= th:
                    continue
                used.add(e.key)
                at = min(T, t + e.lead_time)
                arr = series(v)
                arr[at] = min(1.0, arr[at] + trans)
                arrival.setdefault(v, at)
                first_hop.setdefault(v, (u, e))
    hits = []
    for i, s in impact.items():
        if i == src:
            continue
        peak = max(s)
        if peak <= th:
            continue
        last = next((t for t in range(len(s) - 1, -1, -1) if s[t] > th), 0)
        first = arrival.get(i, 0)
        hits.append(dict(id=i, label=net.label(i), peak=peak, firstAt=first, peakAt=s.index(peak), duration=max(1, last - first + 1), level=impact_level(peak), series=s[:]))
    hits.sort(key=lambda h: -h['peak'])
    return dict(scenario=sc, hits=hits, impactCount=len(hits), usedEdges=used, firstHop=first_hop, attenuation=att, threshold=th, maxPeriod=T)


def path_to(net: Network, sc: dict, res: dict, view_edges: list, target: str) -> list:
    """传导路径：前 8 个受影响产品沿首达跳回溯（参考 simBuildPaths）；其余沿视图中首条入边回溯（同一口径的补全）"""
    src = sc['target']
    if any(h['id'] == target for h in res['hits'][:8]):
        chain, cur, guard = [], target, 0
        while cur and cur != src and guard < 12:
            guard += 1
            fh = res['firstHop'].get(cur)
            chain.insert(0, cur)
            cur = fh[0] if fh else None
        return [src] + chain
    prev = {}
    for e in view_edges:
        prev.setdefault(e.target, e.source)
    out, cur, guard = [target], target, 0
    while cur != src and cur in prev and guard < 12:
        guard += 1
        cur = prev[cur]
        out.insert(0, cur)
    return out if out[0] == src else []


def used_edges(net: Network, res: dict) -> list:
    return [e for e in net.edges if e.key in res['usedEdges']]


def switch_period(avg_sub: float) -> int:
    return jround((1 - avg_sub) * P('recovery.switchFactor'))


# ---------------------------------------------------------------- 应对措施（IOPE：输入 · 输出 · 前提 · 效果）
def apply_strategy(net: Network, sc: dict, base: dict, sub: float, dep: float) -> Network:
    rels = SCENARIO_TYPES[sc['type']]['rels']
    hit = {(e.source, e.target, e.rel) for e in used_edges(net, base) if edge_in_rels(e, rels)}
    if not hit:
        return net
    return net.with_edges([replace(e, substitutability=clamp01(e.substitutability + sub), dependency=clamp01(e.dependency + dep))
                           if (e.source, e.target, e.rel) in hit else e for e in net.edges])


def check_iope(d: dict, ctx: dict) -> dict:
    pre = []
    for pid, label, test, hint in d['pre']:
        try:
            ok = bool(test(ctx))
        except Exception:  # noqa: BLE001
            ok = False
        pre.append(dict(id=pid, label=label, pass_=ok, hint='' if ok else hint))
    failed = [p for p in pre if not p['pass_']]
    win = d['window'](ctx)
    in_window = win <= ctx['duration']
    if failed:
        status, reason = 'no', '；'.join(f"{p['label']}不成立：{p['hint']}" for p in failed)
    elif not in_window:
        status, reason = 'partial', f"{d['window_label']}约 {win} 期，长于本次冲击持续期（{ctx['duration']} 期）——可作长期安排，救不了这次"
    else:
        status, reason = 'ok', f"{d['window_label']}约 {win} 期，短于冲击持续期（{ctx['duration']} 期），赶得上"
    return dict(status=status, reason=reason, window=win, in_window=in_window, horizon=d['horizon'], pre=[dict(id=p['id'], label=p['label'], passed=p['pass_'], hint=p['hint']) for p in pre])


def evaluate_strategies(net: Network, sc: dict, base: dict) -> dict:
    rels = SCENARIO_TYPES[sc['type']]['rels']
    aff = [e for e in used_edges(net, base) if edge_in_rels(e, rels)]
    if not aff:
        return dict(strategies=[], affected_edges=0)
    avg = sum(e.substitutability for e in aff) / len(aff)
    blk = P('edge.blocked')
    ctx = dict(affectedEdges=len(aff), altEdges=sum(1 for e in aff if e.substitutability >= blk), blockedCount=sum(1 for e in aff if e.substitutability < blk),
               switchPeriod=switch_period(avg), maxPeriod=base['maxPeriod'], duration=sc.get('duration') or 6, severity=sc.get('severity'))
    mp = lambda r: r['hits'][0]['peak'] if r['hits'] else 0
    out = []
    for d in STRATEGIES:
        io = check_iope(d, ctx)
        r = conduct(apply_strategy(net, sc, base, d['sub'], d['dep']), sc)
        out.append(dict(id=d['id'], label=d['label'], desc=d['desc'], impact_count=r['impactCount'], max_peak=mp(r), delta_peak=mp(r) - mp(base),
                        applicable=io['status'] != 'no', iope=io))
    return dict(strategies=out, affected_edges=len(aff))


# ---------------------------------------------------------------- 韧性与理论诊断
def resilience(net: Network, sc: dict, res: dict) -> dict:
    rels = SCENARIO_TYPES[sc['type']]['rels']
    aff = [e for e in used_edges(net, res) if edge_in_rels(e, rels)]
    blocked = [e for e in aff if e.substitutability < P('edge.blocked')]
    max_lead = max([e.lead_time for e in aff], default=0)
    avg = sum(e.substitutability for e in aff) / len(aff) if aff else 0.5
    recovery = max_lead + switch_period(avg)
    peak = res['hits'][0]['peak'] if res['hits'] else 0
    w = P('resilience.penalty')
    raw = max(0, min(100, 100 - len(blocked) * w['blocked'] - jround(peak * w['peak']) - min(w['recoveryCap'], recovery) - min(w['impactCap'], res['impactCount'] * w['impactPerNode'])))
    score = jround(raw * 10) / 10
    fw = P('keyNode.fanoutWeight')
    keys = [dict(id=h['id'], label=h['label'], peak=h['peak'], fanout=len(net.down.get(h['id'], [])), score=h['peak'] * (1 + len(net.down.get(h['id'], [])) * fw)) for h in res['hits'][:5]]
    keys.sort(key=lambda k: -k['score'])
    return dict(score=score, grade=resilience_grade(score), recovery=recovery, blocked=len(blocked), key_nodes=keys)


def spectral_radius(net: Network, iters: int = 60) -> float:
    """幂法求输入系数矩阵 A[i][j] = 依赖度 × (1 − 可替代度) 的谱半径；ρ < 1 时冲击收敛"""
    A = {}
    for e in net.edges:
        w = clamp01(e.dependency) * (1 - clamp01(e.substitutability))
        if w > 0:
            A.setdefault(e.source, {})
            A[e.source][e.target] = A[e.source].get(e.target, 0) + w
    ids = list(A)
    if not ids:
        return 0
    v = {i: 1 / math.sqrt(len(ids)) for i in ids}
    lam = 0
    for _ in range(iters):
        nv = {}
        for i in ids:
            for j, x in A[i].items():
                nv[j] = nv.get(j, 0) + x * v[i]
        norm = math.sqrt(sum(x * x for x in nv.values()))
        if not math.isfinite(norm) or norm < 1e-12:
            return 0
        v = {i: nv.get(i, 0) / norm for i in ids}
        lam = norm
    return lam


# ---------------------------------------------------------------- 链位势（路线图口径）
def chain_score(chain: dict, ratings: list) -> float:
    s = w = 0
    for n, r in zip(chain['nodes'], ratings):
        if r is None or not n['share']:
            continue
        s += r * n['share']
        w += n['share']
    return s / w if w else 0


def has_gap(chain: dict, ratings: list) -> bool:
    return any(r == 0 and n['rating'] is not None for n, r in zip(chain['nodes'], ratings))


def classify(score: float, gap: bool) -> int:
    k = 0 if score < CHAIN_TH[0] else 1 if score < CHAIN_TH[1] else 2 if score < CHAIN_TH[2] else 3
    return 2 if gap and k == 3 else k


def downgrade(z: float) -> int:
    for t, k in P('kappa.down'):
        if z >= t:
            return k
    return 0


def chain_under_shock(chain: dict, down: dict) -> dict:
    """不行动基线：链内节点按 κ↓ 降档后的链评级（以路线图官方评级为锚，加模型评级的变化量）"""
    base = [None if n['rating'] is None else NODE_SCORE[n['rating']] for n in chain['nodes']]
    shocked = [v if v is None or i not in down else max(0, v - down[i]) for i, v in enumerate(base)]
    s0, s1 = chain_score(chain, base), chain_score(chain, shocked)
    m0, m1 = classify(s0, has_gap(chain, base)), classify(s1, has_gap(chain, shocked))
    off = R4.index(chain['rating'])
    after = max(0, min(3, off + (m1 - m0)))
    return dict(score_before=s0, score_after=s1, rating_after=R4[after], rating_drop=off - after)


# ---------------------------------------------------------------- 一次完整推演
def simulate(net: Network, sc: dict, concept_roadmap: dict, chains: dict) -> dict:
    """sc = {concept, engine, magnitude, duration, polarity}。返回未取整的结果（调用方统一取 3 位）"""
    st = SCENARIO_TYPES.get(sc['engine'])
    if not st:
        raise ValueError(f"没有可计算的引擎类型：{sc['engine']}")
    s = dict(type=sc['engine'], target=sc['concept'], severity=sc['magnitude'], duration=sc['duration'])
    v = derive_view(net, sc['concept'], sc['engine'])
    vn = v['net']
    base = conduct(vn, s)
    ev = evaluate_strategies(vn, s, base)
    res = resilience(vn, s, base)
    hits = [dict(concept=h['id'], name=h['label'], peak=h['peak'], first_period=h['firstAt'], peak_period=h['peakAt'], duration=h['duration'], level=h['level'],
                 path=path_to(vn, s, base, v['edges'], h['id'])) for h in base['hits']]
    z = {sc['concept']: sc['magnitude'], **{h['id']: h['peak'] for h in base['hits']}}
    linked = []
    for cid, val in z.items():
        for key, chain_name, short in concept_roadmap.get(cid, []):
            linked.append(dict(key=key, chain_no=int(key[1:4]), node=int(key[6:]), chain=chain_name, node_name=short, concept=cid, concept_name=vn.label(cid) if cid in vn.nodes else cid,
                               z=val, downgrade=downgrade(val) if sc['polarity'] < 0 else 0))
    by_chain = {}
    for x in linked:
        if x['downgrade'] > 0:
            m = by_chain.setdefault(x['chain_no'], {})
            m[x['node']] = max(x['downgrade'], m.get(x['node'], 0))
    rc = []
    for no in sorted(by_chain):      # JS 对整数键按数值升序遍历
        c = chains[no]
        u = chain_under_shock(c, by_chain[no])
        rc.append(dict(chain_no=no, chain=c['name'], rating_now=c['rating'], target_2030=c['target'], downgraded_nodes=len(by_chain[no]), **u))
    return dict(engine_type=sc['engine'], engine_label=st['label'], direction=st['direction'],
                view=dict(nodes=len(v['nodes']), edges=len(v['edges']), depth=v['depth'], rho=spectral_radius(vn)),
                params=dict(attenuation=base['attenuation'], threshold=base['threshold'], max_period=base['maxPeriod']),
                impact_count=base['impactCount'], max_peak=base['hits'][0]['peak'] if base['hits'] else 0, hits=hits,
                edges=[dict(source=e.source, target=e.target, dependency=e.dependency, substitutability=e.substitutability, lead_time=e.lead_time, status=e.status) for e in v['edges']],
                nodes={i: dict(name=vn.label(i)) for i in v['nodes']},
                resilience=res, strategies=ev['strategies'], affected_edges=ev['affected_edges'], roadmap_nodes=linked, roadmap_chains=rc)

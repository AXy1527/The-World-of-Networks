"""plan.py —— 项目策划推演（外围应用）：项目组合 → 链内节点能力 → 链位势 → 2030 目标

参考 industrial_agentic_rag_web/js/plan_engine.js 重写（simulate / monteCarlo / sensitivity / shortfall / critical），
数值与参考实现一致（tests/test_platform.py 等价性检验）。在此之上加一件事：

  事件冲击叠加（shock）：把一次影响推演得到的「链内节点降档」（outcome.result.roadmap_nodes[].downgrade）作为
  基础评级的扣减，回答「这个事件的冲击如果持续，原方案还能不能达标、换个方案会不会更好」。
  冲击只改变本次策划的起点，不写回世界（推演在外围）。

参数（EFFECT / FLOOR / SUCCESS / 阈值）为推演侧我方设定，未校准。
"""
from __future__ import annotations

YEARS = [2027, 2029, 2030]
R5 = ['缺位', '薄弱', '一般', '较强', '领先']
R4 = ['薄弱', '一般', '较强', '领先']
NODE_SCORE = {'缺位': 0, '薄弱': 1, '一般': 2, '较强': 3, '领先': 4}
TH = [1.85, 2.65, 3.45]
EFFECT = {
    '续建': {'制造': [1, 1, 2], '研发': [1, 1, 1], '应用服务': [1, 1, 1]},
    '新建': {'制造': [0, 1, 2], '研发': [0, 1, 1], '应用服务': [0, 1, 1]},
    '招引': {'制造': [0, 1, 2], '研发': [0, 1, 1], '应用服务': [0, 1, 1]},
}
FLOOR = {'招引': [None, 2, 3]}
SUCCESS = {'当前主流': 0.85, '下一代': 0.7, '颠覆性': 0.5}
DEFAULT = {'cat': '制造', 'gen': '下一代'}


def _shift(g, d):
    return [max(0, (0 if i == 0 else g[i - 1]) if d < 0 else min(4, g[min(2, i + 1)])) for i in range(len(g))]


def _map_effect(fn):
    return {k: {c: fn(g) for c, g in v.items()} for k, v in EFFECT.items()}


PARAMS = {
    '基准': dict(label='基准', effect=EFFECT, floor=FLOOR, success=SUCCESS, k=1),
    '保守': dict(label='保守', effect=_map_effect(lambda g: _shift(g, -1)), floor={'招引': [None, None, 2]}, success=SUCCESS, k=0.8),
    '乐观': dict(label='乐观', effect=_map_effect(lambda g: _shift(g, 1)), floor={'招引': [2, 3, 3]}, success=SUCCESS, k=1.15),
}


def chain_score(chain, ratings=None):
    s = w = 0.0
    for i, n in enumerate(chain['nodes']):
        r = ratings[i] if ratings is not None else NODE_SCORE.get(n['rating'])
        if r is None or not n['share']:
            continue
        s += r * n['share']
        w += n['share']
    return s / w if w else 0


def has_gap(chain, ratings=None):
    return any((ratings[i] if ratings is not None else NODE_SCORE.get(n['rating'])) == 0 and n['rating'] is not None for i, n in enumerate(chain['nodes']))


def classify(score, gap):
    k = 0 if score < TH[0] else 1 if score < TH[1] else 2 if score < TH[2] else 3
    return 2 if gap and k == 3 else k


def base_ratings(chain):
    return [None if n['rating'] is None else NODE_SCORE[n['rating']] for n in chain['nodes']]


def local_cover(chain, ratings):
    a = w = 0.0
    for i, n in enumerate(chain['nodes']):
        if not n['share'] or ratings[i] is None:
            continue
        w += n['share']
        if ratings[i] >= 2:
            a += n['share']
    return a / w if w else 0


def schedule(p, prm=PARAMS['基准']):
    cat, nat = p.get('cat') or DEFAULT['cat'], p.get('nature') or '新建'
    eff = prm['effect'].get(nat) or prm['effect']['新建']
    g = eff.get(cat) or prm['effect']['新建'][DEFAULT['cat']]
    base = prm['success'].get(p.get('gen') or DEFAULT['gen'], 0.7) * (1.1 if nat == '续建' else 1) * prm['k']
    return dict(gain=g, floor=prm['floor'].get(nat) or [None, None, None], p=min(0.95, base))


def simulate(chains: list, projects: list, draw=None, params=None, shock: dict | None = None) -> dict:
    """chains：[{name, rating, target, nodes:[{share, rating}]}]；projects：[{chain(名), node, nature, cat, gen}]
    shock：{chain 名: {节点序号: 降档数}}，从基础评级扣减（不低于 0）；官方锚定仍按未冲击的基线（冲击造成的分档变化计入结果）"""
    prm = params or PARAMS['基准']
    by = {c['name']: c for c in chains}
    base = {c['name']: base_ratings(c) for c in chains}
    effects, linked, chain_only = {}, 0, 0
    for p in projects:
        if p['chain'] not in by:
            continue
        if p.get('node') is None:
            chain_only += 1
            continue
        sc = schedule(p, prm)
        if draw is not None and draw() > sc['p']:
            continue
        linked += 1
        effects.setdefault(p['chain'], {}).setdefault(p['node'], []).append(sc)
    base0 = {}
    for c in chains:
        r = base[c['name']]
        s = chain_score(c, r)
        base0[c['name']] = dict(score=s, model=classify(s, has_gap(c, r)), official=R4.index(c['rating']) if c['rating'] in R4 else -1)
    out = dict(years={}, linked=linked, chain_only=chain_only)
    for yi, y in enumerate([None] + YEARS):
        cs = {}
        for c in chains:
            r = list(base[c['name']])
            for ni, d in ((shock or {}).get(c['name']) or {}).items():
                if 0 <= ni < len(r) and r[ni] is not None:
                    r[ni] = max(0, r[ni] - d)
            m = effects.get(c['name'])
            if m and y:
                for ni, lst in m.items():
                    if ni >= len(r) or ni < 0 or r[ni] is None:
                        continue
                    best = r[ni]
                    for sc in lst:
                        v = r[ni] + sc['gain'][yi - 1]
                        f = sc['floor'][yi - 1]
                        if f is not None:
                            v = max(v, f)
                        best = max(best, v)
                    r[ni] = min(4, best)
            s, b = chain_score(c, r), base0[c['name']]
            model = classify(s, has_gap(c, r))
            k = max(0, min(3, b['official'] + (model - b['model'])))
            cs[c['name']] = dict(ratings=r, score=s, rating=k, model=model, cover=local_cover(c, r), gaps=sum(1 for x in r if x == 0))
        out['years'][y or 'base'] = dict(chains=cs)
    return out


class LCG:
    """与 JS 参考实现同一随机序列：s = imul(s, 1664525) + 1013904223（32 位无符号），返回 s / 2^32"""

    def __init__(self, seed=7):
        self.s = seed & 0xFFFFFFFF

    def __call__(self):
        self.s = (self.s * 1664525 + 1013904223) & 0xFFFFFFFF
        return self.s / 4294967296


def monte_carlo(chains, projects, n=200, seed=7, params=None, shock=None):
    rnd = LCG(seed)
    hit = {c['name']: 0 for c in chains}
    dist = {c['name']: [0, 0, 0, 0] for c in chains}
    for _ in range(n):
        r = simulate(chains, projects, draw=rnd, params=params, shock=shock)['years'][2030]['chains']
        for c in chains:
            t = R4.index(c['target']) if c['target'] in R4 else -1
            if r[c['name']]['rating'] >= t:
                hit[c['name']] += 1
            dist[c['name']][r[c['name']]['rating']] += 1
    return dict(p_target={k: v / n for k, v in hit.items()}, dist=dist, n=n)


def sensitivity(chain, projects, n=200, shock=None):
    out = {}
    t = R4.index(chain['target']) if chain['target'] in R4 else -1
    for k, prm in PARAMS.items():
        r = simulate([chain], projects, params=prm, shock=shock)['years'][2030]['chains'][chain['name']]
        mc = monte_carlo([chain], projects, n, 7, prm, shock)['p_target'][chain['name']] if projects else (1 if r['rating'] >= t else 0)
        out[k] = dict(rating=R4[r['rating']], hit=r['rating'] >= t, score=r['score'], p_target=mc)
    hits = [v['hit'] for v in out.values()]
    out['robust'] = all(h == hits[0] for h in hits)
    return out


def shortfall(chain):
    r, t = base_ratings(chain), R4.index(chain['target'])
    b0, off = classify(chain_score(chain, r), has_gap(chain, r)), R4.index(chain['rating'])
    steps = []
    cur = lambda: max(0, min(3, off + classify(chain_score(chain, r), has_gap(chain, r)) - b0))
    if cur() < t and t == 3:
        for i in range(len(chain['nodes'])):
            if r[i] == 0:
                r[i] = 1
                steps.append(i)
    guard = 0
    while cur() < t and guard < 80:
        guard += 1
        best = None
        for i, n in enumerate(chain['nodes']):
            if r[i] is None or r[i] >= 4 or not n['share']:
                continue
            if best is None or n['share'] > best[1]:
                best = (i, n['share'])
        if not best:
            break
        r[best[0]] += 1
        steps.append(best[0])
    nodes = {}
    for i in steps:
        nodes[i] = nodes.get(i, 0) + 1
    return dict(reached=cur() >= t, steps=len(steps), nodes=nodes)


def critical(score):
    return any(abs(score - t) < 0.05 for t in TH)


# ---------------------------------------------------------------- 平台用：一次完整评估
def evaluate(chain: dict, projects: list, shock: dict | None = None, n_mc=300, n_sens=120) -> dict:
    """一个方案的完整评估：逐年轨迹（基线 / 2027 / 2029 / 2030）、达标概率与 2030 分布、敏感性、临界、节点逐年评级"""
    sh = {chain['name']: shock} if shock else None
    sim = simulate([chain], projects, shock=sh)
    mc = monte_carlo([chain], projects, n_mc, 7, None, sh) if projects else None
    t = R4.index(chain['target'])
    years = []
    for y in ['base'] + YEARS:
        x = sim['years'][y]['chains'][chain['name']]
        years.append(dict(year=y, rating=R4[x['rating']], rating_idx=x['rating'], score=round(x['score'], 3), cover=round(x['cover'], 3), gaps=x['gaps'],
                          ratings=x['ratings'], critical=critical(x['score'])))
    last = years[-1]
    p = mc['p_target'][chain['name']] if mc else (1.0 if last['rating_idx'] >= t else 0.0)
    return dict(years=years, linked=sim['linked'], chain_only=sim['chain_only'], p_target=round(p, 3), reached=last['rating_idx'] >= t,
                dist=dict(zip(R4, mc['dist'][chain['name']])) if mc else None, sensitivity=sensitivity(chain, projects, n_sens, sh))

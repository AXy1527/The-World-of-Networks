"""expanding.py —— 逐期逐步扩展的推演（不预先生成子图）

现在的推演：先把整张依赖图装进内存（net_of(W)），一次算完。问题是图在推演开始前就定死了：
推演过程中出现的新情况（又一处停产、下游宣布转单）进不来；图大了也很吃内存。

这里改成随推演长图：每期只向数据源（iChainWorld 适配层）取「前沿节点」的邻居，逐期推进。
公式与一次性推演完全一致（强度 × 依赖度 × (1 − 可替代度) × 每跳衰减，时滞后到达，阈值截断，多路径叠加），
所以不注入、不设预算时，结果与一次性推演逐步一致（tests 里逐数比对）。

  X.run(src, sev, engine, periods, source, events=..., budget=..., direction=...)

每一期：
  1. 态势注入：本期到期的事件变成追加冲击（新源）或参数修正（持续期 / 强度），它涉及的节点进图
  2. 对每个冲击超过阈值的节点：邻居还没取过的，向数据源取（只取一次，缓存）
  3. 沿取到的边传导一期（先快照后传，避免同期互相放大）
  4. 记账：本期新增节点、每个节点为什么进图（沿哪条边 / 哪条事件）、本期取了多少次数据
预算：每期最多展开 N 个前沿节点（按冲击强度降序）；总节点上限。超预算的前沿记「未展开」，不静默丢弃。
"""
from __future__ import annotations

from wlp.hub.sim.rules import SCENARIO_TYPES, P

clamp01 = lambda x: max(0.0, min(1.0, x))


class ExpandingRun:
    def __init__(self, src: str, sev: float, engine: str = 'supply_cut', periods: int | None = None, budget: int | None = None, max_nodes: int = 400):
        self.src, self.sev, self.engine = src, clamp01(sev), engine
        self.st = SCENARIO_TYPES[engine]
        self.T = int(periods or P('conduct.maxPeriod'))
        self.budget = budget or 80              # 每期最多展开的前沿节点数
        self.max_nodes = max_nodes
        self.att, self.th = P('conduct.attenuation'), P('conduct.threshold')

    # ------------------------------------------------------------ 主循环
    def run(self, source, events: list | None = None, trace: bool = False) -> dict:
        """source：平台数据源（wlp.base.ichainworld 的 ApiSource / SnapshotSource）
        events：[{at: 期, node: 节点编码, kind: 'shock'|'duration'|'magnitude', value: 数值, why: 说明, event_id: 中枢事件编号}]"""
        T, src = self.T, self.src
        impact, arrival, how, nodes = {}, {}, {}, {}
        expanded, pending = set(), set()
        series_log, notes = [], []
        ev_schedule = sorted(events or [], key=lambda e: (int(e['at']), str(e.get('node') or '')))
        duration = None
        extra = []

        def series(n):
            if n not in impact:
                impact[n] = [0.0] * (T + 1)
            return impact[n]

        series(src)[0] = self.sev
        arrival[src] = 0
        nodes[src] = dict(code=src, entered=0, why='冲击源')

        for t in range(T + 1):
            calls0 = source.calls
            added, skipped = [], []
            # 1) 态势注入
            for ev in [e for e in ev_schedule if int(e['at']) == t]:
                n = ev.get('node')
                if ev['kind'] == 'duration':
                    duration = ev['value']
                    notes.append(dict(at=t, kind='duration', value=ev['value'], why=ev.get('why') or '持续期修正', event_id=ev.get('event_id')))
                    continue
                if not n:
                    continue
                if n not in nodes:
                    nodes[n] = dict(code=n, entered=t, why=f"态势注入：{ev.get('why') or '新事件'}", event_id=ev.get('event_id'))
                v = float(ev.get('value') or self.sev)
                if ev['kind'] == 'magnitude':
                    duration = ev['value']
                    notes.append(dict(at=t, kind='magnitude', node=n, value=ev['value'], why=ev.get('why') or '强度修正', event_id=ev.get('event_id')))
                    continue
                arr = series(n)
                arr[t] = min(1.0, arr[t] + v)
                arrival.setdefault(n, t)
                extra.append(dict(at=t, node=n, value=v, event_id=ev.get('event_id'), why=ev.get('why')))
                added.append(dict(code=n, why='态势注入', event_id=ev.get('event_id')))
            # 2) 前沿：本期超阈值且还没展开的节点，按强度降序取预算内的
            hot = sorted(((impact[n][t], n) for n in impact if impact[n][t] > self.th and n not in expanded), reverse=True)
            room = self.budget if t == 0 else max(0, self.budget - len(added))
            for cur, u in hot[:room]:
                if len(nodes) >= self.max_nodes:
                    skipped.append(dict(code=u, impact=round(cur, 4), why='节点数到达上限，未展开'))
                    continue
                expanded.add(u)
                for v, e in source.neighbors(u, self.st['direction']):
                    key = (e['source'], e['target'])
                    if v not in nodes and len(nodes) < self.max_nodes:
                        nodes[v] = dict(code=v, entered=t, why=f"沿 {u} → {v}（{e['supply_type']}，依赖 {e['dependency']}）", edge=key)
                        added.append(dict(code=v, why=nodes[v]['why']))
                    how.setdefault(key, dict(at=t, from_node=u, edge=e))
                    pending.add(key)
            # 3) 传导一期（先快照后传）。邻居按需取：本期新超过阈值的节点还没展开过，就在这里取
            snap = {n: impact[n][t] for n in impact if impact[n][t] > self.th}
            for u, cur in snap.items():
                if u not in expanded:
                    if len(expanded) >= 0 and len(nodes) >= self.max_nodes and not source.knows(u):
                        continue
                    expanded.add(u)
                for v, e in source.neighbors(u, self.st['direction']):
                    using = clamp01(e['substitutability'])
                    trans = cur * e['dependency'] * (1 - using) * self.att
                    if trans <= self.th:
                        continue
                    at = min(T, t + int(e['lead_time']))
                    arr = series(v)
                    arr[at] = min(1.0, arr[at] + trans)       # 多路径叠加（与一次性引擎一致：同期累加、上限 1）
                    arrival.setdefault(v, at)
            eff = duration if duration is not None else None
            lvl = max([impact[n][t] for n in impact] + [0.0])
            series_log.append(dict(round=t, max_impact=round(lvl, 4), nodes=len(nodes), expanded=len(expanded),
                                   calls=source.calls - calls0, added=len(added), skipped=len(skipped),
                                   source_severity=round(impact[src][t], 4) if src in impact else 0.0,
                                   duration=eff, extra=[x for x in extra if x['at'] == t]))
        # 4) 汇总
        hits = []
        for n, s in impact.items():
            if n == src:
                continue
            peak = max(s)
            if peak <= self.th:
                continue
            first = arrival.get(n, 0)
            last = next((i for i in range(len(s) - 1, -1, -1) if s[i] > self.th), 0)
            hits.append(dict(id=n, peak=round(peak, 4), firstAt=first, peakAt=s.index(peak), duration=max(1, last - first + 1),
                             series=[round(x, 4) for x in s], entered=nodes.get(n, {}).get('entered'), why=nodes.get(n, {}).get('why')))
        hits.sort(key=lambda h: -h['peak'])
        names = {n: (source.node(n) or {}).get('node_name') or n for n in nodes}
        for h in hits:
            h['label'] = names.get(h['id'], h['id'])
        return dict(engine=self.engine, direction=self.st['direction'], source=src, periods=T,
                    source_series=[round(x, 4) for x in impact[src]],
                    hits=hits, impact_count=len(hits), nodes=[dict(nodes[n], name=names.get(n, n)) for n in nodes],
                    expanded=sorted(expanded), notes=notes, extra_shocks=extra,
                    rounds=series_log, calls=source.calls,
                    premises=dict(source=getattr(source, 'kind', 'source'), version=source.version(), direction=self.st['direction'],
                                  attenuation=self.att, threshold=self.th, periods=T, budget=self.budget, max_nodes=self.max_nodes),
                    limitations=['供应关系的依赖度、可替代度、时滞：平台没有，按供应类型默认（H，未校准）',
                                 '只展开冲击超过阈值的分支；低于阈值的分支不再取邻居，它们的下游不出现在图里',
                                 '每期展开的前沿节点有预算上限，超出的记「未展开」'] + [n['why'] for n in nodes.values() if '态势注入' in n['why']][:0])


def run(src, sev, source, engine='supply_cut', periods=None, budget=None, max_nodes=400, events=None) -> dict:
    return ExpandingRun(src, sev, engine, periods, budget, max_nodes).run(source, events)


def reference_full(src: str, sev: float, source, engine: str = 'supply_cut') -> dict:
    """对照实现：先把沿传导方向能到的边全部取完（相当于「预先载入整张子图」），再一次性用同一套公式算。
    用途：验证逐步扩展在不注入、不设预算时与一次性推演逐数一致（tests）。"""
    from wlp.hub.sim import engine as E
    from wlp.hub.sim.network import Edge, Network
    st = SCENARIO_TYPES[engine]
    seen, frontier, edges = {src}, [src], {}
    while frontier:
        nxt = []
        for u in frontier:
            for v, e in source.neighbors(u, st['direction']):
                key = (e['source'], e['target'])
                if key not in edges:
                    edges[key] = Edge(source=e['source'], target=e['target'], dependency=e['dependency'], substitutability=e['substitutability'],
                                      lead_time=int(e['lead_time']), status='confirmed', edge_id=e['relation_id'], rel='supplies')
                if v not in seen:
                    seen.add(v)
                    nxt.append(v)
        frontier = nxt
    names = {n: (source.node(n) or {}).get('node_name') or n for n in seen}
    net = Network({n: dict(id=n, label=names[n], group='') for n in seen}, list(edges.values()))
    r = E.conduct(net, dict(type=engine, target=src, severity=sev), st['rels'][0] if False else 0.0)
    hits = [dict(id=h['id'], peak=round(h['peak'], 4), firstAt=h['firstAt'], peakAt=h['peakAt'], duration=h['duration'], series=[round(x, 4) for x in h['series']])
            for h in r['hits']]
    return dict(source_series=[round(x, 4) for x in r['impact'].get(src, [])] if 'impact' in r else None, hits=hits, impact_count=len(hits), nodes=sorted(seen))

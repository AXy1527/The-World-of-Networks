"""loop.py —— 统一推演内核：一张网 · 逐期状态 · 干预

第一性原理
----------
推演只做一件事：**世界在时间上怎么变**。

  · 世界 = 网链（产品环节为点、依赖关系为边；边上有依赖度、可替代度、时滞）
  · 状态 = 每个环节逐期的冲击强度（0—1 相对量）
  · 演化 = 本期超过阈值的环节，沿边把「强度 × 依赖度 × (1 − 可替代度) × 每跳衰减」传给邻居，时滞后到达
  · 干预 = 只在某几期做两件事之一：
        ① shock  在某个环节上加一份冲击（突发事件、态势感知后续事件、用户随手注入）
        ② sub    提升某些边的可替代度（主体切换供应商 / 政府保供协调 / 扶持政策 / 补链项目投产）

于是原来的三个模块不是三套东西，而是同一次运行的三种干预组合与三种观察视角：

  影响推演   = 跑 T 期，无干预                        → 看网络（冲击传到哪、多强、多久）
  多主体推演 = 跑 T 期，主体每期决策产生带时滞的干预    → 看主体（谁在哪期出手、管不管用）
  项目策划   = 项目产生带时滞的干预 + 改节点能力        → 看链位势（2030 能不能达标）

口径与 wlp/hub/sim/engine.py 的一次性引擎**逐数一致**：本模块把 conduct 的循环体拆成逐期 step，
不注入、不改边时，impact 序列、hits 排序、峰值、到达期完全相同（tests/test_run.py 逐项比对）。
"""
from __future__ import annotations

from wlp.hub.sim import net_of
from wlp.hub.sim.engine import downgrade, spectral_radius
from wlp.hub.sim.network import Edge, Network, derive_view, edge_in_rels
from wlp.hub.sim.rules import P, SCENARIO_TYPES, impact_level

clamp01 = lambda x: max(0.0, min(1.0, x))


# ---------------------------------------------------------------- 传导状态机
class Conduction:
    """一张网、若干源、逐期推进。语义与 engine.conduct 一致，只是可在中途干预"""

    def __init__(self, engine_id: str, periods: int):
        self.engine = engine_id
        self.st = SCENARIO_TYPES[engine_id]
        self.T = int(periods)
        self.att, self.th = P('conduct.attenuation'), P('conduct.threshold')
        self.impact: dict[str, list] = {}
        self.arrival: dict[str, int] = {}
        self.first_hop: dict[str, tuple] = {}
        self.used: set[str] = set()
        self.seeds: list = []

    def series(self, n: str) -> list:
        if n not in self.impact:
            self.impact[n] = [0.0] * (self.T + 1)
        return self.impact[n]

    def seed(self, node: str, t: int, value: float, why: str = '', ref: str | None = None) -> dict:
        t = max(0, min(self.T, int(t)))
        v = clamp01(value)
        arr = self.series(node)
        arr[t] = min(1.0, arr[t] + v)
        self.arrival.setdefault(node, t)
        rec = dict(at=t, node=node, value=round(v, 4), why=why, ref=ref)
        self.seeds.append(rec)
        return rec

    def step(self, t: int, net: Network, bonus: dict | None = None) -> dict:
        """推进到第 t 期：先快照本期超阈值的环节，再沿边传给邻居（时滞后到达、多路径叠加、上限 1）"""
        bonus = bonus or {}
        snap = {i: s[t] for i, s in self.impact.items() if s[t] > self.th}
        for u, cur in snap.items():
            d = self.st['direction']
            nbs = net.up.get(u, []) if d == 'upstream' else (net.down.get(u, []) + net.up.get(u, [])) if d == 'both' else net.down.get(u, [])
            for v, e in nbs:
                if not edge_in_rels(e, self.st['rels']):
                    continue
                sub = clamp01(e.substitutability + bonus.get(e.key, 0.0))
                trans = cur * e.dependency * (1 - sub) * self.att
                if trans <= self.th:
                    continue
                self.used.add(e.key)
                at = min(self.T, t + e.lead_time)
                arr = self.series(v)
                arr[at] = min(1.0, arr[at] + trans)
                self.arrival.setdefault(v, at)
                self.first_hop.setdefault(v, (u, e))
        return {n: s[t] for n, s in self.impact.items() if s[t] > 0}

    def hits(self, exclude=()) -> list:
        out = []
        for i, s in self.impact.items():
            if i in exclude:
                continue
            peak = max(s)
            if peak <= self.th:
                continue
            first = self.arrival.get(i, 0)
            last = next((t for t in range(len(s) - 1, -1, -1) if s[t] > self.th), 0)
            out.append(dict(id=i, peak=peak, firstAt=first, peakAt=s.index(peak), duration=max(1, last - first + 1),
                            level=impact_level(peak), series=s[:]))
        out.sort(key=lambda h: -h['peak'])
        return out


# ---------------------------------------------------------------- 传导状态机 v2（rules_v2.py）
class Conduction2:
    """v2：通道 · 库存缓冲 · 替代爬坡 · 多源 noisy-OR · 余波 · 牛鞭放大。接口与 Conduction 相同，可直接替换。

    每期 settle(t) 先结算各环节本期强度：
        s[n][t] = OR( 外部冲击 ext[n][t] ,  max( 传入 arr[n][t] , 余波 persist × s[n][t−1] ) )
    再 step(t) 沿边传出：
        缺口 need = s[u][t]；库存先顶 covered = min(库存, need)，库存 −= covered（无缺口时每期回补）
        可替代 sub = (边可替代度 × 情景折扣) × 爬坡 min(1, (k+1)/通道切换期) + 干预增量
        传出 = (need − covered) × 依赖度 × 通道权重 × 情景折扣 × 衰减 × 牛鞭 × (1 − sub)  → t + 时滞 到达，noisy-OR 合成
    """
    rules = 'v2'

    def __init__(self, engine_id: str, periods: int, preset: str, target: str | None = None):
        from wlp.hub.sim import rules_v2 as R2
        self.R2 = R2
        self.engine = engine_id
        self.st = SCENARIO_TYPES[engine_id]
        self.preset = R2.PRESETS[preset]
        self.m = self.preset['mods']
        self.T = int(periods)
        self.att, self.th = R2.G('attenuation'), R2.G('threshold')
        self.target = target
        self.impact: dict[str, list] = {}
        self.ext: dict[str, list] = {}
        self.arr: dict[str, list] = {}
        self.arrival: dict[str, int] = {}
        self.first_hop: dict[str, tuple] = {}
        self.used: set[str] = set()
        self.seeds: list = []
        self.inv: dict[str, float] = {}       # 边 → 下游手里还剩的库存（月）
        self.onset: dict[str, int] = {}       # 边 → 首次出现缺口的期（替代爬坡起点）
        self.held: dict[str, int] = {}        # 边 → 被库存挡住的期数
        self.explain: dict[str, dict] = {}    # 环节 → 首次受影响的原因
        self.cover: dict[str, float] = {}     # 环节 → 本地新增供给抵掉的缺口比例（项目投产）

    def _z(self):
        return [0.0] * (self.T + 1)

    def series(self, n: str) -> list:
        if n not in self.impact:
            self.impact[n] = self._z()
        return self.impact[n]

    def seed(self, node: str, t: int, value: float, why: str = '', ref: str | None = None) -> dict:
        t = max(0, min(self.T, int(t)))
        v = clamp01(value)
        e = self.ext.setdefault(node, self._z())
        e[t] = 1 - (1 - e[t]) * (1 - v)
        self.series(node)
        rec = dict(at=t, node=node, value=round(v, 4), why=why, ref=ref)
        self.seeds.append(rec)
        return rec

    def settle(self, t: int):
        nodes = set(self.ext) | set(self.arr) | {n for n, s in self.impact.items() if t > 0 and s[t - 1] > 0}
        for n in nodes:
            x = (self.ext.get(n) or self._z())[t]
            a = (self.arr.get(n) or self._z())[t]
            prev = self.impact[n][t - 1] if t > 0 and n in self.impact else 0.0
            keep = 0.0 if n == self.target else self.m['persist'] * prev
            v = (1 - (1 - x) * (1 - max(a, keep))) * (1 - min(0.95, self.cover.get(n, 0.0)))
            self.series(n)[t] = min(1.0, v)
            if v > self.th and n not in self.arrival:
                self.arrival[n] = t

    def _channel(self, e):
        return self.R2.CHANNELS.get(e.relation_type) or self.R2.CHANNELS[self.R2.DEFAULT_CHANNEL]

    def step(self, t: int, net: Network, bonus: dict | None = None) -> dict:
        bonus = bonus or {}
        self.settle(t)
        m, d = self.m, self.st['direction']
        for u, s in list(self.impact.items()):
            need = s[t]
            nbs = net.up.get(u, []) if d == 'upstream' else (net.down.get(u, []) + net.up.get(u, [])) if d == 'both' else net.down.get(u, [])
            for v, e in nbs:
                if not edge_in_rels(e, self.st['rels']):
                    continue
                ch = self._channel(e)
                cap = ch['inv'] * m['inv'] if m['buffer'] else 0.0
                if need <= self.th:
                    if e.key in self.inv:
                        self.inv[e.key] = min(cap, self.inv[e.key] + self.R2.G('refill'))
                    continue
                self.onset.setdefault(e.key, t)
                left = self.inv.setdefault(e.key, cap)
                covered = min(left, need)
                self.inv[e.key] = left - covered
                gap = need - covered
                if gap <= 1e-9:
                    self.held[e.key] = self.held.get(e.key, 0) + 1
                    continue
                ramp = min(1.0, (t - self.onset[e.key] + 1) / ch['switch']) if m['ramp'] else 1.0
                sub = clamp01(e.substitutability * m['sub'] * ramp + bonus.get(e.key, 0.0))
                hop_amp = m['amp'] if d == 'upstream' else 1.0
                trans = min(self.R2.G('amp_cap'), gap * e.dependency * ch['w'] * m['w'] * self.att * hop_amp) * (1 - sub)
                if trans <= self.th:
                    continue
                self.used.add(e.key)
                at = min(self.T, t + e.lead_time)
                a = self.arr.setdefault(v, self._z())
                a[at] = 1 - (1 - a[at]) * (1 - trans)
                self.series(v)
                if v not in self.first_hop:
                    self.first_hop[v] = (u, e)
                    self.explain[v] = dict(via=u, channel=ch['label'], channel_id=e.relation_type or self.R2.DEFAULT_CHANNEL, sent_at=t, arrive_at=at,
                                           held=self.held.get(e.key, 0), sub=round(sub, 3), ramp=round(ramp, 2), lead=e.lead_time,
                                           dependency=round(e.dependency, 3), inferred=e.status == 'inferred')
        return {n: s[t] for n, s in self.impact.items() if s[t] > 0}

    hits = Conduction.hits


# ---------------------------------------------------------------- 活图（可长、可改边）
class LiveNet:
    """推演中的图：从冲击源的可达子图起步；注入落到图外环节时按需补邻居；边上叠加可替代度增量"""

    def __init__(self, full: Network, engine_id: str, target: str | None):
        self.full, self.engine = full, engine_id
        self.st = SCENARIO_TYPES[engine_id]
        view = derive_view(full, target, engine_id) if target else dict(nodes=[], edges=[])
        self.nodes: dict = {i: full.nodes[i] for i in view['nodes'] if i in full.nodes}
        self.edges: dict = {e.key: e for e in view['edges']}
        self.grown: list = []

    def ensure(self, node: str) -> bool:
        """把图外环节接进来（取它在全图里、沿本情景方向的邻居）"""
        if node in self.nodes:
            return True
        if node not in self.full.nodes:
            return False
        self.nodes[node] = self.full.nodes[node]
        d = self.st['direction']
        nbs = self.full.up.get(node, []) if d == 'upstream' else (self.full.down.get(node, []) + self.full.up.get(node, [])) if d == 'both' else self.full.down.get(node, [])
        for v, e in nbs:
            if not edge_in_rels(e, self.st['rels']):
                continue
            self.edges.setdefault(e.key, e)
            if v in self.full.nodes:
                self.nodes[v] = self.full.nodes[v]
        self.grown.append(node)
        return True

    def net(self, bonus: dict | None = None) -> Network:
        bonus = bonus or {}
        if not bonus:
            return Network(self.nodes, list(self.edges.values()))
        edges = [Edge(e.source, e.target, e.dependency, clamp01(e.substitutability + bonus.get(e.key, 0.0)), e.lead_time,
                      e.status, e.edge_id, e.relation_type, e.rel) if e.key in bonus else e for e in self.edges.values()]
        return Network(self.nodes, edges)

    def incoming(self, concept: str) -> list:
        return [e for e in self.edges.values() if e.target == concept and edge_in_rels(e, self.st['rels'])]

    def label(self, i: str) -> str:
        return (self.nodes.get(i) or {}).get('label') or i

    @property
    def node_ids(self) -> list:
        return list(self.nodes)


# ---------------------------------------------------------------- 干预 → 生效表
def _sub_targets(it: dict, live: LiveNet) -> list:
    """sub 作用的边：默认 = 进入该环节的边（下游找到替代来源）；scope='out' = 从该环节出发的边
    （项目在该环节新增本地供给，下游对它的依赖更可替代）；node=None = 全部受影响依赖"""
    node = it.get('node')
    if not node:
        return [e for e in live.edges.values() if edge_in_rels(e, live.st['rels'])]
    if it.get('scope') == 'out':
        return [e for e in live.edges.values() if e.source == node and edge_in_rels(e, live.st['rels'])]
    if it.get('scope') == 'both':
        return [e for e in live.edges.values() if (e.source == node or e.target == node) and edge_in_rels(e, live.st['rels'])]
    return live.incoming(node)


# ---------------------------------------------------------------- 一次完整运行
def run(W, spec: dict, interventions: list | None = None, decide=None, max_nodes: int = 4000, on_step=None) -> dict:
    """统一推演。

    spec = {engine, target, severity, duration, periods, polarity,
            sustain=是否持续冲击（停产期内每期都施加）、cover=可调用 t→已补上的缺口、max_nodes}
      target=None 表示没有冲击源（从项目出发）：不传导，只统计干预
    interventions = [{at, kind:'shock'|'sub', node, value, why, source, ref}]
    decide(t, obs) -> [intervention, ...] 每期追加干预（多主体推演走这里）；带 at 表示未来生效
    on_step(t, frame) 每期推进完回调一次（逐期推送给前端看过程）：frame = {t, impact{环节: 强度}, arrived[], injected[], decisions[], peak, affected, grown[]}
    """
    engine_id = spec['engine']
    if engine_id not in SCENARIO_TYPES:
        raise ValueError(f'没有可计算的引擎类型：{engine_id}')
    T = int(spec.get('periods') or P('conduct.maxPeriod'))
    spec = dict(spec, periods=T)
    target = spec.get('target')
    full = net_of(W)
    live = LiveNet(full, engine_id, target)
    v2 = spec.get('rules') == 'v2'
    if v2:
        from wlp.hub.sim import rules_v2 as R2
        preset = spec.get('preset') or R2.ENGINE_PRESET.get(engine_id, 'halt')
        cond = Conduction2(engine_id, T, preset, target)
        shape = spec.get('shape') or R2.PRESETS[preset]['shape']
    else:
        cond = Conduction(engine_id, T)
    if target:
        if target not in full.nodes:
            raise ValueError(f'锚点不在依赖图上：{target}')
        if not spec.get('sustain') and not v2:          # 持续冲击由主循环逐期施加（含第 0 期），这里不重复
            cond.seed(target, 0, float(spec.get('severity') or 0), '冲击源')

    queue = []
    for i in (interventions or []):
        i = dict(i, at=int(i.get('at') or 0))
        # 持续型冲击（突发停产 N 期）：拆成 N 期、每期一份
        if i.get('kind') in ('sub', 'cover') and int(i.get('ramp') or 1) > 1:
            n = int(i['ramp'])
            for k in range(n):
                queue.append(dict(i, at=i['at'] + k, part=k, value=float(i['value']) / n, total=float(i['value'])))
            continue
        n = int(i.get('duration') or 1) if i.get('kind') == 'shock' else 1
        for k in range(max(1, n)):
            queue.append(dict(i, at=i['at'] + k, part=k) if n > 1 else i)
    queue.sort(key=lambda i: (i['at'], str(i.get('node') or '')))
    bonus: dict[str, float] = {}
    ledger, timeline = [], []
    sustain = bool(spec.get('sustain'))
    dur0 = int(spec.get('duration') or 0)
    cover = spec.get('cover')
    for t in range(T + 1):
        # 0) 持续冲击：停产期内每期在冲击源施加一份冲击；替代产能已补上的部分先扣掉
        injected = []
        if target and v2:
            t0 = int(spec.get('start') or 0)
            mag = R2.shape_at(shape, t - t0, dur0, float(spec.get('severity') or 0)) if t >= t0 else 0.0
            if cover and mag > 0:
                mag = max(0.0, mag - float(cover(t) or 0))
            if mag > 0:
                injected.append(dict(cond.seed(target, t, mag, '冲击源' if t < dur0 else '复产爬坡', 'sustain'), source='sustain'))
        elif target and sustain and t < dur0:
            mag = float(spec.get('severity') or 0)
            if cover:
                mag = max(0.0, mag - float(cover(t) or 0))
            if mag > 0:
                injected.append(dict(cond.seed(target, t, mag, '持续冲击', 'sustain'), source='sustain'))
        # 1) 本期到期的干预（含此前 decide 排到本期的）
        now = [i for i in queue if i['at'] == t]
        queue = [i for i in queue if i['at'] > t]
        applied = []
        # 先处理 shock（可能把新环节拉进图），再处理 sub（才能作用到新边）
        for it in sorted(now, key=lambda i: i['kind'] != 'shock'):
            if it['kind'] == 'shock':
                if len(live.nodes) >= max_nodes:
                    ledger.append(dict(it, applied=0, note='节点数到达上限，注入未生效'))
                    continue
                live.ensure(it['node'])
                injected.append(dict(cond.seed(it['node'], t, it['value'], it.get('why') or '注入冲击', it.get('ref')), source=it.get('source') or 'manual'))
                if not it.get('part'):
                    ledger.append(dict(it, applied=1))
            elif it['kind'] == 'cover':
                if not v2:
                    ledger.append(dict(it, applied=0, note='补缺口只在 v2 规则下生效'))
                    continue
                live.ensure(it['node'])
                cond.cover[it['node']] = min(0.95, cond.cover.get(it['node'], 0.0) + float(it['value']))
                if not it.get('part'):
                    ledger.append(dict(it, value=it.get('total', it['value']), applied=1))
            elif it['kind'] == 'sub':
                tgs = _sub_targets(it, live)
                if not tgs:
                    if not it.get('part'):
                        ledger.append(dict(it, value=it.get('total', it['value']), applied=0,
                                           note='该环节在本次推演的图上没有' + ('下游' if it.get('scope') == 'out' else '上游') + '依赖边，替代作用没有落到图上'))
                    continue
                v = float(it['value'])
                for e in tgs:
                    bonus[e.key] = min(0.9, bonus.get(e.key, 0.0) + v)
                applied.append(it)
                if not it.get('part'):
                    ledger.append(dict(it, value=it.get('total', it['value']), applied=len(tgs), edges=[e.key for e in tgs][:12]))
        # 2) 决策：看完本期状态再决定（返回的干预按 at 排入队列，可带时滞）
        decisions = []
        if decide:
            if v2:
                cond.settle(t)
            obs = dict(t=t, impact={n: s[t] for n, s in cond.impact.items()},
                       source_severity=cond.impact.get(target, [0.0] * (T + 1))[t] if target else 0.0,
                       duration=int(spec.get('duration') or 0), bonus=dict(bonus), nodes=len(live.nodes))
            decisions = [dict(x, at=int(x.get('at', t)), source=x.get('source') or 'agent') for x in (decide(t, obs) or [])]
            queue += sorted([d for d in decisions if d['at'] > t], key=lambda i: (i['at'], str(i.get('node') or '')))
            queue.sort(key=lambda i: (i['at'], str(i.get('node') or '')))
            # 立即生效的（at == t）在下一轮循环处理不到，这里直接办
            for d in [d for d in decisions if d['at'] == t]:
                if d['kind'] == 'shock':
                    live.ensure(d['node'])
                    injected.append(dict(cond.seed(d['node'], t, d['value'], d.get('why') or '主体行动', d.get('ref')), source=d['source']))
                elif d['kind'] == 'sub':
                    tgs = _sub_targets(d, live)
                    for e in tgs:
                        bonus[e.key] = min(0.9, bonus.get(e.key, 0.0) + float(d['value']))
                    ledger.append(dict(d, applied=len(tgs), edges=[e.key for e in tgs][:12]))
        # 3) 传导一期
        grown0 = len(live.grown)
        snap = cond.step(t, live.net(bonus), bonus)
        timeline.append(dict(t=t, peak=round(max([v for n, v in snap.items() if n != target] + [0.0]), 4),
                             affected=sum(1 for n, v in snap.items() if n != target and v > cond.th),
                             source=round(cond.impact.get(target, [0.0] * (T + 1))[t], 4) if target else 0.0,
                             injected=len(injected), relief_edges=sum(1 for k in bonus if bonus[k] > 0),
                             decisions=[dict(kind=d['kind'], node=d.get('node'), value=d.get('value'), why=d.get('why'), source=d.get('source'), at=d['at']) for d in decisions]))
        if on_step:
            on_step(t, dict(t=t, impact={n: round(v, 4) for n, v in snap.items() if v > 0.0005},
                            arrived=[n for n, a in cond.arrival.items() if a == t and n != target],
                            injected=[dict(node=x['node'], value=x['value'], why=x.get('why'), source=x.get('source')) for x in injected if x.get('source') != 'sustain'],
                            sustain=next((x['value'] for x in injected if x.get('source') == 'sustain'), 0),
                            decisions=timeline[-1]['decisions'], peak=timeline[-1]['peak'], affected=timeline[-1]['affected'],
                            relief=[k for k, v in bonus.items() if v > 0], grown=[dict(id=g, name=live.label(g)) for g in live.grown[grown0:]]))
    # 只排除最初的冲击源；注入环节承受的冲击是真实损失，计入受影响与累计冲击
    hits = cond.hits(exclude={target} if target else set())
    names = {n: live.label(n) for n in live.node_ids}
    for h in hits:
        h['label'] = names.get(h['id'], h['id'])
        if v2:
            x = cond.explain.get(h['id'])
            if x:
                h['why'] = dict(x, via_name=names.get(x['via'], x['via']))
        h['area'] = round(sum(h['series']), 4)         # 累计冲击量：强度 × 期数（持续冲击下衡量干预效果的主指标）
    exposure = round(sum(h['area'] for h in hits), 4)
    for x in ledger:
        x['node_name'] = names.get(x.get('node'), x.get('node')) if x.get('node') else '全部受影响依赖'
    return dict(spec=spec, timeline=timeline, hits=hits, exposure=exposure,
                impacts={n: [round(x, 4) for x in s] for n, s in cond.impact.items()},
                source_series=[round(x, 4) for x in (cond.impact.get(target) or [0.0] * (T + 1))],
                nodes=[dict(id=n, name=names.get(n, n)) for n in live.node_ids], grown=live.grown,
                edges=[dict(key=e.key, source=e.source, target=e.target, dependency=e.dependency, substitutability=e.substitutability,
                            lead_time=e.lead_time, status=e.status, channel=e.relation_type) for e in live.edges.values()],
                relief={k: round(v, 4) for k, v in bonus.items() if v > 0}, interventions=ledger, seeds=cond.seeds,
                used_edges=len(cond.used), params=dict(attenuation=cond.att, threshold=cond.th, periods=T, rules='v2' if v2 else 'v1',
                                                        preset=preset if v2 else None, shape=shape if v2 else None),
                held={k: v for k, v in getattr(cond, 'held', {}).items() if v},
                inferred_edges=sum(1 for e in live.edges.values() if e.status == 'inferred'),
                rho=round(spectral_radius(live.net(bonus)), 6) if live.edges else 0.0, view=dict(nodes=len(live.nodes), edges=len(live.edges)))


# ---------------------------------------------------------------- 结果 → 现实
def chains_under_impact(W, impacts: dict, polarity: int) -> dict:
    """冲击强度 → 链内节点降档（κ↓）→ 链位势（以路线图官方评级为锚，加模型评级的变化量）"""
    from wlp.hub.sim.engine import chain_under_shock
    linked = []
    for cid, val in impacts.items():
        for key, chain_name, short in W.concept_roadmap.get(cid, []):
            linked.append(dict(key=key, chain_no=int(key[1:4]), node=int(key[6:]), chain=chain_name, node_name=short, concept=cid,
                               concept_name=(W.concepts.get(cid) or {}).get('name', cid), z=val,
                               downgrade=downgrade(val) if polarity < 0 else 0))
    by_chain: dict[int, dict] = {}
    for x in linked:
        if x['downgrade'] > 0:
            m = by_chain.setdefault(x['chain_no'], {})
            m[x['node']] = max(x['downgrade'], m.get(x['node'], 0))
    rc = []
    for no in sorted(by_chain):
        c = W.chains[no]
        rc.append(dict(chain_no=no, chain=c['name'], rating_now=c['rating'], target_2030=c['target'], downgraded_nodes=len(by_chain[no]), **chain_under_shock(c, by_chain[no])))
    return dict(roadmap_nodes=linked, roadmap_chains=rc)

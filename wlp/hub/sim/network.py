"""network.py —— 推演网络：产品概念为节点、依赖关系为边（上游 → 下游），及按情景方向派生的视图

参考 industrial_agentic_rag_web/js/lianjian_network.js（建网与平行边合并）、wse_core.js（deriveView）重写。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from wlp.hub.sim.rules import SCENARIO_TYPES


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    dependency: float
    substitutability: float
    lead_time: int
    status: str = 'candidate'
    edge_id: str = ''
    relation_type: str = ''
    rel: str = 'supplies'

    @property
    def key(self) -> str:
        return f'{self.source}->{self.target}:{self.rel}'


@dataclass
class Network:
    nodes: dict                       # id -> {label, ...}
    edges: list                       # [Edge]
    down: dict = field(default_factory=dict)
    up: dict = field(default_factory=dict)

    def __post_init__(self):
        self.down, self.up = {}, {}
        for e in self.edges:
            self.down.setdefault(e.source, []).append((e.target, e))
            self.up.setdefault(e.target, []).append((e.source, e))

    def label(self, i: str) -> str:
        n = self.nodes.get(i)
        return n['label'] if n else i

    def with_edges(self, edges: list) -> 'Network':
        return Network(self.nodes, edges)


def edge_in_rels(e: Edge, rels) -> bool:
    return e.rel in rels


def build(concepts: dict, dependencies: list) -> Network:
    """同一 (上游, 下游) 可能有多种依赖类型：合并为一条，取传导强度 dependency × (1 − substitutability) 最大者（同强度取先出现者）"""
    nodes = {cid: dict(id=cid, label=c['name'], group=c['grp']) for cid, c in concepts.items()}
    merged, order = {}, []
    strength = lambda e: e.dependency * (1 - e.substitutability)
    for d in dependencies:
        if d['upstream'] not in nodes or d['downstream'] not in nodes:
            continue
        e = Edge(d['upstream'], d['downstream'], d['dependency'], d['substitutability'], d['lead_time'], d['status'], d['edge_id'], d['relation_type'])
        k = (e.source, e.target)
        if k not in merged:
            merged[k] = e
            order.append(k)
        elif strength(e) > strength(merged[k]):
            m = merged[k]
            merged[k] = replace(m, dependency=e.dependency, substitutability=e.substitutability, lead_time=e.lead_time, edge_id=e.edge_id, relation_type=e.relation_type)
    return Network(nodes, [merged[k] for k in order])


def derive_view(net: Network, target: str, engine: str, max_hops: int = 8) -> dict:
    """从冲击源出发，按情景方向与关系集取可达子图（BFS，最多 8 跳）"""
    st = SCENARIO_TYPES[engine]
    d, rels = st['direction'], st['rels']
    nodes, edges = [target], {}
    seen = {target}
    frontier, hop, depth = [target], 0, 0
    while frontier and hop < max_hops:
        hop += 1
        nxt = []
        for u in frontier:
            nbs = net.up.get(u, []) if d == 'upstream' else (net.down.get(u, []) + net.up.get(u, [])) if d == 'both' else net.down.get(u, [])
            for to, e in nbs:
                if not edge_in_rels(e, rels):
                    continue
                edges.setdefault(e.key, e)
                if to not in seen:
                    seen.add(to)
                    nodes.append(to)
                    nxt.append(to)
        if nxt:
            depth = hop
        frontier = nxt
    sub = Network({i: net.nodes[i] for i in nodes if i in net.nodes}, list(edges.values()))
    return dict(net=sub, nodes=nodes, edges=list(edges.values()), depth=depth, direction=d, rels=rels)

"""ichainworld.py —— 数据底座：iChainWorld（本体智能平台）数据适配层

平台是唯一数据源。本模块把平台的对象与关系读成推演要的形状，两种来源同一接口：

  ApiSource       平台开放 API（cn_ 密钥 + X-Space）：/api/objects/{type}/search · /api/objects/{type}/related
  SnapshotSource  平台导出的离线快照（JSON，行结构与 API 返回相同）
  open_source()   按 config/ichainworld.yaml 的 mode 选择（auto：有密钥用 API，否则用快照）

对外只有几个按需读取的方法 —— 推演逐期扩展时只取「前沿节点」的邻居，不预先载入整张图：
  node(code) / nodes(codes)          产业节点（chain_node）
  suppliers_of(code) / demands_of(code)  一个节点的上游供给方 / 下游需求方（平台 node_supply_relations，只取 confirmed）
  companies_at(code)                  挂接在节点上的企业（经企业产品，只计已挂接 / 已确认）
  version()                           平台数据版本（发布号或快照摘要），写进推演前提，平台发新版后结论过期

字段名、对象类型、关系编码都用平台的（取自平台迁移 002 / 073 / 087），不做二次命名。
本模块只读：不写平台，也不写本地世界库。推演结果回平台走情景空间 / 草案提案（后续阶段）。
"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

from wlp.util import CONFIG, ROOT, load_yaml, sha16_bytes


def settings() -> dict:
    cfg = load_yaml('ichainworld.yaml')
    env = {}
    f = CONFIG / 'ichainworld.env'
    if f.is_file():
        for line in f.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    g = lambda k, d=None: os.environ.get(k) or env.get(k) or d
    cfg['api_key'] = g('ICHAINWORLD_API_KEY', '')
    cfg['api_base'] = g('ICHAINWORLD_API_BASE', cfg.get('api_base'))
    cfg['space'] = g('ICHAINWORLD_SPACE', cfg.get('space') or '')
    cfg['mode'] = g('ICHAINWORLD_MODE', cfg.get('mode') or 'auto')
    return cfg


class PlatformError(Exception):
    pass


# ---------------------------------------------------------------- 共同的形状转换
def edge_params(cfg: dict, supply_type: str, confidence) -> dict:
    """平台供应关系 → 推演边参数（依赖度 × 置信度；可替代度、时滞按供应类型默认，知识状态 H）"""
    d = cfg['conduct_defaults'].get(supply_type) or cfg['conduct_defaults']['PART']
    c = 1.0 if confidence in (None, '') else float(confidence)
    return dict(dependency=round(d['dependency'] * c, 4), substitutability=d['substitutability'], lead_time=int(d['lead_time']), knowledge='H')


class _Base:
    kind = 'base'

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.calls = 0          # 实际向数据源发起的读取次数（逐步扩展推演用它说明「只取了需要的」）
        self._lock = threading.Lock()
        self._cache = {}

    def _memo(self, key, fn):
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        v = fn()
        with self._lock:
            self._cache[key] = v
        return v

    # 子类实现：_node(code) -> dict|None；_supply(code, direction) -> [row]；_companies(code) -> [row]
    def node(self, code: str) -> dict | None:
        return self._memo(('node', code), lambda: self._node(code))

    def nodes(self, codes) -> dict:
        return {c: n for c in codes if (n := self.node(c))}

    def suppliers_of(self, code: str) -> list:
        """上游：谁向 code 供给（supplier_node → code）"""
        return self._memo(('up', code), lambda: self._supply(code, 'up'))

    def demands_of(self, code: str) -> list:
        """下游：code 向谁供给（code → demand_node）"""
        return self._memo(('down', code), lambda: self._supply(code, 'down'))

    def companies_at(self, code: str) -> list:
        return self._memo(('firms', code), lambda: self._companies(code))

    def neighbors(self, code: str, direction: str) -> list:
        """推演用：沿传导方向的邻居 [(邻居编码, 边参数)]。direction: downstream | upstream | both"""
        out = []
        if direction in ('downstream', 'both'):
            out += [(r['demand_node'], dict(edge_params(self.cfg, r['supply_type'], r.get('confidence')), source=code, target=r['demand_node'],
                                             supply_type=r['supply_type'], relation_id=r.get('relation_id'))) for r in self.demands_of(code)]
        if direction in ('upstream', 'both'):
            out += [(r['supplier_node'], dict(edge_params(self.cfg, r['supply_type'], r.get('confidence')), source=r['supplier_node'], target=code,
                                               supply_type=r['supply_type'], relation_id=r.get('relation_id'))) for r in self.suppliers_of(code)]
        return out


class SnapshotSource(_Base):
    """平台离线快照：{meta:{release_tag, exported_at, space}, chain_nodes:[], node_supply_relations:[], companies:[], company_products:[]}"""
    kind = 'snapshot'

    def __init__(self, cfg: dict, path: Path | None = None):
        super().__init__(cfg)
        self.path = Path(path or ROOT / cfg['snapshot'])
        if not self.path.is_file():
            raise PlatformError(f'没有平台快照：{self.path}。有平台密钥时设 ICHAINWORLD_API_KEY，或用 `python -m wlp platform snapshot` 生成')
        raw = self.path.read_bytes()
        self._digest = sha16_bytes(raw)
        d = json.loads(raw)
        self.meta = d.get('meta') or {}
        self._nodes = {r['node_code']: r for r in d.get('chain_nodes') or []}
        self._down, self._up = {}, {}
        for r in d.get('node_supply_relations') or []:
            if r.get('status', 'confirmed') != 'confirmed':
                continue
            self._down.setdefault(r['supplier_node'], []).append(r)
            self._up.setdefault(r['demand_node'], []).append(r)
        firms = {r['company_id']: r for r in d.get('companies') or []}
        self._firms_at = {}
        mounted = set(cfg.get('mounted') or ['已挂接', '已确认'])
        for p in d.get('company_products') or []:
            code = self._l4_of(p.get('node_code'))
            if code and p.get('mount_status') in mounted and p['company_id'] in firms:
                self._firms_at.setdefault(code, {}).setdefault(p['company_id'], [firms[p['company_id']], 0, set()])[1] += 1
                self._firms_at[code][p['company_id']][2].add(p.get('product_name'))
        for code, m in list(self._firms_at.items()):
            self._firms_at[code] = [dict(f, products=n, product_names=sorted(x for x in names if x)) for f, n, names in sorted(m.values(), key=lambda x: -x[1])]

    def version(self) -> str:
        return 'snapshot:' + (self.meta.get('release_tag') or self._digest)

    def _l4_of(self, code: str | None) -> str | None:
        """节点编码向上找到 L4：平台的产业节点体系只到 L4（L5 已取消），企业产品可能挂在更细的编码上"""
        if not code:
            return None
        cur, seen = str(code), 0
        while cur and seen < 8:
            n = self._nodes.get(cur)
            if n and int(n.get('level') or 0) == 4:
                return cur
            if n and int(n.get('level') or 0) < 4:
                return None
            cur, seen = (n or {}).get('parent_code'), seen + 1
        return None

    def l4_of(self, code: str | None) -> str | None:
        return self._l4_of(code)

    def knows(self, code: str) -> bool:
        return code in self._nodes

    def _node(self, code):
        self.calls += 1
        return self._nodes.get(code)

    def _supply(self, code, direction):
        self.calls += 1
        return list((self._up if direction == 'up' else self._down).get(code, []))

    def _companies(self, code):
        self.calls += 1
        return list(self._firms_at.get(code, []))

    def stats(self) -> dict:
        return dict(kind=self.kind, path=str(self.path.relative_to(ROOT)) if self.path.is_relative_to(ROOT) else str(self.path), version=self.version(),
                    nodes=len(self._nodes), supply_relations=sum(len(v) for v in self._down.values()),
                    nodes_with_firms=len(self._firms_at), meta=self.meta)


class ApiSource(_Base):
    """平台开放 API。只读，viewer 密钥即可。返回行结构与快照一致。"""
    kind = 'api'

    def __init__(self, cfg: dict, transport=None):
        super().__init__(cfg)
        if not cfg.get('api_key') and transport is None:
            raise PlatformError('没有平台密钥：设置环境变量 ICHAINWORLD_API_KEY（平台「设置 → 我的密钥」创建，cn_ 开头）')
        self.transport = transport        # 测试用：callable(method, path, params, body) -> dict
        self._version = None

    def _call(self, method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
        self.calls += 1
        params = dict(params or {}, lib=self.cfg.get('lib') or 'serve')
        if self.transport:
            return self.transport(method, path, params, body)
        from urllib.parse import urlencode
        url = self.cfg['api_base'].rstrip('/') + path + '?' + urlencode(params)
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={'X-API-Key': self.cfg['api_key'], 'Content-Type': 'application/json', 'Accept': 'application/json',
                                              **({'X-Space': self.cfg['space']} if self.cfg.get('space') else {})})
        try:
            with urllib.request.urlopen(req, timeout=float(self.cfg.get('timeout_s') or 20)) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise PlatformError(f'平台 API {e.code}：{path} {e.read()[:200].decode("utf-8", "replace")}') from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise PlatformError(f'连不上平台：{e}') from e

    def version(self) -> str:
        if self._version is None:
            try:
                d = self._call('GET', '/api/me/scope', {})
                self._version = 'api:' + str(d.get('release_tag') or d.get('data_version') or 'live')
            except PlatformError:
                self._version = 'api:live'
        return self._version

    def _node(self, code):
        d = self._call('POST', '/api/objects/chain_node/search', body=dict(where={'node_code': code}, limit=1))
        rows = d.get('rows') or []
        return rows[0] if rows else None

    def _supply(self, code, direction):
        out = []
        for rel, spec in self.cfg['supply_relations'].items():
            link = ('~' + rel) if direction == 'up' else rel
            d = self._call('GET', '/api/objects/chain_node/related', dict(id=code, link=link, limit=200))
            for r in d.get('rows') or []:
                other = r.get('node_code')
                if not other:
                    continue
                sup, dem = (other, code) if direction == 'up' else (code, other)
                out.append(dict(relation_id=f"{spec['supply_type']}:{sup}>{dem}", supply_type=spec['supply_type'], supplier_node=sup, demand_node=dem,
                                confidence=r.get('confidence'), status='confirmed'))
        return out

    def _companies(self, code):
        d = self._call('POST', '/api/objects/product/search', body=dict(where={'node_code': code, 'mount_status': {'in': list(self.cfg.get('mounted') or [])}},
                                                                     select=['company_id'], limit=200))
        cnt = {}
        for r in d.get('rows') or []:
            cnt[r['company_id']] = cnt.get(r['company_id'], 0) + 1
        if not cnt:
            return []
        f = self._call('POST', '/api/objects/company/search', body=dict(where={'company_id': {'in': list(cnt)}}, limit=200))
        return sorted((dict(r, products=cnt.get(r['company_id'], 0)) for r in f.get('rows') or []), key=lambda r: -r['products'])

    def knows(self, code: str) -> bool:
        return True

    def l4_of(self, code: str | None) -> str | None:
        n = self.node(code) if code else None
        return code if n and int(n.get('level') or 0) == 4 else None

    def stats(self) -> dict:
        return dict(kind=self.kind, api_base=self.cfg['api_base'], space=self.cfg.get('space') or '(默认)', lib=self.cfg.get('lib'), version=self.version())


def open_source(cfg: dict | None = None, transport=None):
    """按配置打开平台数据源：auto 时有密钥用 API，否则用快照"""
    cfg = cfg or settings()
    mode = cfg.get('mode') or 'auto'
    if mode == 'api' or (mode == 'auto' and (cfg.get('api_key') or transport)):
        return ApiSource(cfg, transport)
    return SnapshotSource(cfg)


# ---------------------------------------------------------------- 快照生成（没有平台密钥时的过渡）
def build_snapshot_from_world(W, out: Path, cfg: dict | None = None) -> dict:
    """用本地世界数据生成一份「平台形状」的快照，供离线推演与测试。

    节点、企业、企业产品与平台同编码，直接按平台字段名写出；
    供应关系：平台的 node_supply_relations 拿到之前，用链见依赖边经「概念 → 平台 L4」对照（exact / confirmed / candidate 第一候选）
    折算成 L4 → L4 的 PART 供应关系，confidence = 对照得分 × 依赖度，status 按对照状态（exact / confirmed → confirmed，candidate → draft→视为 confirmed 但标注来源）。
    meta.release_tag = 'local-derived'，说明这不是平台发布版。拿到平台密钥后用 API 或平台导出替换。"""
    cfg = cfg or settings()
    nodes = [dict(node_code=n['code'], node_name=n['name'], level=n['level'], parent_code=n['parent'], node_type=n.get('node_type'),
                  definition=n.get('definition')) for n in W.nodes.values()]
    comps = [dict(company_id=e['code'], company_name=e['name'], province=e.get('province'), city=e.get('city')) for e in W.enterprises.values()]
    l4 = {}
    for n in nodes:
        l4[n['node_code']] = n['node_code'] if n['level'] == 4 else None
    for n in nodes:                                   # 逐级上朔到 L4
        if l4.get(n['node_code']) is None and n.get('parent_code'):
            cur, seen = n['node_code'], 0
            while cur and seen < 8:
                if l4.get(cur):
                    l4[n['node_code']] = l4[cur]
                    break
                cur, seen = {x['node_code']: x.get('parent_code') for x in nodes}.get(cur), seen + 1
    prods = [dict(product_id=f"{r['enterprise_code']}:{r['node_code']}:{i}", company_id=r['enterprise_code'], product_name=r['product_name'],
                  node_code=l4.get(r['node_code']), node_code_detail=r['node_code'], mount_status='已挂接')
             for i, r in enumerate(dict(x) for x in W.con.execute('SELECT enterprise_code, node_code, product_name FROM product')) if l4.get(r['node_code'])]
    anchor = {c: a for c, a in W.concept_anchor.items() if a.get('node') and a.get('status') in ('exact', 'confirmed', 'candidate')}
    lvl = {n['node_code']: n for n in nodes}
    rels, seen = [], set()

    def add(sup, dem, conf, source, extra=None):
        if not sup or not dem or sup == dem or (sup, dem) in seen:
            return
        seen.add((sup, dem))
        rels.append(dict(relation_id=f"PART:{sup}>{dem}", supply_type='PART', supplier_node=sup, demand_node=dem,
                         confidence=round(float(conf), 3), status='confirmed', source=source, **(extra or {})))

    for d in W.dependencies:                       # 一、链见依赖，经概念 → L4 对照折算
        a, b = anchor.get(d['upstream']), anchor.get(d['downstream'])
        if not a or not b:
            continue
        add(a['node'], b['node'], min(float(a.get('score') or 1), float(b.get('score') or 1)),
            f"链见依赖 {d['upstream']}→{d['downstream']}（对照 {a.get('status')}/{b.get('status')}）",
            dict(lianjian=dict(dependency=d['dependency'], substitutability=d['substitutability'], lead_time=d['lead_time'])))
    by_parent = {}
    for n in nodes:                                # 二、同一 L3 产业链内的 L4 节点，按平台链内位置（上游 → 中游 → 下游）相邻连接
        if n['level'] == 4:
            by_parent.setdefault(n.get('parent_code'), []).append(n)
    order = {'上游': 0, '中游': 1, '下游': 2}
    nat = lambda code: [int(x) if x.isdigit() else 0 for x in str(code).split('.')]
    for parent, ns in by_parent.items():
        # 平台给了链内位置就按位置排；没有就按编码自然序（同一产业链内稳定、可复现，但顺序本身是过渡值）
        ns.sort(key=lambda n: (order.get(n.get('chain_position'), 9), nat(n['node_code'])))
        for a, b in zip(ns, ns[1:]):
            add(a['node_code'], b['node_code'], 0.9, f'同产业链（{parent}）链内相邻（过渡值）：{a.get("chain_position") or "未标注位置"} → {b.get("chain_position") or "未标注位置"}',
                dict(lianjian=dict(dependency=0.8, substitutability=0.25, lead_time=2), provisional=True))
    doc = dict(meta=dict(release_tag='local-derived', origin='wanglian_platform 本地世界数据按平台字段导出；供应关系由链见依赖经概念对照折算',
                         note='拿到平台密钥后改用平台 API 或平台导出替换'),
               chain_nodes=nodes, companies=comps, company_products=prods, node_supply_relations=rels)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
    return dict(out=str(out), nodes=len(nodes), companies=len(comps), products=len(prods), supply_relations=len(rels), size_mb=round(out.stat().st_size / 1e6, 2))

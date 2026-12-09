"""ichainworld.py —— 数据底座：iChainWorld（本体智能平台）数据适配层

平台是唯一数据源。本模块把平台的对象与关系读成推演要的形状，两种来源同一接口：

  ApiSource       平台开放 API（cn_ 密钥 + X-Space）。实测接口（2026-12）：
                    GET  /api/objects/types                       对象类型、关系、行数估计
                    GET  /api/objects/{type}?q=&limit=&offset=     列一类对象（关键词模糊匹配）
                    POST /api/objects/{type}/search                按条件树检索 {where, select, limit, offset}
                    GET  /api/objects/{type}/related?id=&link=      沿关系取邻居
                  认证：Authorization: Bearer <cn_ 密钥>（X-API-Key 同样可用）；空间：X-Space
  SnapshotSource  平台导出的离线快照（JSON，行结构与 API 返回相同）
  open_source()   按 config/ichainworld.yaml 的 mode 选择（auto：有密钥用 API，否则用快照）

推演按需读取 —— 逐期扩展时只取「前沿节点」的邻居，不预先载入整张图：
  node(code) / nodes(codes)             产业节点（industry_node，编码 B1.01.01.U01 这种）
  suppliers_of / demands_of / neighbors 上游供给方 / 下游需求方（supply_relation，只取 confirmed）
  companies_at(code)                    挂接在节点上的企业（关系 ~mounts_at）
  events(since)                         平台产业事件（事件对象，已结构化：时间、领域、类型、主体）
  version()                             平台数据版本（updated_rev），写进推演前提，平台发新版后结论过期

字段名、对象类型、关系编码都用平台的，不做二次命名。本模块只读：不写平台，也不写本地世界库
（把平台数据落到本地库是 sync_world 的事，见 `python -m wlp platform sync`）。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from wlp.util import CONFIG, ROOT, load_yaml, sha16_bytes

# 平台对象类型（实测）
T_NODE, T_CHAIN, T_COMPANY, T_PRODUCT, T_CONCEPT, T_SUPPLY, T_EVENT, T_NEWS = \
    'industry_node', 'industry_chain', 'company', 'product', 'concept', 'supply_relation', 'event', 'news'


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
    d = (cfg.get('conduct_defaults') or {}).get(supply_type) or (cfg.get('conduct_defaults') or {}).get('PART') or \
        dict(dependency=0.5, substitutability=0.3, lead_time=2)
    c = 1.0 if confidence in (None, '') else float(confidence)
    return dict(dependency=round(float(d['dependency']) * c, 4), substitutability=float(d['substitutability']),
                lead_time=int(d['lead_time']), knowledge='H')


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

    # 子类实现：_node(code)；_supply(code, direction)；_companies(code)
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
                                            supply_type=r['supply_type'], relation_id=r.get('relation_id')))
                    for r in self.demands_of(code)]
        if direction in ('upstream', 'both'):
            out += [(r['supplier_node'], dict(edge_params(self.cfg, r['supply_type'], r.get('confidence')), source=r['supplier_node'], target=code,
                                              supply_type=r['supply_type'], relation_id=r.get('relation_id')))
                    for r in self.suppliers_of(code)]
        return out

    def l4_of(self, code: str | None) -> str | None:
        n = self.node(code) if code else None
        return code if n and int(n.get('level') or 0) == 4 else None

    def knows(self, code: str) -> bool:
        return self.node(code) is not None


class ApiSource(_Base):
    """平台开放 API。只读，viewer 密钥即可。返回行结构与快照一致。"""
    kind = 'api'

    def __init__(self, cfg: dict, transport=None):
        super().__init__(cfg)
        if not cfg.get('api_key') and transport is None:
            raise PlatformError('没有平台密钥：设置 ICHAINWORLD_API_KEY，或写进 config/ichainworld.env')
        self.transport = transport        # 测试用：callable(method, path, params, body) -> dict
        self._version = None
        self._types = None

    # ------------------------------------------------------------ HTTP
    def _call(self, method: str, path: str, params: dict | None = None, body: dict | None = None, retries: int = 2) -> dict:
        self.calls += 1
        p = dict(params or {})
        if p.get('lib') is None:
            p['lib'] = self.cfg.get('lib') or 'serve'
        if self.transport:
            return self.transport(method, path, p, body)
        url = self.cfg['api_base'].rstrip('/') + path + ('?' + urlencode({k: v for k, v in p.items() if v is not None}) if p else '')
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        headers = {'Authorization': 'Bearer ' + str(self.cfg['api_key']), 'Content-Type': 'application/json', 'Accept': 'application/json'}
        if self.cfg.get('space'):
            headers['X-Space'] = self.cfg['space']
        last = None
        for i in range(retries + 1):
            req = urllib.request.Request(url, method=method, data=data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=float(self.cfg.get('timeout_s') or 60)) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode('utf-8', 'replace')
                if e.code in (429, 502, 503, 504) and i < retries:
                    time.sleep(1.2 * (i + 1))
                    last = f'平台 API {e.code}：{path}'
                    continue
                raise PlatformError(f'平台 API {e.code}（{path}）：{detail}') from e
            except (urllib.error.URLError, TimeoutError) as e:
                if i < retries:
                    time.sleep(1.2 * (i + 1))
                    last = str(e)
                    continue
                raise PlatformError(f'连不上平台（{path}）：{e}') from e
        raise PlatformError(last or f'平台 API 失败：{path}')

    # ------------------------------------------------------------ 元数据
    def types(self) -> dict:
        if self._types is None:
            self._types = self._call('GET', '/api/objects/types', {})
        return self._types

    def version(self) -> str:
        if self._version is None:
            try:
                rev = ((self._call('GET', f'/api/objects/{T_NODE}', dict(limit=1)).get('rows') or [{}])[0]).get('updated_rev')
                self._version = f'api:icw@{rev or "live"}'
            except PlatformError:
                self._version = 'api:live'
        return self._version

    # ------------------------------------------------------------ 列表与检索
    def list_all(self, type_: str, where: dict | None = None, page: int = 500, max_rows: int | None = None, select: list | None = None) -> list:
        """一页一页把一类对象取完（POST search，带 where / select）。
        实测：不裁剪字段时节点一页要 20 秒，带 select 只要 0.2 秒 —— 一律带字段裁剪。"""
        out, offset = [], 0
        while True:
            try:
                body = dict(limit=page, offset=offset, lib=self.cfg.get('lib') or 'serve')
                if where:
                    body['where'] = where
                if select:
                    body['select'] = select
                d = self._call('POST', f'/api/objects/{type_}/search', body=body)
            except PlatformError as e:
                if page <= 25 or ' 400' in str(e):     # 参数错误（如 select 里有不存在的属性）不重试
                    raise
                page = max(25, page // 2)
                continue
            rows = d.get('rows') or []
            out += rows
            offset += len(rows)
            if not rows or (max_rows and len(out) >= max_rows) or (d.get('total') is not None and offset >= int(d['total'])):
                break
        return out[:max_rows] if max_rows else out

    def aggregate(self, type_: str, group_by: list, limit: int = 200) -> list:
        """分组统计：[{字段: 值, count: n}]（平台单页 offset 上限 1 万，超过一万条的类型要按分组取）"""
        return self._call('POST', f'/api/objects/{type_}/aggregate', body=dict(group_by=group_by, limit=limit)).get('groups') or []

    def _node(self, code):
        d = self._call('POST', f'/api/objects/{T_NODE}/search', body=dict(where={'node_code': code}, limit=1))
        rows = d.get('rows') or []
        return rows[0] if rows else None

    def _supply(self, code, direction):
        field = 'supplier_node' if direction == 'down' else 'demand_node'
        d = self._call('POST', f'/api/objects/{T_SUPPLY}/search', body=dict(where={field: code, 'status': 'confirmed'}, limit=200))
        out = []
        for r in d.get('rows') or []:
            if r.get('status') not in (None, 'confirmed'):
                continue
            out.append(dict(relation_id=r.get('relation_id'), supply_type=r.get('supply_type') or 'PART', supplier_node=r.get('supplier_node'),
                            demand_node=r.get('demand_node'), confidence=r.get('confidence'), status='confirmed', basis=r.get('basis'), chain_code=r.get('chain_code')))
        return out

    def _companies(self, code):
        d = self._call('GET', f'/api/objects/{T_NODE}/related', dict(id=code, link='mounts_at', limit=200))
        out = []
        for r in d.get('rows') or []:
            out.append(dict(company_id=r.get('company_id'), company_name=r.get('company_name'), province=r.get('province'), city=r.get('city'),
                            key_tags=r.get('key_tags') or [], is_key=r.get('is_key'), product_count=r.get('product_count'),
                            products=r.get('product_count') or 0))
        return sorted(out, key=lambda r: (-(r.get('product_count') or 0), r.get('company_id') or ''))

    # ------------------------------------------------------------ 事件
    def events(self, since: str | None = None, limit: int = 300, q: str | None = None) -> list:
        """平台产业事件（已结构化的热点事件）：event_time 从新到旧"""
        self.calls += 1
        rows = self._call('GET', f'/api/objects/{T_EVENT}', dict(limit=limit, q=q)).get('rows') or []
        out = []
        for r in rows:
            t = str(r.get('event_time') or '')
            if since and t and t < since:
                continue
            out.append(dict(id=r.get('hotspot_id') or r.get('_id'), title=r.get('hotspot_name') or r.get('_title'), event_time=t,
                            domain=r.get('domain'), event_type=r.get('event_type'), subjects=r.get('subjects') or '',
                            score=r.get('score_total'), source=r.get('source_name'), companies=r.get('companies') or [], ref=r.get('ref')))
        return out

    def stats(self) -> dict:
        try:
            cnt = {x['type']: x.get('rows_estimate') for x in (self.types().get('types') or [])}
        except PlatformError:
            cnt = {}
        return dict(kind='api', api_base=self.cfg['api_base'], space=self.cfg.get('space') or '(密钥默认)', lib=self.cfg.get('lib'),
                    version=self.version(), nodes=cnt.get(T_NODE), companies=cnt.get(T_COMPANY), products=cnt.get(T_PRODUCT),
                    concepts=cnt.get(T_CONCEPT), chains=cnt.get(T_CHAIN), events=cnt.get(T_EVENT), calls=self.calls)


class SnapshotSource(_Base):
    """平台离线快照：{meta:{release_tag, exported_at, space}, chain_nodes/nodes:[], node_supply_relations/supply_relations:[], companies:[], company_products:[]}"""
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
        self._nodes = {r['node_code']: r for r in (d.get('chain_nodes') or d.get('nodes') or [])}
        self._down, self._up = {}, {}
        for r in d.get('node_supply_relations') or d.get('supply_relations') or []:
            if r.get('status', 'confirmed') != 'confirmed':
                continue
            self._down.setdefault(r['supplier_node'], []).append(r)
            self._up.setdefault(r['demand_node'], []).append(r)
        firms = {r['company_id']: r for r in d.get('companies') or []}
        self._firms_at = {}
        mounted = set(cfg.get('mounted') or ['已挂接', '已确认'])
        for p in d.get('company_products') or d.get('products') or []:
            code = self._l4_of(p.get('node_code'))
            if code and p.get('mount_status') in mounted and p['company_id'] in firms:
                self._firms_at.setdefault(code, {}).setdefault(p['company_id'], [firms[p['company_id']], 0, set()])[1] += 1
                self._firms_at[code][p['company_id']][2].add(p.get('product_name'))
        for code, m in list(self._firms_at.items()):
            self._firms_at[code] = [dict(f, products=n, product_names=sorted(x for x in names if x)) for f, n, names in sorted(m.values(), key=lambda x: -x[1])]
        self._events = d.get('events') or []

    def version(self) -> str:
        return 'snapshot:' + str(self.meta.get('release_tag') or self._digest)

    def _l4_of(self, code: str | None) -> str | None:
        """节点编码向上找到 L4：平台的产业节点体系只到 L4，企业产品可能挂在更细的编码上"""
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

    def knows(self, code: str) -> bool:
        return code in self._nodes

    def aggregate(self, type_: str, group_by: list, limit: int = 200) -> list:
        """分组统计：[{字段: 值, count: n}]（平台单页 offset 上限 1 万，超过一万条的类型要按分组取）"""
        return self._call('POST', f'/api/objects/{type_}/aggregate', body=dict(group_by=group_by, limit=limit)).get('groups') or []

    def _node(self, code):
        self.calls += 1
        return self._nodes.get(code)

    def _supply(self, code, direction):
        self.calls += 1
        return list((self._up if direction == 'up' else self._down).get(code, []))

    def _companies(self, code):
        self.calls += 1
        return list(self._firms_at.get(code, []))

    def events(self, since: str | None = None, limit: int = 300, q: str | None = None) -> list:
        self.calls += 1
        return [e for e in self._events if not since or str(e.get('event_time') or '') >= since][:limit]

    def stats(self) -> dict:
        return dict(kind=self.kind, path=str(self.path.relative_to(ROOT)) if self.path.is_relative_to(ROOT) else str(self.path), version=self.version(),
                    nodes=len(self._nodes), supply_relations=sum(len(v) for v in self._down.values()),
                    nodes_with_firms=len(self._firms_at), meta=self.meta)


def open_source(cfg: dict | None = None, transport=None):
    """按配置打开平台数据源：auto 时有密钥用 API，否则用快照"""
    cfg = cfg or settings()
    mode = cfg.get('mode') or 'auto'
    if mode == 'api' or (mode == 'auto' and (cfg.get('api_key') or transport)):
        return ApiSource(cfg, transport)
    return SnapshotSource(cfg)


# ---------------------------------------------------------------- 快照生成（没有平台密钥时的过渡）
def build_snapshot_from_world(W, out: Path, cfg: dict | None = None) -> dict:
    """用本地世界数据生成一份「平台形状」的快照，供离线推演与测试（没有平台密钥时兜底）。

    节点、企业、企业产品与平台同编码，直接按平台字段名写出；
    供应关系：用链见依赖边经「概念 → 平台 L4」对照折算成 L4 → L4 的 PART 供应关系，
    再补上同产业链内相邻环节（标注为过渡值）。
    meta.release_tag = 'local-derived'，说明这不是平台发布版。"""
    cfg = cfg or settings()
    nodes = [dict(node_code=n['code'], node_name=n['name'], level=n['level'], parent_code=n['parent'], node_type=n.get('node_type'),
                  definition=n.get('definition')) for n in W.nodes.values()]
    comps = [dict(company_id=e['code'], company_name=e['name'], province=e.get('province'), city=e.get('city')) for e in W.enterprises.values()]
    parent = {n['node_code']: n.get('parent_code') for n in nodes}
    l4 = {n['node_code']: (n['node_code'] if n['level'] == 4 else None) for n in nodes}
    for code in list(l4):
        cur, seen = code, 0
        while l4.get(code) is None and cur and seen < 8:
            cur, seen = parent.get(cur), seen + 1
            if l4.get(cur):
                l4[code] = l4[cur]
    prods = [dict(product_id=f"{r['enterprise_code']}:{r['node_code']}:{i}", company_id=r['enterprise_code'], product_name=r['product_name'],
                  node_code=l4.get(r['node_code']), node_code_detail=r['node_code'], mount_status='已挂接')
             for i, r in enumerate(dict(x) for x in W.con.execute('SELECT enterprise_code, node_code, product_name FROM product')) if l4.get(r['node_code'])]
    anchor = {c: a for c, a in W.concept_anchor.items() if a.get('node') and a.get('status') in ('exact', 'confirmed', 'candidate')}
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
    for n in nodes:                                # 二、同一 L3 产业链内的 L4 节点，按链内位置相邻连接
        if n['level'] == 4:
            by_parent.setdefault(n.get('parent_code'), []).append(n)
    order = {'上游': 0, '中游': 1, '下游': 2}
    nat = lambda code: [int(x) if str(x).isdigit() else 0 for x in str(code).replace('B', '').split('.')]
    for p, ns in by_parent.items():
        ns.sort(key=lambda n: (order.get(n.get('chain_position'), 9), nat(n['node_code'])))
        for a, b in zip(ns, ns[1:]):
            add(a['node_code'], b['node_code'], 0.9, f'同产业链（{p}）链内相邻（过渡值）：{a.get("chain_position") or "未标注位置"} → {b.get("chain_position") or "未标注位置"}',
                dict(lianjian=dict(dependency=0.8, substitutability=0.25, lead_time=2), provisional=True))
    doc = dict(meta=dict(release_tag='local-derived', origin='wanglian_platform 本地世界数据按平台字段导出；供应关系由链见依赖经概念对照折算',
                         note='有平台密钥后用 `python -m wlp platform sync` 换成平台数据'),
               chain_nodes=nodes, companies=comps, company_products=prods, node_supply_relations=rels)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf-8')
    return dict(out=str(out), nodes=len(nodes), companies=len(comps), products=len(prods), supply_relations=len(rels), size_mb=round(out.stat().st_size / 1e6, 2))

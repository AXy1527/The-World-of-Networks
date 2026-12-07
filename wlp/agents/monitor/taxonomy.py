"""taxonomy.py —— 监测目标注册表与规则链接器。

查询目标来自平台本体：104 链、23 赛道、114 重点 L3、1,756 链节点、6,831 企业（重点池 900）、
老师报告的宏观查询与英文别名。链接目标不限于查询目标：所有平台节点/企业都可被链接。
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

from wlp.util import load_yaml
from . import aliases, config

GENERIC = {'公司', '企业', '产业', '产业链', '行业', '最新', '动态', '进展', '新闻', '消息', '发布',
           '全球', '中国', '美国', '市场', '技术', '产品', '芯片', '服务器', '数据', '模型', '智能',
           '机器人', '终端', '存储', '网络', '平台', '软件', '系统', '设备', '材料', '器件', '模组',
           '服务', '应用', '算子', '生态', '能力', '方案', '领域', '环节', '方向'}
ZJ_CITIES = ('浙江', '杭州', '宁波', '绍兴', '嘉兴', '湖州', '金华', '台州', '温州', '衢州', '丽水', '舟山')


def _short_chain(name: str) -> str:
    return re.sub(r'产业链$', '', str(name or '')).strip()


def _clean_name(name: str) -> str:
    s = re.sub(r'[（(].*?[）)]', '', str(name or '')).strip()
    return s or str(name or '').strip()


def _valid_term(t: str, min_cjk: int = 3) -> bool:
    t = (t or '').strip()
    if not t or t in GENERIC or t.lower() in GENERIC:
        return False
    cjk = len(re.findall(r'[一-鿿]', t))
    latin = len(re.findall(r'[A-Za-z0-9]', t))
    return (cjk >= min_cjk) or (latin >= 4) or (cjk >= 2 and latin >= 2)


def _upsert_target(con, kind, ref, label, parent='', priority=0.5, cadence=24,
                   query_template='', meta=None, enabled=1):
    con.execute("""INSERT INTO monitor_target(kind,ref,label,parent_ref,priority,cadence_hours,
                     query_template,enabled,meta_json)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(kind,ref) DO UPDATE SET
                     label=excluded.label, parent_ref=excluded.parent_ref, priority=excluded.priority,
                     cadence_hours=excluded.cadence_hours, query_template=excluded.query_template,
                     enabled=excluded.enabled, meta_json=excluded.meta_json""",
                (kind, str(ref), label, parent, float(priority), int(cadence), query_template, int(enabled),
                 json.dumps(meta or {}, ensure_ascii=False)))


def _enterprise_pool(con) -> list[dict]:
    """浙江企业 + 链节点 firm_list 命中 + 产品数前列，去重后最多 900 家。"""
    rows = [dict(r) for r in con.execute('SELECT code,name,province,city FROM enterprise')]
    by_prefix = defaultdict(list)
    for r in rows:
        short = _clean_name(r['name'])
        r['short'] = short
        r['norm'] = re.sub(r'\s+', '', short)
        if len(r['norm']) >= 2:
            by_prefix[r['norm'][:2]].append(r)
    firm_codes = set()
    for r in con.execute("SELECT firm_list FROM chain_node WHERE firm_list IS NOT NULL AND firm_list <> '' AND firm_list <> '[]'"):
        try:
            names = json.loads(r['firm_list'])
        except Exception:
            continue
        for n in names or []:
            n = re.sub(r'\s+', '', str(n or ''))
            if len(n) < 2:
                continue
            for cand in by_prefix.get(n[:2], []):
                if n in cand['norm'] or cand['norm'] in n:
                    firm_codes.add(cand['code'])
                    break
    counts = {r['code']: r['c'] for r in con.execute(
        'SELECT enterprise_code code, COUNT(*) c FROM product GROUP BY enterprise_code')}
    top = sorted(counts, key=lambda c: counts[c], reverse=True)[:260]
    out, seen = [], set()
    for r in rows:
        if r['province'] == '浙江省':
            out.append(r)
            seen.add(r['code'])
    for code in firm_codes:
        if code not in seen:
            r = next((x for x in rows if x['code'] == code), None)
            if r:
                out.append(r)
                seen.add(code)
    for code in top:
        if code not in seen:
            r = next((x for x in rows if x['code'] == code), None)
            if r:
                out.append(r)
                seen.add(code)
    return out[:900]


def build_targets(con) -> dict:
    """从平台本体重建查询目标（幂等；不覆盖 last_query_at / yield_7d）。"""
    n = defaultdict(int)
    for r in con.execute('SELECT no,name,board,track,tier,score FROM roadmap_chain ORDER BY no'):
        _upsert_target(con, 'chain', r['no'], _short_chain(r['name']), r['track'], 1.0, 24,
                       meta={'board': r['board'], 'track': r['track'], 'tier': r['tier'], 'score': r['score']})
        n['chain'] += 1
    tracks = {r['track'] for r in con.execute('SELECT DISTINCT track FROM roadmap_chain')}
    boards = {r['track']: r['board'] for r in con.execute('SELECT DISTINCT track,board FROM roadmap_chain')}
    for t in sorted(tracks):
        _upsert_target(con, 'track', t, t, boards.get(t, ''), 0.95, 24)
        n['track'] += 1

    for i, q in enumerate((aliases().get('macro') or [])):
        _upsert_target(con, 'macro', f'M{i + 1:02d}', q, '宏观专项', 0.9, 24, query_template=q)
        n['macro'] += 1
    for i, q in enumerate((aliases().get('zhejiang') or [])):
        _upsert_target(con, 'macro', f'ZJ{i + 1:02d}', q, '浙江', 0.9, 24, query_template=q)
        n['macro'] += 1

    focus = load_yaml('focus_l3.yaml').get('nodes') or []
    vocab = (load_yaml('news_vocabulary.yaml').get('environments') or {})
    for r in focus:
        terms = [x for x in (vocab.get(r['code']) or {}).get('terms', []) if _valid_term(x, 2)][:3]
        _upsert_target(con, 'l3', r['code'], r['name'], '', 0.82, 48,
                       meta={'terms': terms, 'alignment': r.get('alignment')})
        n['l3'] += 1

    for r in con.execute("""SELECT key,chain_no,idx,name,short,category,rating,firm_list
                            FROM chain_node ORDER BY chain_no, idx"""):
        label = r['short'] or _clean_name(r['name'])
        if not _valid_term(label):
            continue
        pr = 0.5 + (0.15 if r['rating'] in ('领先', '较强') else 0) + (0.08 if r['firm_list'] not in ('', '[]', None) else 0)
        _upsert_target(con, 'chain_node', r['key'], label, str(r['chain_no']), min(pr, 0.9), 24 * 35,
                       meta={'chain_no': r['chain_no'], 'category': r['category']})
        n['chain_node'] += 1

    for r in _enterprise_pool(con):
        short = _clean_name(r['name'])
        if len(re.findall(r'[一-鿿]', short)) < 2:
            continue
        pr = 0.75 if r['province'] == '浙江省' else 0.6
        _upsert_target(con, 'enterprise', r['code'], r['name'], r['province'], pr, 24 * 36,
                       query_template=f'{short} AI', meta={'short': short, 'province': r['province'], 'city': r['city']})
        n['enterprise'] += 1

    for no, label in (aliases().get('chains') or {}).items():
        row = con.execute('SELECT no,name FROM roadmap_chain WHERE name=?', (_short_chain(no) + '产业链',)).fetchone()
        no = row['no'] if row else None
        if no is None:
            row = con.execute('SELECT no FROM roadmap_chain WHERE name LIKE ?', (_short_chain(no) + '%',)).fetchone()
            no = row['no'] if row else None
        if no is None:
            continue
        _upsert_target(con, 'en', no, label, '', 0.55, 24 * 3,
                       query_template=f'{label} AI news', meta={'chain_no': no})
        n['en'] += 1

    for r in con.execute('SELECT code,name,parent FROM industry_node WHERE level=4 ORDER BY seq'):
        if _valid_term(r['name'], 4):
            _upsert_target(con, 'l4', r['code'], r['name'], r['parent'] or '', 0.3, 24 * 60)
            n['l4'] += 1
    con.commit()
    return dict(n)


# ------------------------------------------------------------------ 规则链接

class MonitorLinker:
    def __init__(self, con):
        self.con = con
        self.chain_terms = []       # (term, chain_no, weight, kind, ref)
        self.l3_terms = []          # (term, code, weight)
        self.ent_by_prefix = defaultdict(list)   # first2 -> (term, code, name, province)
        self._build()

    def _build(self):
        for r in self.con.execute('SELECT no,name FROM roadmap_chain'):
            t = _short_chain(r['name'])
            if _valid_term(t):
                self.chain_terms.append((t, r['no'], 2.0, 'chain', str(r['no'])))
        for r in self.con.execute('SELECT key,chain_no,name,short FROM chain_node'):
            t = (r['short'] or _clean_name(r['name']))
            if _valid_term(t):
                self.chain_terms.append((t, r['chain_no'], 1.5, 'chain_node', r['key']))
        for r in self.con.execute('SELECT DISTINCT track FROM roadmap_chain'):
            t = r['track']
            if _valid_term(t):
                self.chain_terms.append((t, None, 0.8, 'track', t))

        vocab = (load_yaml('news_vocabulary.yaml').get('environments') or {})
        for r in self.con.execute('SELECT code,name FROM industry_node WHERE level=3'):
            terms = [r['name']] + [x for x in (vocab.get(r['code']) or {}).get('terms', [])][:4]
            for t in terms:
                if _valid_term(t, 2):
                    self.l3_terms.append((t, r['code'], 1.6 if t == r['name'] else 1.2))

        for r in self.con.execute('SELECT code,name,province FROM enterprise'):
            short = _clean_name(r['name'])
            norm = re.sub(r'\s+', '', short)
            for term in {norm, re.sub(r'(有限公司|股份有限公司|有限责任公司|集团|控股)$', '', norm)}:
                if len(re.findall(r'[一-鿿]', term)) >= 4:
                    self.ent_by_prefix[term[:2]].append((term, r['code'], r['name'], r['province']))

    def link(self, title: str, content: str) -> dict:
        text = f'{title or ""} {content or ""}'[:4000]
        title_l = (title or '').lower()
        text_l = text.lower()
        chain_score = defaultdict(float)
        chain_ev = defaultdict(list)
        node_score = defaultdict(float)
        for term, no, weight, kind, ref in self.chain_terms:
            t = term.lower()
            hit_title = t in title_l
            if not hit_title and t not in text_l:
                continue
            score = weight * (3 if hit_title else 1)
            if no is not None:
                chain_score[no] += score
                if len(chain_ev[no]) < 3:
                    chain_ev[no].append(term)
            if kind == 'chain_node':
                node_score[ref] += score
        chains = []
        for no, score in sorted(chain_score.items(), key=lambda x: -x[1])[:8]:
            row = self.con.execute('SELECT no,name,board,track FROM roadmap_chain WHERE no=?', (no,)).fetchone()
            if row:
                chains.append(dict(no=row['no'], name=_short_chain(row['name']), board=row['board'],
                                   track=row['track'], score=round(score, 2), method='rule',
                                   evidence=chain_ev[no]))
        chain_nodes = []
        for key, score in sorted(node_score.items(), key=lambda x: -x[1])[:8]:
            row = self.con.execute('SELECT key,chain_no,name,short FROM chain_node WHERE key=?', (key,)).fetchone()
            if row:
                chain_nodes.append(dict(key=row['key'], chain_no=row['chain_no'],
                                        name=row['short'] or _clean_name(row['name']), score=round(score, 2)))

        l3 = []
        l3_score = defaultdict(float)
        for term, code, weight in self.l3_terms:
            t = term.lower()
            if t in title_l or t in text_l:
                l3_score[code] += weight * (3 if t in title_l else 1)
        for code, score in sorted(l3_score.items(), key=lambda x: -x[1])[:5]:
            row = self.con.execute('SELECT code,name FROM industry_node WHERE code=?', (code,)).fetchone()
            if row:
                l3.append(dict(code=row['code'], name=row['name'], score=round(score, 2)))

        # 企业：用前 2 字索引缩小候选
        cand = set()
        for bg in {text[i:i + 2] for i in range(max(0, len(text) - 1))}:
            for item in self.ent_by_prefix.get(bg, []):
                cand.add(item)
        ents = []
        for term, code, name, province in cand:
            if term in text or name in text:
                score = (3 if term in title or name in title else 1) * (1.0 + min(len(term), 8) / 20)
                ents.append(dict(code=code, name=name, province=province, score=round(score, 2)))
        ents.sort(key=lambda x: -x['score'])
        ents = ents[:8]

        zj = 'none'
        if any(e.get('province') == '浙江省' for e in ents):
            zj = 'high'
        elif any(c in text for c in ZJ_CITIES):
            zj = 'medium'
        return dict(chains=chains, chain_nodes=chain_nodes, nodes=l3, enterprises=ents,
                    zhejiang={'relevance': zj})

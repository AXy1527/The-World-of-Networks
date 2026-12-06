"""linker.py —— 对象识别：资讯文本 → 平台产业节点与企业（信号说的是世界里哪个对象）

参考 zhilian-news-graph/backend/app/news_graph_domain/node_linker.py 重写，规则一致：
  · 词决定召回，打分决定挂接：得分 = Σ 来源权重 × 长度权重 min(len/4, 2.5) × 标题加权 1.5 × 深度加权 (1 + 0.25 × (层级 − 3))，
    低于 1.2 不挂；最多 5 个节点
  · 企业只用全称或 ≥ 4 字的去后缀简称匹配；标题出现或正文出现 ≥ 3 次为「主体」，否则「提及」
  · 多主题汇编稿（早报、8点1氪、多个分隔符）不挂接
"""
from __future__ import annotations

import re
from collections import defaultdict

from wlp.agents.event_agent import terms as T

MIN_NODE_SCORE, MIN_ENTERPRISE_NAME, MAX_NODES, MAX_ENTERPRISES = 1.2, 4, 5, 10
DIGEST_TITLE = re.compile(r'^\d+\s*点\s*\d+\s*氪|早报|晚报|日报速览|一周要闻|要闻速递|新闻早知道')
DIGEST_SEPARATORS, DIGEST_MIN_SEPARATORS = ('丨', '|', '；'), 2
SOURCE_WEIGHT = {'node_name': 1.0, 'definition_enum': 0.9, 'news_vocab': 1.2, 'product_category': 0.6, 'acronym_alias': 0.5}
LEGAL_SUFFIX = ('股份有限公司', '有限责任公司', '有限公司', '集团有限公司', '科技有限公司')


def aliases(name: str) -> list:
    out, t = [name], name
    for suf in LEGAL_SUFFIX:
        if t.endswith(suf):
            t = t[:-len(suf)]
            break
    t = t.strip()
    if t and t != name:
        out.append(t)
    return out


class Linker:
    def __init__(self, W):
        self.W = W
        self.terms = T.build(W)
        self.term_index = defaultdict(list)
        for l3, ts in self.terms.items():
            for t in ts:
                self.term_index[t.text].append((l3, t))
        self.firm_index = {}
        for l3 in self.terms:
            for f in W.enterprises_under(l3):
                for a in aliases(f['name']):
                    if len(a) >= MIN_ENTERPRISE_NAME:
                        self.firm_index.setdefault(a, f)

    @staticmethod
    def is_digest(title: str) -> bool:
        t = str(title or '').strip()
        return bool(t) and (bool(DIGEST_TITLE.search(t)) or sum(t.count(m) for m in DIGEST_SEPARATORS) >= DIGEST_MIN_SEPARATORS)

    def link(self, text: str, title: str = '') -> dict:
        body = f'{title}\n{text}' if title else str(text or '')
        if not body.strip():
            return dict(nodes=[], enterprises=[], is_digest=False)
        if self.is_digest(title):
            return dict(nodes=[], enterprises=[], is_digest=True)
        return dict(nodes=self._nodes(body, title), enterprises=self._firms(body, title), is_digest=False)

    def _nodes(self, body: str, title: str) -> list:
        scores, hits = defaultdict(float), defaultdict(list)
        for txt, entries in self.term_index.items():
            if txt not in body:
                continue
            lw = min(len(txt) / 4.0, 2.5)
            tw = 1.5 if title and txt in title else 1.0
            for l3, t in entries:
                code = t.node_code or l3
                scores[code] += SOURCE_WEIGHT.get(t.source, 0.5) * lw * tw * (1.0 + 0.25 * max(0, t.level - 3))
                hits[code].append(txt)
        out = []
        for code, sc in scores.items():
            if sc < MIN_NODE_SCORE or code not in self.W.nodes:
                continue
            n = self.W.nodes[code]
            l3 = self.W.ancestor_at_level(code, 3) or n
            out.append(dict(code=code, name=n['name'], level=n['level'], l3=l3['code'], l3_name=l3['name'], score=sc, terms=sorted(set(hits[code]), key=len, reverse=True)[:5]))
        out.sort(key=lambda m: (-m['score'], m['code']))
        return out[:MAX_NODES]

    def _firms(self, body: str, title: str) -> list:
        found = {}
        for a, f in self.firm_index.items():
            if a not in body:
                continue
            ex = found.get(f['code'])
            if ex is None or len(a) > len(ex['matched']):
                role = 'subject' if (title and a in title) or body.count(a) >= 3 else 'mentioned'
                found[f['code']] = dict(code=f['code'], name=f['name'], matched=a, node_codes=f['node_codes'][:5], province=f['province'], mention=role)
        return sorted(found.values(), key=lambda m: (m['mention'] != 'subject', -len(m['matched']), m['code']))[:MAX_ENTERPRISES]

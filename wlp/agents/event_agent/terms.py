"""terms.py —— 订阅词：从产业本体生成每个监控环节（L3）的识别词

参考 zhilian-news-graph/backend/app/news_graph_domain/subscription_terms.py 重写，规则一致：
  来源  node_name（节点名）· definition_enum（定义里「范围包括…」的枚举）· acronym_alias（缩写）· news_vocab（人工资讯语域词）
  过滤  长度 3—20（拉丁缩写 2）、通用词、型号 / 品牌 / 营销前缀 / 交付形态后缀
  去重  同一词出现在超过 3 个环节下的视为不能指示环节，丢弃
资讯语域词与监控范围用本平台自己的配置（config/news_vocabulary.yaml、focus_l3.yaml）。
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from wlp.util import load_yaml

GENERIC_TERMS = frozenset({
    '解决方案', '软件产品', '软件平台', '服务平台', '系统平台', '综合服务', '技术服务', '平台', '系统', '设备', '装备', '器件', '模组', '组件',
    '芯片', '软件', '硬件', '服务', '产品', '方案', '工具', '数据', '模型', '传感器', '控制器', '处理器', '整机', '终端', '材料', '工艺', '技术',
    '人工智能模型', '人工智能', '智能化', '数字化', '信息化', '工业软件',
})
MIN_LEN, MIN_LEN_ACRONYM, MAX_LEN = 3, 2, 20
ACRONYM_PATTERN = re.compile(r'^[A-Z][A-Za-z]{1,7}$')
ACRONYM_ALIASES = {
    'GPU': ('GPU', '图形处理器'), 'HBM': ('HBM', '高带宽内存'), 'CPO': ('CPO', '共封装光学'), 'NPU': ('NPU',), 'ASIC': ('ASIC',), 'FPGA': ('FPGA',),
    'DRAM': ('DRAM',), 'NAND': ('NAND',), 'SERDES': ('SerDes',), 'PCIE': ('PCIe',), 'CXL': ('CXL',), 'EDA': ('EDA',), 'MAAS': ('MaaS',),
    'RAG': ('RAG',), 'XR': ('XR',), 'SOC': ('SoC',), 'LLM': ('LLM', '大语言模型'),
}
MAX_ENVIRONMENTS = 3
ENUM_PATTERN = re.compile(r'范围包括([^。]+)')
SPLIT_PATTERN = re.compile(r'[、，,；;]')
TRIM_SUFFIX = re.compile(r'(等\d*类|等|相关|及其配套|及配套|产品族|品类|系列)$')
VENDOR_PATTERN = re.compile(r'[A-Za-z][A-Za-z0-9\-]*[\s\d][A-Za-z0-9\-]*\s*[一-鿿]|^\d')
BRAND_PATTERN = re.compile(r'^[A-Z][a-z]{3,}[一-鿿]')
MARKETING_PREFIX = re.compile(r'^(国内领先|国际领先|行业领先|自主可控|首创|独家)')
FORM_SUFFIX = re.compile(r'(解决方案|成套设备|配套设备|配套系统|及服务|销售及服务|产品及系统)$')


@dataclass(frozen=True)
class Term:
    text: str
    source: str
    level: int
    node_code: str


def clean(raw: str) -> str:
    t = str(raw or '').strip()
    t = re.sub(r'[（(][^）)]*[）)]$', '', t).strip()
    if MARKETING_PREFIX.match(t):
        return ''
    t = re.sub(r'^[^-:：]{2,12}\s*[-:：]\s*', '', t).strip()
    while True:
        x = TRIM_SUFFIX.sub('', t).strip()
        if x == t:
            return t
        t = x


def acceptable(t: str) -> bool:
    acr = bool(ACRONYM_PATTERN.match(t))
    if not ((MIN_LEN_ACRONYM if acr else MIN_LEN) <= len(t) <= MAX_LEN) or t in GENERIC_TERMS:
        return False
    if not re.search(r'[一-鿿A-Za-z]', t):
        return False
    if not acr and (VENDOR_PATTERN.search(t) or BRAND_PATTERN.match(t)):
        return False
    return not FORM_SUFFIX.search(t)


def enum_terms(definition: str) -> list:
    m = ENUM_PATTERN.search(definition or '')
    return [clean(x) for x in SPLIT_PATTERN.split(m.group(1))] if m else []


def focus_codes(W) -> list:
    """监控范围：config/focus_l3.yaml 里能对上平台 L3 产业链的编码。
    配置文件是旧编码（平台换过节点体系）时自动退回「全部 L3 产业链」，不让感知因为数据源换版而停住。"""
    f = load_yaml('focus_l3.yaml') or {}
    out = []
    for e in f.get('nodes') or []:
        c = str(e.get('code') or '').strip()
        n = W.nodes.get(c)
        if n and n['level'] == 3:
            out.append(c)
    if not out:
        out = sorted(c for c, n in W.nodes.items() if n['level'] == 3)
    if not out:
        raise ValueError('世界库里没有 L3 产业链节点：先跑 `python -m wlp platform sync`')
    return out


def news_vocab() -> dict:
    raw = load_yaml('news_vocabulary.yaml') or {}
    return {str(k): [str(t).strip() for t in (v or {}).get('terms') or [] if str(t).strip()] for k, v in (raw.get('environments') or {}).items()}


def collect(W, l3: str, vocab: dict) -> list:
    nodes = [W.nodes[l3]] + [n for n in W.descendants(l3) if n['level'] >= 4]
    tax = ' '.join(f"{n['name']} {n['definition']}" for n in nodes)
    latin = {t.upper() for t in re.findall(r'[A-Za-z][A-Za-z0-9\-]{1,}', tax)}
    out = []
    for n in nodes:
        nm = clean(n['name'])
        if acceptable(nm):
            out.append(Term(nm, 'node_name', n['level'], n['code']))
        for t in enum_terms(n['definition']):
            if acceptable(t):
                out.append(Term(t, 'definition_enum', n['level'], n['code']))
    for tok, al in ACRONYM_ALIASES.items():
        if tok in latin:
            out.extend(Term(a, 'acronym_alias', 3, l3) for a in al)
    out.extend(Term(t, 'news_vocab', 3, l3) for t in vocab.get(l3, []))
    return out


def build(W) -> dict:
    """{l3_code: [Term]}"""
    vocab = news_vocab()
    codes = focus_codes(W)
    raw = {c: collect(W, c, vocab) for c in codes}
    spread = defaultdict(set)
    for c, ts in raw.items():
        for t in ts:
            spread[t.text].add(c)
    out = {}
    for c in codes:
        seen, keep = set(), []
        for t in raw[c]:
            if t.text in seen or len(spread[t.text]) > MAX_ENVIRONMENTS:
                continue
            seen.add(t.text)
            keep.append(t)
        keep.sort(key=lambda t: (t.level, -len(t.text), t.text))
        out[c] = keep
    return out

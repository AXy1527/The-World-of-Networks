"""sim —— 推演（外围应用）：网络 · 引擎 · 建议。入口 run(W, sc, subject)"""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

from wlp.util import round_tree
from wlp.hub.sim import advise as _adv
from wlp.hub.sim import engine, network

ENGINE_ID = 'wlp.sim/0.1'


@lru_cache
def engine_digest() -> str:
    """引擎源码摘要：规则、网络、引擎、建议任一改动，旧推演结论都标为过期"""
    here = Path(__file__).parent
    return hashlib.sha256(b''.join((here / f).read_bytes() for f in ('rules.py', 'network.py', 'engine.py', 'advise.py'))).hexdigest()


_NETS = {}


def net_of(W):
    """推演网络 = 平台已确认供应关系 + 推断供应关系（只连整块空白板块内的环节，见 inferred.py；确认子图不变）"""
    from wlp.hub.sim import inferred
    key = (W.version, inferred.digest())
    if key not in _NETS:
        _NETS[key] = network.build(W.concepts, list(W.dependencies) + inferred.load(W))
    return _NETS[key]


def run(W, sc: dict, subject: str | None = None) -> dict:
    """一次推演：传导 → 取 3 位 → 本地暴露 → 建议。sc = {concept, engine, magnitude, duration, polarity}"""
    if sc['concept'] not in W.concepts:
        raise ValueError(f"产品概念不存在：{sc['concept']}")
    r = round_tree(engine.simulate(net_of(W), sc, W.concept_roadmap, W.chains))
    r['local_exposure'] = round_tree(_adv.local_exposure(W, r['hits'], sc['concept'], sc['magnitude'], subject))
    r['options'], r['advice'] = _adv.advise(sc, r, r['local_exposure'])
    return r

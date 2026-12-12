"""gateway.py —— 监测任务模型网关：任务分层、Token 用量与成本记录。

默认同一模型；可用 MONITOR_FAST_MODEL / MONITOR_DEEP_MODEL 覆盖。
分类和普通提取走 fast，因果/简报/问答走 deep。未配置模型时全部落到
agents.llm.Client 的默认模型，保持与旧行为一致。
"""
from __future__ import annotations

import os
from datetime import date

from wlp.agents.llm import Client, LLMError


class Gateway:
    def __init__(self, con, client=None):
        self.con = con
        self.client = client or Client(con)
        self.fast = os.getenv('MONITOR_FAST_MODEL') or self.client.cfg.get('model')
        self.deep = os.getenv('MONITOR_DEEP_MODEL') or self.client.cfg.get('model')

    @property
    def available(self) -> bool:
        return bool(self.client.transport or self.client.cfg.get('api_key'))

    def _client(self, tier: str):
        model = self.deep if tier == 'deep' else self.fast
        if not model or model == self.client.cfg.get('model'):
            return self.client
        c = Client(self.con)
        c.cfg = dict(c.cfg, model=model)
        return c

    def chat(self, purpose: str, messages: list, tier: str | None = None, json_mode=False, max_tokens=None):
        tier = tier or ('deep' if purpose in ('monitor_ask.v1', 'monitor_brief.v1', 'monitor_causal.v1') else 'fast')
        c = self._client(tier)
        r = c.chat(purpose, messages, json_mode=json_mode, max_tokens=max_tokens)
        u = r.get('usage') or {}
        pt = int(u.get('prompt_tokens') or 0)
        ct = int(u.get('completion_tokens') or 0)
        cost = round((pt * 0.000001 + ct * 0.000002), 6)   # 仅估算，实际以账单为准
        day = date.today().isoformat()
        self.con.execute('''INSERT INTO monitor_llm_usage(day,purpose,tier,calls,prompt_tokens,completion_tokens,cost)
                            VALUES(?,?,?,?,?,?,?)
                            ON CONFLICT(day,purpose,tier) DO UPDATE SET calls=calls+1,
                              prompt_tokens=prompt_tokens+excluded.prompt_tokens,
                              completion_tokens=completion_tokens+excluded.completion_tokens,
                              cost=cost+excluded.cost''',
                         (day, purpose, tier, 1, pt, ct, cost))
        self.con.commit()
        return dict(r, model=r.get('model') or c.cfg.get('model') or '', tokens=pt + ct, cost=cost,
                    tier=tier, usage=u)

    def info(self):
        return dict(available=self.available, fast=self.fast, deep=self.deep,
                    model=self.client.cfg.get('model'), calls=self.con.execute('SELECT COALESCE(SUM(calls),0) c FROM monitor_llm_usage').fetchone()['c'])

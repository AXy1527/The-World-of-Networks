"""llm.py —— 大模型接入层（OpenAI 兼容 /chat/completions；只用标准库）

  Client.available     是否已配置密钥（未配置时调用方退回规则）
  Client.chat          一次对话；json=True 时要求返回 JSON 对象并解析
  Client.tools_loop    工具调用循环（原生 function calling；接口不支持时改用文本协议 <tool_call>{...}</tool_call>）

缓存与审计：每次调用记一行 llm_call（purpose、模型、提示摘要、耗时、用量、结果）。
JSON 调用按 (purpose, model, 提示摘要) 命中缓存，重跑不重复计费、结果可复现。
测试可注入 transport（假模型），不发网络请求。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from wlp.util import CONFIG, load_yaml


def _env_file() -> dict:
    f = CONFIG / 'llm.env'
    out = {}
    if f.is_file():
        for line in f.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def settings() -> dict:
    y = load_yaml('llm.yaml')
    e = _env_file()
    pick = lambda k, d: os.environ.get(k) or e.get(k) or d
    return dict(base_url=re.sub(r'/chat/completions/?$', '', pick('LLM_BASE_URL', y['base_url']).rstrip('/')),   # 兼容写到 /chat/completions 的地址
                model=pick('LLM_MODEL', y['model']), api_key=pick('LLM_API_KEY', ''),
                temperature=y.get('temperature', 0), timeout_s=y.get('timeout_s', 90), max_tokens=y.get('max_tokens', 1600), uses=y.get('uses') or {})


class LLMError(RuntimeError):
    pass


def _http(base_url, api_key, body, timeout):
    req = urllib.request.Request(base_url + '/chat/completions', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + api_key})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}) if os.environ.get('LLM_NO_PROXY') else urllib.request.ProxyHandler())
    try:
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise LLMError(f'HTTP {e.code}: {e.read()[:300].decode("utf-8", "replace")}') from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise LLMError(f'网络错误：{e}') from e


def parse_json(text: str):
    """容错解析：去掉 ```json 围栏，取第一个完整 JSON 对象"""
    t = re.sub(r'^```(?:json)?\s*|\s*```$', '', (text or '').strip())
    try:
        return json.loads(t)
    except ValueError:
        i = t.find('{')
        depth, start = 0, None
        for k in range(max(i, 0), len(t)):
            if t[k] == '{':
                depth += 1
                start = k if start is None else start
            elif t[k] == '}':
                depth -= 1
                if depth == 0 and start is not None:
                    return json.loads(t[start:k + 1])
        raise LLMError('模型没有返回可解析的 JSON')


class Client:
    def __init__(self, con=None, transport=None):
        self.con, self.cfg = con, settings()
        self.transport = transport          # 测试用：callable(body) -> response dict
        self.lock = threading.Lock()         # 多线程预取时串行化缓存读写（连接为 check_same_thread=False）
        if con is not None:
            if not con.execute("SELECT 1 FROM pragma_database_list WHERE name='orch'").fetchone():   # 独立使用（未经 hub.store.connect）时建在当前库
                con.execute('CREATE TABLE IF NOT EXISTS llm_call (key TEXT, purpose TEXT, model TEXT, at TEXT, ms INTEGER, ok INTEGER, usage TEXT, request TEXT, response TEXT)')
                con.execute('CREATE INDEX IF NOT EXISTS ix_llm_key ON llm_call(key)')

    @property
    def available(self) -> bool:
        return bool(self.transport or self.cfg['api_key'])

    def enabled(self, use: str) -> bool:
        return self.available and bool(self.cfg['uses'].get(use, True))

    def info(self) -> dict:
        c = self.cfg
        return dict(configured=self.available, model=c['model'] if not self.transport else 'stub', base_url=c['base_url'], uses=c['uses'],
                    calls=self.con.execute('SELECT COUNT(*) c FROM llm_call').fetchone()['c'] if self.con else None)

    # ------------------------------------------------------------------ 底层
    def _send(self, body: dict) -> dict:
        if self.transport:
            return self.transport(body)
        if not self.cfg['api_key']:
            raise LLMError('未配置大模型密钥（config/llm.env 的 LLM_API_KEY）')
        return _http(self.cfg['base_url'], self.cfg['api_key'], body, self.cfg['timeout_s'])

    def _log(self, key, purpose, ms, ok, usage, req, resp):
        if self.con is None:
            return
        with self.lock:
            self._insert(key, purpose, ms, ok, usage, req, resp)

    def _insert(self, key, purpose, ms, ok, usage, req, resp):
        # 审计/缓存是尽力而为：监测采集高峰时不能因为写锁丢掉已成功的大模型结果
        try:
            self.con.execute('INSERT INTO llm_call VALUES(?,?,?,?,?,?,?,?,?)', (key, purpose, self.cfg['model'], datetime.now(timezone.utc).isoformat(timespec='seconds'), ms, int(ok),
                                                                                 json.dumps(usage or {}), json.dumps(req, ensure_ascii=False)[:20000], json.dumps(resp, ensure_ascii=False)[:20000]))
            self.con.commit()
        except sqlite3.OperationalError:
            pass

    def _cached(self, key):
        if self.con is None:
            return None
        with self.lock:
            r = self.con.execute('SELECT response FROM llm_call WHERE key=? AND ok=1 ORDER BY at DESC LIMIT 1', (key,)).fetchone()
        return json.loads(r['response']) if r else None

    # ------------------------------------------------------------------ 对话
    def chat(self, purpose: str, messages: list, json_mode=False, cache=True, max_tokens=None, json_fix=None) -> dict:
        """返回 {content, data(若 json_mode), model, cached}。json_fix：解析失败时的修复函数（如截断补全），修复成功视为成功"""
        body = dict(model=self.cfg['model'], messages=messages, temperature=self.cfg['temperature'], max_tokens=max(max_tokens or 0, self.cfg['max_tokens']))   # 调用方给的上限只能放宽，不能低于配置
        if json_mode:
            body['response_format'] = {'type': 'json_object'}
        key = purpose + ':' + hashlib.sha256(json.dumps([self.cfg['model'] if not self.transport else 'stub', messages], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
        if cache:
            hit = self._cached(key)
            if hit is not None:
                return dict(hit, cached=True)
        t0 = time.time()
        try:
            r = self._send(body)
        except LLMError as e:
            if json_mode and 'response_format' in str(e):      # 少数接口不支持 response_format：去掉重试
                body.pop('response_format')
                r = self._send(body)
            else:
                self._log(key, purpose, int((time.time() - t0) * 1000), False, None, body, dict(error=str(e)))
                raise
        ch = (r.get('choices') or [{}])[0]
        if not (ch.get('message') or {}).get('content') and ch.get('finish_reason') == 'length':
            # 推理模型思考用尽了输出上限：放宽一倍重试一次
            body = dict(body, max_tokens=body['max_tokens'] * 2)
            r = self._send(body)
            ch = (r.get('choices') or [{}])[0]
        msg = ch.get('message') or {}
        out = dict(content=msg.get('content') or '', model=r.get('model') or self.cfg['model'], usage=r.get('usage') or {})
        if not out['content']:
            self._log(key, purpose, int((time.time() - t0) * 1000), False, r.get('usage'), body, dict(out, finish_reason=ch.get('finish_reason')))
            raise LLMError(f"模型未返回答案（finish_reason={ch.get('finish_reason')}）")
        if json_mode:
            try:
                out['data'] = parse_json(out['content'])
            except (LLMError, ValueError) as e:
                try:
                    if not json_fix:
                        raise
                    out['data'], out['json_fixed'] = json_fix(out['content']), True
                except (LLMError, ValueError):
                    self._log(key, purpose, int((time.time() - t0) * 1000), False, r.get('usage'), body, out)
                    raise LLMError(f'JSON 解析失败：{e}') from e
        self._log(key, purpose, int((time.time() - t0) * 1000), True, r.get('usage'), body, out)
        return dict(out, cached=False)

    # ------------------------------------------------------------------ 工具调用
    def tools_loop(self, purpose: str, messages: list, tools: list, run_tool, max_steps=10, on_event=None) -> dict:
        """tools：[{name, description, parameters}]；run_tool(name, args) -> 可 JSON 序列化的结果。
        返回 {content, steps:[{tool, args, result}], text_mode}"""
        emit = on_event or (lambda *_: None)
        msgs, steps, text_mode = list(messages), [], False
        spec = [dict(type='function', function=t) for t in tools]
        for _ in range(max_steps):
            body = dict(model=self.cfg['model'], messages=msgs, temperature=self.cfg['temperature'], max_tokens=self.cfg['max_tokens'])
            if not text_mode:
                body['tools'] = spec
            t0 = time.time()
            try:
                r = self._send(body)
            except LLMError as e:
                if not text_mode and re.search(r'tool|function', str(e), re.I):
                    text_mode = True
                    msgs[0] = dict(msgs[0], content=msgs[0]['content'] + _TEXT_PROTOCOL.format(tools=json.dumps(tools, ensure_ascii=False)))
                    emit('warn', '接口不支持原生函数调用，改用文本协议')
                    continue
                self._log(purpose, purpose, int((time.time() - t0) * 1000), False, None, body, dict(error=str(e)))
                raise
            m = (r.get('choices') or [{}])[0].get('message') or {}
            self._log(purpose, purpose, int((time.time() - t0) * 1000), True, r.get('usage'), dict(n_messages=len(msgs)), m)
            calls = []
            if not text_mode and m.get('tool_calls'):
                msgs.append(dict(role='assistant', content=m.get('content') or '', tool_calls=m['tool_calls']))
                for tc in m['tool_calls']:
                    try:
                        a = json.loads(tc['function'].get('arguments') or '{}')
                    except ValueError:
                        a = {}
                    calls.append((tc.get('id'), tc['function']['name'], a))
            elif text_mode:
                found = re.findall(r'<tool_call>\s*(\{.*?\})\s*</tool_call>', m.get('content') or '', re.S)
                if found:
                    msgs.append(dict(role='assistant', content=m.get('content') or ''))
                    for f in found:
                        try:
                            j = json.loads(f)
                            calls.append((None, j.get('name'), j.get('arguments') or {}))
                        except ValueError:
                            pass
            if not calls:
                return dict(content=m.get('content') or '', steps=steps, text_mode=text_mode)
            results = []
            for cid, name, a in calls:
                emit('tool', f'{name} {json.dumps(a, ensure_ascii=False)[:120]}')
                try:
                    res = run_tool(name, a)
                except Exception as e:  # noqa: BLE001 —— 工具错误回给模型，让它改
                    res = dict(error=f'{type(e).__name__}: {e}')
                steps.append(dict(tool=name, args=a, result=res))
                results.append((cid, name, res))
            for cid, name, res in results:
                payload = json.dumps(res, ensure_ascii=False)[:6000]
                if not text_mode:
                    msgs.append(dict(role='tool', tool_call_id=cid, content=payload))
                else:
                    msgs.append(dict(role='user', content=f'<tool_result name="{name}">{payload}</tool_result>'))
        msgs.append(dict(role='user', content='已达到工具调用上限，请直接给出最终答案。'))
        r = self._send(dict(model=self.cfg['model'], messages=msgs, temperature=self.cfg['temperature'], max_tokens=self.cfg['max_tokens']))
        return dict(content=((r.get('choices') or [{}])[0].get('message') or {}).get('content') or '', steps=steps, text_mode=text_mode)


_TEXT_PROTOCOL = '''

【工具调用协议】可用工具（JSON Schema）：{tools}
需要调用工具时，只输出一行或多行：<tool_call>{{"name": 工具名, "arguments": {{...}}}}</tool_call>
工具结果会以 <tool_result name="...">…</tool_result> 返回。不再需要工具时，直接输出最终答案。'''

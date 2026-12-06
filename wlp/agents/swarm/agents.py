"""agents.py —— 需要大模型的部分：主体画像、主体决策、主体访谈、推演报告（ReACT）

设计参考 MiroFish（AGPL-3.0）：
  - 画像：oasis_profile_generator.py（实体 → persona，分批 + 失败兜底）
  - 决策：OASIS 中 Agent 按人设逐轮选动作 → 这里一期一次批量调用，从封闭动作集中选
  - 访谈：SimulationRunner.interview_agent（向模拟中的 Agent 提问）
  - 报告：report_agent.py 的「先规划大纲 → 逐章 ReACT（Thought / 工具 / Observation / Final Answer）」，
          工具次数下限与上限、同时出现工具调用与 Final Answer 的冲突处理、剔除模型伪造的工具结果
代码为本平台独立实现（未复制 MiroFish 源码）；与 MiroFish 不同：
  - 所有数字由确定性引擎给出，模型只能引用事实编号 [F…]，无效引用丢弃
  - 决策只能从动作集里选，选错 / 失败退回规则，并在日志里标明 decided_by
"""
from __future__ import annotations

import json
import re

from wlp.agents.llm import LLMError, parse_json
from wlp.agents.swarm import analysis as AN
from wlp.agents.swarm.rules import ACTIONS, ROLES

PURPOSE = dict(persona='swarm.persona.v1', decide='swarm.decide.v1', interview='swarm.interview.v1',
               outline='swarm.outline.v1', section='swarm.section.v1', chat='swarm.chat.v1')


def harden_json(text: str):
    """容错 JSON：去推理标签与围栏 → 直接解析 → 截断补全（补引号与括号）→ 去控制字符。
    思路参考 MiroFish simulation_config_generator._fix_truncated_json / _try_fix_config_json，独立实现。"""
    t = re.sub(r'<think>[\s\S]*?</think>', '', text or '').strip().lstrip('\ufeff')
    t = re.sub(r'^```(?:json)?\s*\n?', '', t, flags=re.I)
    t = re.sub(r'\n?```\s*$', '', t)
    try:
        return parse_json(t)
    except (LLMError, ValueError):
        pass
    i = t.find('{')
    if i < 0:
        raise LLMError('模型没有返回 JSON')
    s = t[i:]
    stack, in_str, esc = [], False, False
    for ch in s:
        if in_str:
            esc = (ch == '\\') and not esc
            if ch == '"' and not esc:
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in '{[':
            stack.append('}' if ch == '{' else ']')
        elif ch in '}]' and stack:
            stack.pop()
    fixed = s + ('"' if in_str else '') + ''.join(reversed(stack))
    for cand in (fixed, re.sub(r'[\x00-\x1f]', ' ', fixed), re.sub(r',\s*([}\]])', r'\1', re.sub(r'[\x00-\x1f]', ' ', fixed))):
        try:
            return json.loads(cand)
        except ValueError:
            continue
    raise LLMError('JSON 修复失败')


def _chat_json(cli, purpose, system, user):
    r = cli.chat(purpose, [dict(role='system', content=system), dict(role='user', content=user)], json_mode=True, json_fix=harden_json)
    d = r.get('data')
    if not isinstance(d, dict):
        raise LLMError('模型返回的 JSON 不是对象')
    return d


# ---------------------------------------------------------------- 画像（只描述，不进计算）
SYS_PERSONA = '''你是产业研究员。为推演中的每个主体写一句 40—80 字的画像：它是谁、在本次冲击里处境如何、通常会怎么应对。
只能使用给定的事实（企业名、城市、角色、所在环节、产能份额、资质标签、库存月数），不得编造营收、员工数、客户名单等事实。
输出 JSON：{"personas": {"主体编号": "画像", ...}}'''


def personas(cli, agents: list, outcome: dict) -> dict:
    rows = [dict(id=a['id'], name=a['name'], city=a.get('city'), role=a['role_label'], node=a.get('node_name'), share=a.get('capacity_share'),
                 features=a.get('features'), inventory_months=a.get('inventory_months')) for a in agents]
    user = f"冲击：{outcome['result']['engine_label']}，源产品 {outcome['request']['concept']}，强度 {outcome['request']['magnitude']}，持续 {outcome['request']['duration']} 期。\n主体：{json.dumps(rows, ensure_ascii=False)}"
    d = _chat_json(cli, PURPOSE['persona'], SYS_PERSONA, user)
    return {k: str(v)[:160] for k, v in (d.get('personas') or {}).items()}


# ---------------------------------------------------------------- 决策（一期一次批量）
SYS_DECIDE = '''你在模拟产业链冲击下各主体的决策。每一期，你会收到本期活跃主体的处境（本期承受的冲击、冲击还剩几期、可选动作）。
为每个主体从它的「可选动作」里选一个，并给出一句理由。
规则：只能从该主体的可选动作中选；不要编造数字；冲击还很长时才考虑见效慢的动作；冲击即将结束时倾向观望。
输出 JSON：{"decisions": [{"agent": "主体编号", "action": "动作名", "reason": "一句理由"}]}'''


class LLMPolicy:
    """runner.run 的 policy：decide_round(t, items) -> {agent_id: (action, reason)}"""

    def __init__(self, cli):
        self.cli, self.calls, self.invalid, self.missing = cli, 0, 0, 0

    def decide_round(self, t: int, items: list) -> dict:
        rows = [dict(agent=x['agent']['id'], name=x['agent']['name'], role=ROLES[x['agent']['role']], persona=x['agent']['persona'],
                     exposure=x['obs']['exposure'], source_severity=x['obs']['source_severity'], remaining_periods=x['obs']['remaining'],
                     reports_received=x['obs']['reports'] if x['agent']['kind'] == 'government' else None,
                     inventory_months=x['agent'].get('inventory_months'), switch_lag=x['agent'].get('switch_lag'),
                     actions={k: ACTIONS[x['agent']['kind']][k] for k in x['actions']}) for x in items]
        self.calls += 1
        d = _chat_json(self.cli, PURPOSE['decide'], SYS_DECIDE, f'第 {t} 期。活跃主体：{json.dumps(rows, ensure_ascii=False)}')
        out = {}
        for x in d.get('decisions') or []:
            aid, act = str(x.get('agent') or ''), str(x.get('action') or '')
            if aid and act:
                out[aid] = (act, str(x.get('reason') or '')[:120])
        allowed = {x['agent']['id']: set(x['actions']) for x in items}
        bad = [aid for aid, (act, _) in out.items() if act not in allowed.get(aid, set())]
        self.invalid += len(bad)                           # 选了动作集外 / 已做过的动作（runner 会退回规则）
        self.missing += sum(1 for aid in allowed if aid not in out)
        return out


# ---------------------------------------------------------------- 访谈
SYS_INTERVIEW = '''你扮演产业链推演中的一个主体，用第一人称回答提问。
只能依据给你的「画像」和「推演记录」回答：
- 只能说记录里列出的动作；记录写「没有采取任何动作」时，必须如实说没有行动，不得声称做过任何应对
- 记录里「没有做过的动作」，不能说自己做过
- 承受冲击的变化如果来自别的主体，要说清楚不是自己的功劳
- 不得编造记录之外的数字或事实；记录里没有的内容就说"推演里没有涉及"
回答 60—150 字。'''

# 动作 → 回答里表示「我做了这件事」的说法（用于核对访谈有没有声称做过没做的事）
ACTION_CLAIMS = {
    'draw_inventory': ['动用库存', '消化库存', '消化现有库存', '用库存', '动用了库存'],
    'switch_supplier': ['切换供应商', '新增供应商', '换供应商', '锁定新的供应', '新的供应渠道', '询价'],
    'expand_capacity': ['扩产', '扩大产能', '增产'],
    'report_gov': ['上报', '向政府报告', '向主管部门报告'],
    'coordinate_supply': ['保供协调', '组织对接'],
    'issue_policy': ['出台政策', '出台扶持'],
    'launch_recruit': ['启动招商', '补链招商'],
}
NEG_BEFORE = re.compile(r'(没有|未|不|并未|无|没)[^，。；！？]{0,6}$')


def claim_check(answer: str, agent: dict, done: set) -> list:
    """找出回答里声称做过、但推演记录里没有的动作（否定说法不算）"""
    bad = []
    for act, words in ACTION_CLAIMS.items():
        if act in done or act not in agent['actions']:
            continue
        for w in words:
            for m in re.finditer(re.escape(w), answer):
                if not NEG_BEFORE.search(answer[max(0, m.start() - 10):m.start()]):
                    bad.append(w)
                    break
            if bad and bad[-1] == w:
                break
    return bad


def interview(cli, agent: dict, record_text: str, question: str, done: set | None = None) -> dict:
    msgs = [dict(role='system', content=SYS_INTERVIEW), dict(role='user', content=f"画像：{agent['persona']}\n推演记录：\n{record_text}\n\n提问：{question}")]
    clean = lambda c: re.sub(r'<think>[\s\S]*?</think>', '', c).strip()
    r = cli.chat(PURPOSE['interview'], msgs)
    ans = clean(r['content'])
    bad = claim_check(ans, agent, done or set())
    retried = False
    if bad:                                        # 声称做过没做的事：指出来让模型按记录重答一次
        retried = True
        msgs += [dict(role='assistant', content=ans), dict(role='user', content=f"你的回答里提到「{'、'.join(bad)}」，但推演记录显示你没有做过这些动作。请只依据记录重新回答。")]
        r = cli.chat(PURPOSE['interview'], msgs)
        ans = clean(r['content'])
        bad = claim_check(ans, agent, done or set())
    return dict(answer=ans, model=r['model'], cached=r.get('cached'), retried=retried, unsupported_claims=bad)


# ---------------------------------------------------------------- 报告：大纲 + 逐章 ReACT
SYS_OUTLINE = '''你是产业链风险研判报告的撰写者，拥有对推演世界的"上帝视角"。我们在数字世界里注入了一个冲击，并让企业、政府等主体逐期决策与行动。
请设计一份推演报告的大纲，回答：冲击之下发生了什么、各类主体如何应对、哪些应对有效、哪些来不及、对决策者意味着什么。
章节 3—5 个，不要子章节。只依据给定事实。输出 JSON：{"title": "...", "summary": "一句话核心结论（须引用事实编号如 [F4]）", "sections": [{"title": "...", "focus": "本章要回答的问题"}]}'''

SYS_SECTION = '''你在撰写推演报告的一个章节。报告：{title}。本章：{section}（{focus}）。

每次回复只能做两件事之一：
A. 调用一个工具：先写一句思考，然后输出
<tool_call>{{"name": "工具名", "parameters": {{...}}}}</tool_call>
系统会把结果返回给你。不要自己编写工具结果。
B. 输出最终内容：以 "Final Answer:" 开头写正文。

可用工具：
{tools}

要求：
- 至少调用 {min_tools} 次工具、最多 {max_tools} 次，混合使用不同工具
- 正文 150—400 字，用 **粗体** 代替小标题，不要写任何 # 标题
- 每个结论句末尾用 [F编号] 标注依据，只能引用下面的事实清单里存在的编号；工具结果里的数字须与事实清单一致
- 不要重复前面章节已写过的内容

事实清单：
{facts}'''

TOOL_RE = re.compile(r'<tool_call>\s*(\{.*?\})\s*</tool_call>', re.S)


def strip_fake_results(text: str) -> str:
    """剔除模型伪造的 <tool_result>…</tool_result> 段（MiroFish _strip_fake_tool_results 的同类处理）"""
    t = re.sub(r'<tool_result\b[^>]*>[\s\S]*?</tool_result>', '', text or '', flags=re.I)
    t = re.sub(r'<tool_result\b[\s\S]*$', '', t, flags=re.I)
    return re.sub(r'\n{3,}', '\n\n', t).strip()


def parse_tool(text: str, valid: set):
    for m in TOOL_RE.finditer(text or ''):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        name = d.get('name') or d.get('tool')
        if name in valid:
            return name, d.get('parameters') or d.get('params') or d.get('arguments') or {}
    s = (text or '').strip()
    if s.startswith('{') and s.endswith('}'):
        try:
            d = json.loads(s)
            if (d.get('name') or d.get('tool')) in valid:
                return d.get('name') or d.get('tool'), d.get('parameters') or {}
        except ValueError:
            pass
    return None


def keep_cited(text: str, valid_ids: set) -> tuple[str, list]:
    """逐句检查引用：引用了不存在的事实编号的句子删除；返回 (正文, 被删句子)"""
    out, dropped = [], []
    for para in re.split(r'\n{2,}', text.strip()):
        kept = []
        for sent in re.split(r'(?<=[。！？；])', para):
            refs = re.findall(r'\[(F\d+)\]', sent)
            if refs and not all(r in valid_ids for r in refs):
                dropped.append(sent.strip())
                continue
            kept.append(sent)
        p = ''.join(kept).strip()
        if p:
            out.append(p)
    return '\n\n'.join(out), dropped


def section_react(cli, outline: dict, sec: dict, ctx: dict, previous: list, min_tools=2, max_tools=4, max_iter=7, log=None) -> dict:
    specs = AN.tool_specs()
    valid = {t['name'] for t in specs}
    tools_txt = '\n'.join(f"- {t['name']}：{t['description']}" for t in specs)
    facts_txt = '\n'.join(f"[{f['id']}] {f['text']}" for f in ctx['facts'])
    sysm = SYS_SECTION.format(title=outline['title'], section=sec['title'], focus=sec.get('focus', ''), tools=tools_txt, min_tools=min_tools, max_tools=max_tools, facts=facts_txt)
    prev = '\n\n'.join(f"【{p['title']}】{p['content'][:500]}" for p in previous) or '（无）'
    msgs = [dict(role='system', content=sysm), dict(role='user', content=f'前面已完成的章节（避免重复）：\n{prev}\n\n请开始撰写「{sec["title"]}」：先思考需要什么信息，再调用工具。')]
    used, calls, conflicts, trace = set(), 0, 0, []
    emit = log or (lambda *a: None)
    for it in range(max_iter):
        r = cli.chat(PURPOSE['section'], msgs, cache=True)
        text = r['content'] or ''
        tc = parse_tool(text, valid)
        final = 'Final Answer:' in text
        if tc and final:                                   # 冲突：同一回复既调工具又写最终内容
            conflicts += 1
            msgs += [dict(role='assistant', content=strip_fake_results(text)),
                     dict(role='user', content='格式错误：一次回复只能调用一个工具，或只输出 Final Answer，不能同时出现。请重新回复。')]
            if conflicts <= 2:
                continue
            text, final = text[:text.find('</tool_call>') + len('</tool_call>')], False   # 第三次：截到第一个工具调用执行
        if final and not tc:
            if calls < min_tools:
                miss = '、'.join(sorted(valid - used))
                msgs += [dict(role='assistant', content=strip_fake_results(text)),
                         dict(role='user', content=f'你只调用了 {calls} 次工具，至少需要 {min_tools} 次。还没用过的工具：{miss}。')]
                continue
            body = text.split('Final Answer:', 1)[1]
            body = re.sub(r'^\s*#+\s.*$', '', body, flags=re.M).strip()
            body, dropped = keep_cited(body, {f['id'] for f in ctx['facts']})
            emit('section_done', dict(section=sec['title'], tools=calls, dropped=len(dropped)))
            return dict(title=sec['title'], content=body, tool_calls=calls, trace=trace, dropped=dropped, conflicts=conflicts)
        if tc:
            name, args = tc
            if calls >= max_tools:
                msgs += [dict(role='assistant', content=strip_fake_results(text)),
                         dict(role='user', content=f'工具调用已达上限（{max_tools} 次），请直接以 "Final Answer:" 开头输出正文。')]
                continue
            res = AN.run_tool(name, args, ctx)
            calls += 1
            used.add(name)
            trace.append(dict(tool=name, args=args, result=res[:600]))
            emit('tool', dict(section=sec['title'], tool=name, args=args))
            msgs += [dict(role='assistant', content=strip_fake_results(text)[:1500]),
                     dict(role='user', content=f"Observation（{name} 返回）：\n{res}\n\n已调用 {calls}/{max_tools} 次（已用：{'、'.join(sorted(used))}）。信息够了就以 \"Final Answer:\" 输出正文，否则再调一个工具。")]
            continue
        msgs += [dict(role='assistant', content=text[:800]), dict(role='user', content='请调用一个工具，或以 "Final Answer:" 开头输出正文。')]
    msgs.append(dict(role='user', content='已达到最大轮次，请立即以 "Final Answer:" 开头输出正文。'))
    r = cli.chat(PURPOSE['section'], msgs, cache=True)
    body = (r['content'] or '').split('Final Answer:', 1)[-1]
    body, dropped = keep_cited(re.sub(r'^\s*#+\s.*$', '', body, flags=re.M), {f['id'] for f in ctx['facts']})
    return dict(title=sec['title'], content=body, tool_calls=calls, trace=trace, dropped=dropped, conflicts=conflicts, forced=True)


def report(cli, ctx: dict, log=None) -> dict:
    emit = log or (lambda *a: None)
    facts_txt = '\n'.join(f"[{f['id']}] {f['text']}" for f in ctx['facts'])
    emit('planning', {})
    ol = _chat_json(cli, PURPOSE['outline'], SYS_OUTLINE, f'事实清单：\n{facts_txt}')
    secs = [dict(title=str(s.get('title') or f'第{i + 1}章')[:40], focus=str(s.get('focus') or s.get('description') or '')[:120]) for i, s in enumerate((ol.get('sections') or [])[:5])]
    if len(secs) < 2:
        secs = [dict(title='冲击与传导', focus='冲击如何沿产业链传到省内企业'), dict(title='主体应对与时机', focus='哪些应对有效、哪些来不及'),
                dict(title='对决策者的含义', focus='接下来该盯什么、该提前准备什么')]
    outline = dict(title=str(ol.get('title') or '产业链冲击多主体推演报告')[:60], summary=str(ol.get('summary') or ''), sections=secs)
    summ, dropped = keep_cited(outline['summary'], {f['id'] for f in ctx['facts']})
    outline['summary'] = summ
    emit('outline', outline)
    done = []
    for i, s in enumerate(secs):
        emit('section_start', dict(index=i, title=s['title']))
        done.append(section_react(cli, outline, s, ctx, done, log=emit))
    return dict(outline=outline, sections=done, summary_dropped=dropped)


# ---------------------------------------------------------------- 与报告对话
SYS_CHAT = '''你是这份推演报告的作者，回答用户追问。可以调用工具查推演记录（每次回复最多调一个工具，格式同前：<tool_call>{{"name":..., "parameters":{{...}}}}</tool_call>），
最多调用 2 次。回答要简洁，结论句标注 [F编号]，只能引用事实清单中的编号。
可用工具：
{tools}
事实清单：
{facts}
报告正文（节选）：
{report}'''


def chat(cli, ctx: dict, rep: dict, history: list, message: str) -> dict:
    specs = AN.tool_specs()
    valid = {t['name'] for t in specs}
    body = '\n\n'.join(f"【{s['title']}】{s['content']}" for s in rep.get('sections') or [])[:6000]
    sysm = SYS_CHAT.format(tools='\n'.join(f"- {t['name']}：{t['description']}" for t in specs), facts='\n'.join(f"[{f['id']}] {f['text']}" for f in ctx['facts']), report=body)
    msgs = [dict(role='system', content=sysm)] + [dict(role=h['role'], content=h['content']) for h in history[-8:]] + [dict(role='user', content=message)]
    calls = []
    for _ in range(3):
        r = cli.chat(PURPOSE['chat'], msgs, cache=False)
        tc = parse_tool(r['content'], valid)
        if tc and len(calls) < 2:
            res = AN.run_tool(tc[0], tc[1], ctx)
            calls.append(dict(tool=tc[0], args=tc[1]))
            msgs += [dict(role='assistant', content=strip_fake_results(r['content'])), dict(role='user', content=f'Observation：\n{res}\n请回答用户的问题。')]
            continue
        ans = strip_fake_results(re.sub(r'<tool_call>[\s\S]*?</tool_call>', '', r['content'])).split('Final Answer:', 1)[-1].strip()
        ans, dropped = keep_cited(ans, {f['id'] for f in ctx['facts']})
        return dict(answer=ans, tool_calls=calls, dropped=dropped)
    return dict(answer='（未能在限定步数内给出回答）', tool_calls=calls, dropped=[])

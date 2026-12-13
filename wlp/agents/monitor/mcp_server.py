"""mcp_server.py —— 研究员 MCP 工具（只读，基于监测库）。

本地：python -m wlp monitor mcp --transport stdio
SSE：python -m wlp monitor mcp --transport sse --host 127.0.0.1 --port 8790
未配置 WLP_MCP_TOKEN 时只应绑定 loopback；生产接入由部署层做鉴权/反代。
"""
from __future__ import annotations

import inspect
import json
from functools import wraps

from wlp.util import DB_PATH
from .query import MonitorReader
from . import ask as ASK, assets as ASSETS, auth, alignment as ALIGN, coverage as COV, evolution as ONTO, hypothesis as HYP, ontology_agent as OAGENT, semantic as SEM
from .gateway import Gateway


def _j(x) -> str:
    return json.dumps(x, ensure_ascii=False, default=str)


def register(mcp):
    def with_reader(fn):
        sig = inspect.signature(fn)
        @wraps(fn)
        def inner(*a, **kw):
            r = MonitorReader()
            try:
                return fn(r, *a, **kw)
            finally:
                r.close()
        # 把第一个参数（reader）从 MCP 工具签名里移除，避免暴露给模型
        inner.__signature__ = sig.replace(parameters=list(sig.parameters.values())[1:])
        return inner

    @mcp.tool()
    @with_reader
    def search_industry_dynamics(r: MonitorReader, q: str = '', from_date: str | None = None,
                                 to_date: str | None = None, chain_no: int | None = None,
                                 board: str | None = None, category: str | None = None,
                                 min_impact: int | None = None, limit: int = 20,
                                 cursor: str | None = None) -> str:
        """检索平台上的 AI 产业动态（标题/正文、时间、链、板块、类别、影响力）。"""
        return _j(r.items(limit=limit, cursor=cursor, q=q, date_from=from_date, date_to=to_date,
                          chain=chain_no, board=board, category=category, min_impact=min_impact))

    @mcp.tool()
    @with_reader
    def get_industry_dynamic(r: MonitorReader, id: str, include_content: bool = False) -> str:
        """按 ID 取一条动态的详情（摘要、产业链归属、企业、证据）。"""
        return _j(r.item(id, include_content=include_content))

    @mcp.tool()
    @with_reader
    def list_industry_chains(r: MonitorReader, window_days: int = 7) -> str:
        """列出平台 104 条产业链及窗口内动态数/高影响数。"""
        return _j(r.chains(window_days=window_days))

    @mcp.tool()
    @with_reader
    def get_industry_chain_dynamics(r: MonitorReader, chain_no: int, from_date: str | None = None,
                                    to_date: str | None = None, limit: int = 20,
                                    cursor: str | None = None) -> str:
        """取某条产业链的动态清单。"""
        return _j(r.items(limit=limit, cursor=cursor, chain=chain_no, date_from=from_date, date_to=to_date))

    @mcp.tool()
    @with_reader
    def get_industry_chain_daily(r: MonitorReader, chain_no: int, from_date: str | None = None,
                                 to_date: str | None = None) -> str:
        """取某条产业链的每日动态统计。"""
        return _j(r.chain_daily(chain_no, from_date, to_date))

    @mcp.tool()
    @with_reader
    def list_causal_chains(r: MonitorReader, from_date: str | None = None, to_date: str | None = None,
                           chain_no: int | None = None, limit: int = 20) -> str:
        """列出因果链（假设性研判，引用动态 ID）。"""
        days = 90
        return _j(r.causal(days=days, limit=limit, chain=chain_no))

    @mcp.tool()
    @with_reader
    def get_causal_chain(r: MonitorReader, id: str) -> str:
        """取一条因果链的步骤与引用。"""
        return _j(r.causal_one(id))

    @mcp.tool()
    @with_reader
    def list_industry_briefs(r: MonitorReader, kind: str | None = None, limit: int = 20) -> str:
        """列出产业简报（日报/种子/专题）。"""
        return _j(r.briefs(kind=kind, limit=limit))

    @mcp.tool()
    @with_reader
    def get_industry_brief(r: MonitorReader, id: str) -> str:
        """取一篇产业简报的正文与引用。"""
        return _j(r.brief(id))

    @mcp.tool()
    @with_reader
    def get_monitor_stats(r: MonitorReader) -> str:
        """监测库总览：动态数、覆盖链/节点/企业、最近运行。"""
        return _j(r.stats())

    @mcp.tool()
    @with_reader
    def get_platform_chain(r: MonitorReader, chain_no: int, window_days: int = 14) -> str:
        """平台产业链上下文：链节点、覆盖与最近动态。"""
        return _j(r.chain(chain_no, window_days=window_days))

    @mcp.tool()
    @with_reader
    def get_platform_node(r: MonitorReader, code: str, days: int = 14) -> str:
        """平台产业节点上下文与相关动态。"""
        return _j(r.context(node=code, days=days))

    @mcp.tool()
    def ask_industry_situation(question: str, chain_no: int | None = None, board: str | None = None,
                               enterprise: str | None = None, from_date: str | None = None,
                               to_date: str | None = None) -> str:
        """用自然语言问 AI 产业态势；回答带动态引用、工具轨迹与 Token 成本。"""
        scope = dict(chain=chain_no, board=board, enterprise=enterprise, **{'from': from_date, 'to': to_date})
        con = auth.connect(DB_PATH)
        try:
            return _j(ASK.ask(con, Gateway(con), question, {k: v for k, v in scope.items() if v not in (None, '')}))
        finally:
            con.close()

    @mcp.tool()
    def get_semantic_context(chain_no: int | None = None, node: str | None = None,
                             enterprise: str | None = None, q: str | None = None) -> str:
        """监测语义层：术语/别名、指标口径、链节点与企业上下文。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(SEM.context(con, chain=chain_no, node=node, enterprise=enterprise, q=q))
        finally:
            con.close()

    @mcp.tool()
    def get_industry_asset(id: str) -> str:
        """按资产 ID 取情境资产（动态/链/事件/简报）。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(ASSETS.asset(con, id))
        finally:
            con.close()

    @mcp.tool()
    def get_situation_coverage(kind: str | None = None, status: str | None = None, limit: int = 100) -> str:
        """监测覆盖盲区：链/链节点/企业的覆盖状态与置信度。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(dict(rows=COV.list_coverage(con, target_type=kind, status=status, limit=limit), summary=COV.summary(con)))
        finally:
            con.close()

    @mcp.tool()
    def list_causal_hypotheses(limit: int = 20) -> str:
        """因果假设账本：预测、置信度、验证状态。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(dict(rows=HYP.list_all(con, limit=limit)))
        finally:
            con.close()

    @mcp.tool()
    def list_ontology_candidates(status: str = 'candidate', limit: int = 50) -> str:
        """本体演化候选：从监测语料发现的新术语/技术/实体。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(dict(rows=ONTO.list_all(con, status=status, limit=limit)))
        finally:
            con.close()

    @mcp.tool()
    def list_route_alignment(status: str | None = None, chain: str | None = None, limit: int = 100) -> str:
        """路线图/项目与资讯对齐：哪些项目活跃、安静或完全没有资讯。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(dict(rows=ALIGN.list_all(con, status=status, chain=chain, limit=limit), summary=ALIGN.summary(con)))
        finally:
            con.close()

    @mcp.tool()
    def get_ontology_graph(status: str = 'accepted', limit: int = 200) -> str:
        """本体演化图：Agent 补全的节点定义、上下游和实体关系边（accepted/proposed/all）。"""
        con = auth.connect(DB_PATH)
        try:
            return _j(OAGENT.graph(con, status=status, limit=limit))
        finally:
            con.close()


def create_server(host='127.0.0.1', port=8790):
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP('incore-ai-monitor', host=host, port=port)
    register(mcp)
    return mcp


def main(transport='stdio', host='127.0.0.1', port=8790):
    mcp = create_server(host=host, port=port)
    mcp.run(transport=transport if transport in ('stdio', 'sse', 'streamable-http') else 'stdio')


if __name__ == '__main__':
    main()

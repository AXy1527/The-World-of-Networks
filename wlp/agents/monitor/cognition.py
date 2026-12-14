"""cognition.py —— 态势认知层的幂等初始化

为什么
------
语义层、情境资产、覆盖、证据、假设账本、本体候选、路线图对齐都是**批处理产物**：每天采集后由调度器重建。
仓库只带演示种子（335 条动态、8 条因果链），不带这些派生物；若不做一次初始化，全新克隆或 `wlp reset` 之后
「本体演化 / 态势认知」两级页面全是空的——看起来像功能没做，实际是没跑批。

做什么
------
`ensure(con)`：缺什么补什么，已有就跳过（按表计数判断，成本接近零）。按依赖顺序：
  1 监测种子（monitor_item 为空时导入老师报告的种子动态与因果链）
  2 语义层 + 情境资产（服务 Ask、分类、简报）
  3 覆盖 / 证据 / 本体候选（五类全谱提案）/ 路线图对齐
  4 因果假设账本（默认不调模型，用标题关键词生成可检索预测；有模型且要求时才调）

调用点：`Platform.reset()` 之后、`python -m wlp serve` 启动时。不写中枢，只写监测动态库（数据底座 monitor_*）。
"""
from __future__ import annotations


def _n(con, sql: str, args=()) -> int:
    try:
        return con.execute(sql, args).fetchone()[0] or 0
    except Exception:  # noqa: BLE001  表还没有时视为空
        return 0


def status(con) -> dict:
    return dict(items=_n(con, 'SELECT COUNT(*) FROM monitor_item'),
                semantic=_n(con, 'SELECT COUNT(*) FROM monitor_semantic_term'),
                assets=_n(con, 'SELECT COUNT(*) FROM monitor_asset'),
                coverage=_n(con, 'SELECT COUNT(*) FROM monitor_coverage'),
                claims=_n(con, 'SELECT COUNT(*) FROM monitor_claim'),
                proposals=_n(con, 'SELECT COUNT(*) FROM monitor_ontology_proposal'),
                hypotheses=_n(con, 'SELECT COUNT(*) FROM monitor_hypothesis'),
                alignment=_n(con, 'SELECT COUNT(*) FROM monitor_project_alignment'))


def ensure(con, llm=None, force: bool = False, log=None) -> dict:
    """缺什么补什么。force=True 时全部重建（每日调度器用）"""
    from wlp.agents.monitor import seed, semantic, assets, coverage, evidence, evolution, ontology_evolution, alignment, hypothesis
    say = log or (lambda m: None)
    done = {}
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_item'):
        done['seed'] = seed.import_all(con)
        say(f"监测种子：{done['seed']}")
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_semantic_term'):
        done['semantic'] = semantic.build(con)
        say('语义层已建')
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_asset'):
        done['assets'] = assets.build(con, embed=True)
        say(f"情境资产：{done['assets']}")
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_coverage'):
        done['coverage'] = coverage.build(con)
        say('覆盖已建')
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_claim'):
        done['evidence'] = evidence.build(con)
        say('证据与争议已建')
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_ontology_proposal'):
        done['terms'] = evolution.build(con)
        done['proposals'] = ontology_evolution.build(con)
        say(f"本体候选：{done['terms']} · 全谱提案 {done['proposals']}")
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_project_alignment'):
        done['alignment'] = alignment.build(con)
        say('路线图对齐已建')
    if force or not _n(con, 'SELECT COUNT(*) FROM monitor_hypothesis'):
        done['hypotheses'] = hypothesis.build(con, llm)
        done['checks'] = hypothesis.check(con, llm)
        say(f"假设账本：{done['hypotheses']}")
    con.commit()
    return dict(done=done, status=status(con))

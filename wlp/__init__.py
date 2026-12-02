"""wlp —— 网链世界平台（Wanglian World Platform）

按《网链世界模型设计》（2026-11-27）实现：内核为网链本体（对象 · 关系 · 函数 · 行动），外围为感知、分析、推演三类应用。
态势感知（zhilian-news-graph）与推演（industrial_agentic_rag_web）两个项目只作为**参考实现与导入数据源**：
本平台重写了它们的算法，运行时不加载它们的任何代码；数据经 `python -m wlp import` 一次性导入本平台的世界库（data/world.db）。
"""
__version__ = '0.1.0'

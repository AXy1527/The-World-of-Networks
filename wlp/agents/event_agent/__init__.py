"""event_agent —— 产业事件智能体（群体智能编排层）

读数据底座、按中枢模型理解事件、向中枢提交事件提案；过程性信息留在自己这里。

  terms / linker   订阅词与对象识别（文本 → 平台节点 / 企业）
  perceive         原库记录 → 信号 → 事件提案（split_proposal：进中枢的事件属性 + concerns / 留智能体的识别过程）
  extract          大模型事件抽取（必须附原文引用，引用对不上就丢弃）
  agent            EventAgent：propose / extract / history（原库事件即时识别）/ findings（监测发现）/ alert_rules（回送预警）

交给中枢：事件对象、concerns 关系、情景草稿（经中枢函数 event_to_scenario）、准入请求
留在这里：监测范围与语域词表、候选打分与命中词（ag_perception）、抽取草稿（模型缓存）、监测发现与预警（ag_finding）
"""

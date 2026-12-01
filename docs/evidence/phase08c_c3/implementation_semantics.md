# 实体与语义实现记录

| 文件 | 变更 |
| --- | --- |
| `query/entities.py` | 从 Olist ODS 使用固定、只读、有限大小的元数据查询加载类目字典，复用现有别名。用绑定参数核验用户指定的卖家。 |
| `query/language.py`、`api/{local_planner,context_patch,multistep}.py` | 共用现有语言原语与比较期间计算。本地规划业务范围保持原有行为。 |
| `agent/provenance.py`、`agent/workflow.py` | 结构化核验全部筛选、合计／分组及排序限制。短查询向模型提供已核验范围，多步计划中的 QUERY 在分派前验证。 |
| `evaluation/provider_pilot.py` | Prompt v4 让模型沿用已核验的各个查询槽，保留原供应商和传输设置。 |
| `tests/api/test_llm_mode.py`、`tests/agent/test_provenance.py` | 真实模式的离线传输测试与来源、字典单测。 |

核验失败后没有按题兜底、自动重试或偷偷改写计划。验证实体编码时加载的是仓库字典，SQL 查询仍使用原批准 ADS 视图与现有参数绑定。旧真实失败输出作为独立的故障注入回放保留。

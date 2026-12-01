# Phase 08-C 评测对比

2026 年 11 月 23 日。两次使用 `retailinsight-business-v0.1.0`、同一真实 Olist 快照、ODS 独立参考和 `business-scorer-v2`。Phase 08 只运行开发集。模型路径处于授权门禁。

| 评测 | 2C 本地 | 08-C 本地或 Mock | 08-C 真实模型 |
| --- | --- | --- | --- |
| Phase 08 90 例开发集 | 70 通过、16 失败、4 阻塞 | 70 通过、16 失败、4 阻塞 | not_run |
| Phase 08 106 个开发轮次 | 85 通过、17 失败、4 阻塞 | 85 通过、17 失败、4 阻塞 | not_run |
| 有可配对 SQL 结果的查询匹配 | 106/109 | 106/109 | not_run |
| 全部参考查询匹配 | 106/124 | 106/124 | not_run |
| Phase 07 冻结端到端 | Mock 30/30 | Mock 30/30 | not_run |
| Pilot 样本端到端 | 18/18 | 18/18 用例，22/22 轮 | not_run |
| Pilot 仅规划 | 未评分 | 未评分 | not_run |

90 条 Score 比较的变动清单为空，最终分数文件 SHA-256 与 2C 一致。Phase 07 单独报告，查询结果 47/47，贡献对账 3/3。18 条候选全部在本地模式通过，因此 Pilot 可观察模型行为差异与回退，样本的本地通过率已经没有上升空间。

| Pilot ID | 轮次 | local 端到端 | llm 仅规划 | llm 端到端 |
| --- | ---: | --- | --- | --- |
| BAS-01 | 1 | passed | not_run | not_run |
| BAS-02 | 1 | passed | not_run | not_run |
| BAS-03 | 1 | passed | not_run | not_run |
| FLT-02 | 1 | passed | not_run | not_run |
| RNK-01 | 1 | passed | not_run | not_run |
| GRP-01 | 1 | passed | not_run | not_run |
| CTX-02 | 2 | passed | not_run | not_run |
| CTX-07 | 4 | passed | not_run | not_run |
| CMP-02 | 1 | passed | not_run | not_run |
| CTR-01 | 1 | passed | not_run | not_run |
| CHT-01 | 1 | passed | not_run | not_run |
| EXP-04 | 1 | passed | not_run | not_run |
| KNO-02 | 1 | passed | not_run | not_run |
| CLR-02 | 1 | passed | not_run | not_run |
| CLR-07 | 1 | passed | not_run | not_run |
| UNS-01 | 1 | passed | not_run | not_run |
| UNS-07 | 1 | passed | not_run | not_run |
| EDG-03 | 1 | passed | not_run | not_run |

本地逐轮证据按 ID 在 `data/logs/phase08c/local-final/` 对齐。真实模型尚没有调用、耗时或失败节点可比较。真实规划只评分结构与决策，真实端到端另评分 SQL、分析和交付，两种分母分别记录。

- 源树 SHA-256 `1afa68a30fe14c738d1b066ddfd648af257c45bbfd166b0c262faf3b4146d36b`
- 本地 Score SHA-256 `74eb16c22e25664cb0eb5a40536b11582759374cebd282eeec3f739b4af2798c`
- 本地 Trace SHA-256 `a97ede29dc19110d5a08a007dce0cbafc8d05bdd17704e2d5b386134bc660f0a`
- ODS 参考 SHA-256 `f76a6d22d5c4888758b5c2c3798c9a8c14ab65fdea763ab1b427d4454fdb5cf4`
- Phase 07 冻结 JSONL SHA-256 `443e71d6b3afc1a3e63ce2459806f103a48f9ebed2e36975c1cd3bde889ab2c4`

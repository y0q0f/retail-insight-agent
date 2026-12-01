# C-3A 查询语义与字典审计

`docs/data_dictionary.md` 规定原始商品类目在 `ods.products`，通过 `ods.category_translation` 左关联到英文码。 `data/transformations.py` 将英文码写入 `dwd.fact_order_items.product_category`，缺失映射使用 `UNKNOWN`。真实只读查询确认 `cama_mesa_banho → bed_bath_table`、`telefonia → telephony`，翻译表没有 `phone_communication`。本地已有中文别名，真实规划路径此前未将该映射作为可核验依据。

FLT-02 冻结合同要求对 RJ 州两个类目合并去重，`filters` 限定成员，`dimensions=[]`。 `config/metrics/completed_order_count.yaml` 映射到 `count_distinct_order`，编译器固定对 `order_id` 去重。QueryPlan 已能表达合计与分组，实际 Trace 中的 SQL 使用了正确的 DISTINCT，但按模型要求增加了 GROUP BY。

在真实数仓的 DWD 明细用相同日期、州、状态、COUNT DISTINCT 进行四项只读核对：

| 第二个成员 | 聚合 | 实测 |
| --- | --- | --- |
| phone_communication | 合计 | 86 |
| phone_communication | 分组 | bed_bath_table 86 |
| telephony | 合计 | 96 |
| telephony | 分组 | bed_bath_table 86、telephony 10 |

冻结 ODS 参考合计为 96。当前样本中错误代码解释合计数值差 10；错误分组独立改变返回粒度。本样本的分组之和恰好等于总数，业务定义仍要求跨类目重新去重，不能依此推广。

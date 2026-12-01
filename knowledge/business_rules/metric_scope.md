---
title: 订单状态、下单时间与销售金额口径
metric_ids: [item_sales_amount, completed_order_count, item_sales_aov]
tables: [dwd.fact_order_items, ads.ads_sales_daily]
sources: [docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md, docs/data_dictionary.md]
---
核心销售指标过滤为已送达订单（`order_status = 'delivered'`）。商品销售额汇总商品行
`price`，不含运费 `freight_value`。时间按源数据下单时间
`order_purchase_timestamp` 解释，采用 `[start, end)` 左闭右开区间。整日 ADS 使用
`order_date`，同样包含起始日、排除结束日。

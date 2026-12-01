---
title: 缺失类目、订单粒度与零分母
metric_ids: [item_sales_amount, completed_order_count, item_sales_aov]
tables: [dwd.fact_order_items, ads.ads_sales_by_category]
sources: [docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md, docs/data_dictionary.md]
---
缺失源类目、无翻译或翻译为空的商品项归入 `UNKNOWN`，按类目分析时应保留此组。
已送达订单数按请求粒度去重 `order_id`。同一订单可能跨多个类目或卖家，不能把各组订单数
直接相加。客单价应使用同一范围的销售额和去重订单数重新计算，分母为零时返回 NULL。

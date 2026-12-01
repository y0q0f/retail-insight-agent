---
title: 商品明细与支付明细 JOIN 禁忌
metric_ids: [item_sales_amount]
tables: [ods.order_items, ods.orders, dwd.fact_order_items]
sources: [docs/project-plan/11_DATASET_AND_DATA_CONTRACT.md, docs/data_dictionary.md]
---
商品明细粒度为 `order_id + order_item_id`。订单到商品行和订单到支付明细均可能是一对多，
直接按订单号关联两套明细会放大金额。分析支付时须先聚合到订单粒度。当前商品销售数仓使用
订单、商品行及其维度，支付明细没有接入。

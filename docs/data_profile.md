# Olist 数仓质量报告

- 数据来源标记为 `olist`。
- DuckDB 大小为 25178112 字节。
- 构建耗时 0.707 秒。
- UNKNOWN 类目商品行数为 1627。

| 源文件 | 行数 | CSV 字节 | Parquet 字节 |
| --- | ---: | ---: | ---: |
| olist_orders_dataset.csv | 99441 | 17654914 | 4296200 |
| olist_order_items_dataset.csv | 112650 | 15438671 | 3368476 |
| olist_customers_dataset.csv | 99441 | 9033957 | 3687662 |
| olist_products_dataset.csv | 32951 | 2379446 | 630529 |
| olist_sellers_dataset.csv | 3095 | 174703 | 57447 |
| product_category_name_translation.csv | 71 | 2613 | 1973 |

## 分层数据量

| 对象 | 行数 |
| --- | ---: |
| `ods.orders` | 99441 |
| `ods.order_items` | 112650 |
| `ods.customers` | 99441 |
| `ods.products` | 32951 |
| `ods.sellers` | 3095 |
| `ods.category_translation` | 71 |
| `dwd.fact_order_items` | 112650 |
| `dws.sales_by_category` | 18792 |
| `dws.sales_by_seller` | 68019 |
| `dws.sales_by_state` | 10608 |
| `dws.sales_daily` | 612 |
| `ads.ads_sales_by_category` | 18792 |
| `ads.ads_sales_by_seller` | 68019 |
| `ads.ads_sales_by_state` | 10608 |
| `ads.ads_sales_daily` | 612 |

逐字段空值、解析失败、重复键和孤儿外键统计见数仓目录的 `data_profile.json`。

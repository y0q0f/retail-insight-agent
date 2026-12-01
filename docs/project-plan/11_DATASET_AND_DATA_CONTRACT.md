# 11｜数据集准备与数据契约

## 数据来源与准备

使用公开的 [Olist Brazilian E-Commerce
数据集（Kaggle）](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce)。由用户手动下载并放入
`data/raw/olist/`；不要把 Kaggle 账号、密码或下载凭证交给 Codex。

第一版必需文件：

``` text
data/raw/olist/
├── olist_orders_dataset.csv
├── olist_order_items_dataset.csv
├── olist_customers_dataset.csv
├── olist_products_dataset.csv
├── olist_sellers_dataset.csv
└── product_category_name_translation.csv
```

支付、评论和地理位置文件先不纳入核心销售额口径。实际压缩包文件名若不同，记录映射，不要静默读取错误文件。

## 数据量必须实测

不要预先写死订单量、明细量或文件大小。构建脚本输出每个 CSV
的文件大小和行数、各数仓层行数、构建耗时、DuckDB/Parquet
大小、重复主键、空值、孤儿外键和时间解析失败数。写入
`docs/data_profile.md` 和 JSON 报告。没有真实文件时不生成虚假统计。

## 表粒度与关联

  ----------------------------------------------------------------------------------------------------------------------------------------------
  表                                  粒度                    关键字段
  ----------------------------------- ----------------------- ----------------------------------------------------------------------------------
  orders                              一行一个订单            `order_id`、`customer_id`、`order_purchase_timestamp`、`order_status`

  order_items                         一行一个订单商品项      `order_id`、`order_item_id`、`product_id`、`seller_id`、`price`、`freight_value`

  customers                           一行一个订单客户记录    `customer_id`、`customer_unique_id`、`customer_state`

  products                            一行一个商品            `product_id`、`product_category_name`

  sellers                             一行一个卖家            `seller_id`、`seller_state`

  product_category_name_translation   一行一个源类目          `product_category_name`、翻译类目
  ----------------------------------------------------------------------------------------------------------------------------------------------

`orders` 与 `order_items` 是一对多；`customer_id` 关联
customers；`product_id`、`seller_id` 分别关联
products、sellers。`customer_id`
是订单级客户记录标识，`customer_unique_id`
用于跨订单识别同一客户，不能混淆。

## 核心指标口径

-   `item_sales_amount`：`order_status='delivered'` 的商品明细
    `SUM(price)`；不含运费；按 `order_purchase_timestamp`
    统计；币种语境为 BRL。
-   `completed_order_count`：同一订单状态和时间口径下
    `COUNT(DISTINCT order_id)`。
-   `item_sales_aov`：商品销售额 / 已送达订单数；分母为 0 时返回 null。
-   `completed_customer_count`（已送达去重买家数）：在同一订单状态和下单时间口径下，对有商品行的订单按 `customer_unique_id` 去重。支持按买家州汇总或筛选，可按已支持的方式分年或分月。每组独立去重，同一买家可出现于不同州或期间，不能直接加总。Olist 未提供注册账户总量，当前不支持对该指标做加法贡献拆解。
-   时间过滤统一左闭右开 `[start, end)`。
-   维度：`customer_state`、`product_category`、`seller_id`。缺失类目映射为
    `UNKNOWN` 并记录数量。

这些是本项目自行定义的分析口径，不等同于支付 GMV、净收入、利润或 Olist
官方财务指标。

## JOIN 风险

不要把 `order_items` 与 `order_payments` 明细直接按 `order_id` JOIN
后汇总商品金额。两侧都可能一单多行，造成金额重复。第一版销售额只使用
orders、order_items、customers、products、sellers；若未来需要支付分析，先把
payments 聚合到订单粒度再关联。

## Git 规则

原始 CSV、Parquet、DuckDB、Chroma 索引、SQLite
状态库、日志和模型缓存不提交 Git。仓库只保留数据下载说明、ETL
代码、字段字典、质量规则和经过检查的脱敏统计。

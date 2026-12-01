# Phase 01 数据字典

Raw 层保留原始 Olist CSV。必需文件与来源见[数据契约](project-plan/11_DATASET_AND_DATA_CONTRACT.md)。ODS 将本阶段使用的字段加载到 DuckDB 的 `ods` schema，并将同样的数据写到数仓输出目录的 `ods/*.parquet`。

## ODS 粒度与主要字段

| 表 | 粒度与逻辑主键 | 规范化字段 |
| --- | --- | --- |
| `ods.orders` | 一行一个订单，`order_id` | `customer_id`、`order_status`、`order_purchase_timestamp` |
| `ods.order_items` | 一行一个订单商品项，`order_id + order_item_id` | `product_id`、`seller_id`、`price`、`freight_value` |
| `ods.customers` | 一行一个订单级客户记录，`customer_id` | `customer_unique_id` 用于跨订单识别客户，`customer_state` 为买家州 |
| `ods.products` | 一行一个商品，`product_id` | `product_category_name` 为源类目 |
| `ods.sellers` | 一行一个卖家，`seller_id` | `seller_state` 为卖家州 |
| `ods.category_translation` | 一行一个源类目，`product_category_name` | `product_category_name_english` 为英文类目 |

ID 与分类保留为字符串，去除两侧空白，空字符串转换为 SQL NULL。商品序号为 INTEGER。金额是以 BRL 为单位的 DECIMAL(18,2)，无效值或超过两位小数的输入会报错。下单时间解析为无时区 TIMESTAMP，按源数据日期解释。

## DWD 关联与粒度

`dwd.fact_order_items` 的粒度为 `order_id + order_item_id`，保留各订单状态的商品行。下列箭头按左表到右表解释。

| 关联 | 基数与关联键 |
| --- | --- |
| order_items → orders | 多对一，`order_id` |
| orders → customers | 多对一，`customer_id` |
| order_items → products | 多对一，`product_id` |
| order_items → sellers | 多对一，`seller_id` |
| products → category_translation | 多对零或一，`product_category_name`，左关联 |

`order_date` 取下单日期。缺失源类目、翻译行或翻译值统一归入 `UNKNOWN`，并保留原始类目字段。缺失买家州使用 `UNKNOWN`。核心关联遇到重复键或孤儿外键时构建失败。支付明细不参与销售额计算。

## DWS 和 ADS

| DWS 日汇总表 | ADS 视图 | 粒度 |
| --- | --- | --- |
| `dws.sales_daily` | `ads.ads_sales_daily` | 日 |
| `dws.sales_by_state` | `ads.ads_sales_by_state` | 日、买家州 |
| `dws.sales_by_category` | `ads.ads_sales_by_category` | 日、英文商品类目 |
| `dws.sales_by_seller` | `ads.ads_sales_by_seller` | 日、卖家 |

`item_sales_amount` 汇总状态为 `delivered` 的商品行 `price`，排除运费。按日期查询使用 `order_date >= start AND order_date < end`。视图仅包含有销售商品行的日期或维度组合。订单数和 AOV 的业务定义见数据契约。订单数需要在请求粒度按 `order_id` 去重。跨类目和卖家的订单数无法直接求和，AOV 应由同一范围的销售额和去重订单数重算。

## 构建与质量报告

构建先在临时目录写入产物并校验，再串行发布。同一输出目录下，构建校验失败会保留上一版数仓。发布将已检查点的数据库文件放在最后原子替换，发布异常时回滚此前替换的辅助产物。数据库、Parquet 和报告分开存放，强制终止进程可能打断多个文件的发布，重新运行构建可生成一致版本。

`data_profile.json` 记录各源文件行数和大小、Parquet 与数据库大小、分层行数、构建耗时、重复键、空值、类型解析失败、孤儿外键、UNKNOWN 类目行数和销售额。CLI 遇到质量失败时报告问题类型及计数，并返回非零退出码。合成报告使用 `synthetic_fixture` 数据来源标记。

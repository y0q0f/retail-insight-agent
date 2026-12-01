SELECT SUM(price) / NULLIF(COUNT(DISTINCT order_id), 0) AS item_sales_aov
FROM dwd.fact_order_items
WHERE order_status = 'delivered'
  AND order_purchase_timestamp >= TIMESTAMP '2018-07-01 00:00:00'
  AND order_purchase_timestamp < TIMESTAMP '2018-08-01 00:00:00';

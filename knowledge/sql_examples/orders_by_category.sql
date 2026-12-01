SELECT product_category, COUNT(DISTINCT order_id) AS completed_order_count
FROM dwd.fact_order_items
WHERE order_status = 'delivered'
  AND order_purchase_timestamp >= TIMESTAMP '2018-07-01 00:00:00'
  AND order_purchase_timestamp < TIMESTAMP '2018-08-01 00:00:00'
GROUP BY product_category
ORDER BY product_category;

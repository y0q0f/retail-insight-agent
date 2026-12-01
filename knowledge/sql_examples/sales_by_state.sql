SELECT customer_state, SUM(item_sales_amount) AS item_sales_amount
FROM ads.ads_sales_by_state
WHERE order_date >= DATE '2018-07-01' AND order_date < DATE '2018-08-01'
GROUP BY customer_state
ORDER BY item_sales_amount DESC, customer_state
LIMIT 5;

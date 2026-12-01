from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path

from ..query.views import VIEW
from ..semantic.schema_extractor import open_catalog


def _next_month(day: date) -> date:
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _month_bounds(month_str: str) -> tuple[date, date]:
    year, month = (int(part) for part in month_str.split("-"))
    start = date(year, month, 1)
    return start, _next_month(start)


def _month_label(month_str: str) -> str:
    year, month = (int(part) for part in month_str.split("-"))
    return f"{year}年{month}月"


def _pct_change(current: Decimal, baseline: Decimal) -> float | None:
    if not baseline:
        return None
    return float((current - baseline) / baseline)


def _period_kpis(connection, start: date, end: date) -> dict:
    delivered = connection.execute(
        f"""
        SELECT
            COALESCE(SUM(price), 0),
            COUNT(DISTINCT order_id),
            COALESCE(SUM(freight_value), 0),
            COUNT(*)
        FROM {VIEW}
        WHERE order_status = 'delivered'
          AND order_purchase_timestamp >= CAST(? AS DATE)
          AND order_purchase_timestamp < CAST(? AS DATE)
        """,
        [start, end],
    ).fetchone()
    canceled = connection.execute(
        f"""
        SELECT COUNT(DISTINCT order_id)
        FROM {VIEW}
        WHERE order_status = 'canceled'
          AND order_purchase_timestamp >= CAST(? AS DATE)
          AND order_purchase_timestamp < CAST(? AS DATE)
        """,
        [start, end],
    ).fetchone()[0]
    sales = Decimal(str(delivered[0] or 0))
    orders = int(delivered[1] or 0)
    freight = Decimal(str(delivered[2] or 0))
    items = int(delivered[3] or 0)
    aov = sales / orders if orders else Decimal(0)
    gmv = sales + freight
    freight_ratio = freight / gmv if gmv else Decimal(0)
    return {
        "sales": sales,
        "orders": orders,
        "freight": freight,
        "items": items,
        "aov": aov,
        "freight_ratio": freight_ratio,
        "canceled": int(canceled or 0),
    }


def _category_movers(connection, base_start: date, base_end: date, curr_start: date, curr_end: date):
    rows = connection.execute(
        f"""
        WITH base AS (
            SELECT product_category, SUM(price) AS val
            FROM {VIEW}
            WHERE order_status = 'delivered'
              AND order_purchase_timestamp >= CAST(? AS DATE)
              AND order_purchase_timestamp < CAST(? AS DATE)
            GROUP BY product_category
        ),
        curr AS (
            SELECT product_category, SUM(price) AS val
            FROM {VIEW}
            WHERE order_status = 'delivered'
              AND order_purchase_timestamp >= CAST(? AS DATE)
              AND order_purchase_timestamp < CAST(? AS DATE)
            GROUP BY product_category
        )
        SELECT
            COALESCE(curr.product_category, base.product_category) AS cat,
            COALESCE(curr.val, 0) - COALESCE(base.val, 0) AS delta,
            COALESCE(curr.val, 0) AS curr_val,
            COALESCE(base.val, 0) AS base_val
        FROM curr
        FULL OUTER JOIN base USING (product_category)
        ORDER BY delta ASC, cat ASC
        """,
        [base_start, base_end, curr_start, curr_end],
    ).fetchall()
    if not rows:
        return None, None
    drop = rows[0] if rows[0][1] < 0 else None
    gain_row = max(rows, key=lambda r: (r[1], r[0]))
    gain = gain_row if gain_row[1] > 0 else None
    return drop, gain


def build_dashboard(database: Path) -> dict:
    """Compute a read-only retail executive cockpit snapshot from ADS view."""
    with closing(open_catalog(database)) as connection:
        coverage = connection.execute(
            f"""
            SELECT
                CAST(MIN(order_purchase_timestamp) AS DATE),
                CAST(MAX(order_purchase_timestamp) AS DATE),
                COALESCE(SUM(price), 0),
                COUNT(DISTINCT order_id)
            FROM {VIEW}
            WHERE order_status = 'delivered'
            """
        ).fetchone()
        months = [
            row[0]
            for row in connection.execute(
                f"""
                SELECT STRFTIME(DATE_TRUNC('MONTH', order_purchase_timestamp), '%Y-%m') AS m,
                       MAX(CAST(order_purchase_timestamp AS DATE)) AS max_d
                FROM {VIEW}
                WHERE order_status = 'delivered'
                GROUP BY 1
                HAVING COUNT(DISTINCT order_id) >= 1
                ORDER BY 1
                """
            ).fetchall()
        ]
        if not months:
            return {"status": "empty"}

        # Check if the trailing month is partial (< 28 days of month elapsed)
        last_max = connection.execute(
            f"""
            SELECT MAX(EXTRACT(DAY FROM order_purchase_timestamp))
            FROM {VIEW}
            WHERE order_status = 'delivered'
              AND STRFTIME(DATE_TRUNC('MONTH', order_purchase_timestamp), '%Y-%m') = ?
            """,
            [months[-1]],
        ).fetchone()[0]
        if len(months) >= 3 and last_max is not None and int(last_max) < 28:
            curr_month, base_month = months[-2], months[-3]
        elif len(months) >= 2:
            curr_month, base_month = months[-1], months[-2]
        else:
            curr_month, base_month = months[-1], None

        curr_start, curr_end = _month_bounds(curr_month)
        curr_kpi = _period_kpis(connection, curr_start, curr_end)
        if base_month:
            base_start, base_end = _month_bounds(base_month)
            base_kpi = _period_kpis(connection, base_start, base_end)
        else:
            base_start = base_end = base_kpi = None

        trend_rows = connection.execute(
            f"""
            SELECT
                STRFTIME(DATE_TRUNC('MONTH', order_purchase_timestamp), '%Y-%m') AS m,
                ROUND(COALESCE(SUM(price), 0), 2) AS sales,
                COUNT(DISTINCT order_id) AS orders
            FROM {VIEW}
            WHERE order_status = 'delivered'
            GROUP BY 1
            ORDER BY 1 DESC
            LIMIT 12
            """
        ).fetchall()
        trend_rows.reverse()

        top_state = connection.execute(
            f"""
            SELECT customer_state, ROUND(SUM(price), 2) AS sales
            FROM {VIEW}
            WHERE order_status = 'delivered'
              AND order_purchase_timestamp >= CAST(? AS DATE)
              AND order_purchase_timestamp < CAST(? AS DATE)
            GROUP BY customer_state
            ORDER BY sales DESC, customer_state ASC
            LIMIT 1
            """,
            [curr_start, curr_end],
        ).fetchone()

        top_freight_state = connection.execute(
            f"""
            SELECT customer_state,
                   SUM(freight_value) / NULLIF(SUM(price + freight_value), 0) AS ratio
            FROM {VIEW}
            WHERE order_status = 'delivered'
              AND order_purchase_timestamp >= CAST(? AS DATE)
              AND order_purchase_timestamp < CAST(? AS DATE)
            GROUP BY customer_state
            HAVING SUM(price) > 0
            ORDER BY ratio DESC, customer_state ASC
            LIMIT 1
            """,
            [curr_start, curr_end],
        ).fetchone()

        drop, gain = (
            _category_movers(connection, base_start, base_end, curr_start, curr_end)
            if base_start and base_end
            else (None, None)
        )

    curr_label = _month_label(curr_month)
    base_label = _month_label(base_month) if base_month else None

    kpis = [
        {
            "key": "sales",
            "label": f"{curr_label}销售额",
            "value": f"{curr_kpi['sales']:,.2f}",
            "unit": "BRL",
            "delta": f"{curr_kpi['sales'] - base_kpi['sales']:+,.2f}" if base_kpi else None,
            "rate": _pct_change(curr_kpi["sales"], base_kpi["sales"]) if base_kpi else None,
        },
        {
            "key": "orders",
            "label": "已送达订单数",
            "value": f"{curr_kpi['orders']:,}",
            "unit": "单",
            "delta": f"{curr_kpi['orders'] - base_kpi['orders']:+,}" if base_kpi else None,
            "rate": _pct_change(Decimal(curr_kpi["orders"]), Decimal(base_kpi["orders"])) if base_kpi else None,
        },
        {
            "key": "aov",
            "label": "客单价 (AOV)",
            "value": f"{curr_kpi['aov']:,.2f}",
            "unit": "BRL/单",
            "delta": f"{curr_kpi['aov'] - base_kpi['aov']:+,.2f}" if base_kpi else None,
            "rate": _pct_change(curr_kpi["aov"], base_kpi["aov"]) if base_kpi else None,
        },
        {
            "key": "freight_ratio",
            "label": "物流运费占比",
            "value": f"{curr_kpi['freight_ratio']:.2%}",
            "unit": f"均 {curr_kpi['freight'] / curr_kpi['orders']:,.2f} BRL" if curr_kpi["orders"] else "ratio",
            "delta": (
                f"{(curr_kpi['freight_ratio'] - base_kpi['freight_ratio']) * 100:+.2f}pp"
                if base_kpi
                else None
            ),
            "rate": (
                float(curr_kpi["freight_ratio"] - base_kpi["freight_ratio"])
                if base_kpi
                else None
            ),
        },
    ]

    alerts = []
    if drop and base_label:
        cat, delta_val, curr_v, _ = drop
        alerts.append(
            {
                "kind": "drop",
                "tag": "下滑预警",
                "title": f"{cat}",
                "metric": f"{Decimal(str(delta_val)):+,.2f} BRL",
                "detail": f"较{base_label}下滑，当期销售额 {Decimal(str(curr_v)):,.2f} BRL",
                "prompt": f"对比 {base_label} 和 {curr_label} {cat}类目的商品销售额，按买家州拆解变化贡献",
                "action_label": "归因分析",
            }
        )
    if gain and base_label:
        cat, delta_val, curr_v, _ = gain
        alerts.append(
            {
                "kind": "gain",
                "tag": "增长引擎",
                "title": f"{cat}",
                "metric": f"{Decimal(str(delta_val)):+,.2f} BRL",
                "detail": f"较{base_label}增长，当期销售额 {Decimal(str(curr_v)):,.2f} BRL",
                "prompt": f"对比 {base_label} 和 {curr_label} {cat}类目的商品销售额，按买家州拆解增长贡献",
                "action_label": "查看贡献",
            }
        )
    if top_freight_state:
        st_code, ratio_val = top_freight_state
        alerts.append(
            {
                "kind": "logistics",
                "tag": "物流监控",
                "title": f"{st_code} 州运费占比最高",
                "metric": f"{Decimal(str(ratio_val or 0)):.2%}",
                "detail": f"{curr_label}取消订单 {curr_kpi['canceled']:,} 单 · 主力州 {top_state[0] if top_state else '—'}",
                "prompt": f"查询 {curr_label} 各买家州的运费占比，按运费占比降序看前 10 个州",
                "action_label": "排查运费",
            }
        )

    return {
        "status": "ready",
        "period_label": curr_label,
        "baseline_label": base_label,
        "coverage": {
            "start": coverage[0].isoformat() if coverage[0] else None,
            "end": coverage[1].isoformat() if coverage[1] else None,
            "total_sales": f"{Decimal(str(coverage[2] or 0)):,.2f}",
            "total_orders": f"{int(coverage[3] or 0):,}",
        },
        "kpis": kpis,
        "trend": {
            "months": [row[0] for row in trend_rows],
            "sales": [float(row[1]) for row in trend_rows],
            "orders": [int(row[2]) for row in trend_rows],
        },
        "alerts": alerts,
    }

from decimal import Decimal

from .models import DataView, Evidence, Table

COUNT_UNITS = {"orders": "单", "customers": "人", "items": "件"}


def _format_scalar(value, unit: str) -> str:
    if unit == "ratio":
        return f"{Decimal(str(value)):.2%}"
    if unit in COUNT_UNITS:
        return f"{int(Decimal(str(value))):,} {COUNT_UNITS[unit]}"
    return f"{Decimal(str(value)):,.2f} {unit}"


def query_view(data: dict) -> DataView:
    metric = data["metric_id"]
    unit = data["unit"]
    rows = data["rows"]
    definition = data["definition"]
    dimensions = data["dimensions"]
    if data["status"] == "empty":
        summary = "查询条件内没有匹配数据。"
    elif not dimensions and len(rows) == 1:
        summary = (
            f"已送达去重买家数为 {int(rows[0][-1]):,} 人。"
            if unit == "customers"
            else f"{metric} 为 {_format_scalar(rows[0][-1], unit)}。"
            if unit == "ratio" and rows[0][-1] is not None
            else f"{metric} 为 {_format_scalar(rows[0][-1], unit)}。"
            if unit in COUNT_UNITS and metric != "completed_order_count" and rows[0][-1] is not None
            else f"{metric} 为 {rows[0][-1]} {unit}。"
        )
    elif dimensions in (["order_year"], ["order_month"]) and 0 < len(rows) <= 12:
        suffix = f" {COUNT_UNITS.get(unit, unit)}"
        precision = 0 if unit in COUNT_UNITS else 2
        summary = (
            f"查询返回 {len(rows)} 行。 "
            + "、".join(
                f"{row[0]}：{_format_scalar(row[-1], unit)}"
                if unit == "ratio"
                else f"{row[0]}：{Decimal(row[-1]):,.{precision}f}{suffix}"
                for row in rows
                if row[-1] is not None
            )
            + "。"
        )
    else:
        unit_text = "%" if unit == "ratio" else COUNT_UNITS.get(unit, unit)
        summary = f"查询返回 {len(rows)} 行，单位为 {unit_text}。"
    if unit == "customers" and rows and data["status"] != "empty":
        summary += "按已送达订单中的买家去重，分组人数不可直接相加。"
    if rows and (top_n := data.get("share_top_n")):
        values = [Decimal(str(row[-1])) for row in rows]
        total = sum(values)
        if total:
            subtotal = sum(values[:top_n])
            names = "、".join(str(row[0]) for row in rows[:top_n])
            summary = (
                f"销售额前 {min(top_n, len(rows))} 位是 {names}，"
                f"合计 {subtotal:,.2f} {unit}，占本查询范围销售额 "
                f"{total:,.2f} {unit} 的 {subtotal / total:.2%}。"
            )
    query = {
        "sql": data["executed_sql"],
        "source_views": data["source_views"],
        "snapshot_id": data["snapshot_id"],
        "elapsed_ms": data["elapsed_ms"],
        "row_count": data["row_count"],
        "parameters": data["parameters"],
        "time_range": data["time_range"],
        "dimensions": dimensions,
        "status": data["status"],
    }
    if data.get("min_metric_exclusive") is not None:
        query["min_metric_exclusive"] = data["min_metric_exclusive"]
    return DataView(
        title=metric,
        summary=summary,
        table=Table(columns=data["columns"], rows=rows),
        numeric_columns=[metric],
        evidence=Evidence(
            metric_id=metric,
            definition=definition,
            unit=unit,
            time_ranges=[data["time_range"]],
            filters=data["filters"],
            default_filters=data["default_filters"],
            queries=[query],
        ),
    )


def analysis_view(data: dict) -> DataView:
    metric, request, groups = data["metric"], data["request"], data["groups"]
    fields = ["baseline", "current", "delta", "contribution_rate"]
    headline = {
        field: data[field] for field in ("baseline", "current", "delta", "growth_rate")
    }
    drivers = []
    for field, label in (
        ("largest_increase", "最大正向变化"),
        ("largest_decrease", "最大负向变化"),
    ):
        if group := data.get(field):
            delta = Decimal(str(group["delta"]))
            if delta > 0 if field == "largest_increase" else delta < 0:
                drivers.append(
                    f"{label}为 {group['member']}（{delta:+,.2f} {metric['unit']}）"
                )
    if groups:
        columns = ["member", *fields]
        rows = [[group[field] for field in columns] for group in groups]
        numeric = fields
    else:
        columns = ["period", "value"]
        rows = [[period, headline[period]] for period in ("baseline", "current")]
        numeric = ["value"]
    return DataView(
        title=metric["display_name"],
        summary=data["summary"] + (f" {'；'.join(drivers)}。" if drivers else ""),
        table=Table(columns=columns, rows=rows),
        numeric_columns=numeric,
        headline=headline,
        evidence=Evidence(
            metric_id=metric["metric_id"],
            definition=metric["definition"],
            unit=metric["unit"],
            time_ranges=[request["baseline_time_range"], request["current_time_range"]],
            filters=request["filters"],
            default_filters=metric["default_filters"],
            queries=data["evidence"],
            reconciliation=data["reconciliation"],
            contribution_status=data["contribution_status"],
            contribution_reason=data["contribution_reason"],
            aligned_groups=data["aligned_group_count"],
            displayed_groups=len(groups),
        ),
    )

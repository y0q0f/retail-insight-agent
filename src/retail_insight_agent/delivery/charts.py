from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from .models import Chart, DataView, DeliveryIssue

MAX_POINTS = 100


def create_chart(
    data: DataView,
    *,
    kind: Literal["bar", "line", "horizontal_bar", "pie"] = "bar",
    x_field: str | None = None,
    y_field: str | None = None,
) -> Chart:
    columns = data.table.columns
    x_field = x_field or next(
        (name for name in columns if name not in data.numeric_columns), ""
    )
    y_field = y_field or (
        "delta"
        if "delta" in data.numeric_columns
        else next(iter(data.numeric_columns), "")
    )
    unit = "ratio" if y_field == "contribution_rate" else data.evidence.unit
    chart = {
        "kind": kind,
        "title": data.title,
        "unit": unit,
        "x_field": x_field,
        "y_field": y_field,
    }
    if not data.table.rows or not x_field or not y_field:
        return Chart(status="empty", reason="当前结果适合以表格查看。", **chart)
    if (
        x_field not in columns
        or x_field in data.numeric_columns
        or y_field not in data.numeric_columns
        or y_field not in columns
    ):
        raise DeliveryIssue(
            "invalid_chart_field", "图表字段必须来自结果的维度列和数值列。"
        )
    if len(data.table.rows) > MAX_POINTS:
        return Chart(
            status="empty", reason="类别数量超出图表上限，请查看表格。", **chart
        )
    x_index, y_index = columns.index(x_field), columns.index(y_field)
    points = []
    for row in data.table.rows:
        label, value = row[x_index], row[y_index]
        if not isinstance(label, str):
            return Chart(status="empty", reason="横轴字段不是可绘制的文本。", **chart)
        try:
            number = Decimal(str(value)) if value is not None else None
            if number is not None and (
                not number.is_finite() or abs(number) > Decimal("1e100")
            ):
                raise InvalidOperation
            sortable = date.fromisoformat(label) if kind == "line" else label
        except (InvalidOperation, ValueError):
            return Chart(
                status="empty",
                reason="折线图需要有效日期，数值须在可绘制范围内。",
                **chart,
            )
        points.append((sortable, label, number))
    if len({point[0] for point in points}) != len(points) or all(
        point[2] is None for point in points
    ):
        return Chart(status="empty", reason="横轴存在重复成员或数值为空。", **chart)
    if kind == "line":
        points.sort(key=lambda point: point[0])
    if kind == "pie" and (
        any(point[2] is None or point[2] < 0 for point in points)
        or not any(point[2] for point in points)
    ):
        return Chart(
            status="empty", reason="占比图需要非负且总计大于零的数值。", **chart
        )
    return Chart(
        status="success",
        x=[label for _, label, _ in points],
        y=[float(number) if number is not None else None for _, _, number in points],
        values=[str(number) if number is not None else None for _, _, number in points],
        **chart,
    )

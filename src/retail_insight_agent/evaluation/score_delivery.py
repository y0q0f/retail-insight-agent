"""Read produced artifacts and compare their tables to independent reference rows."""

import re
from io import BytesIO
from zipfile import BadZipFile

from openpyxl import load_workbook
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from ..delivery.models import DeliveryIssue


def _reference_table(expected):
    if expected.analysis:
        values = expected.analysis.values
        if values["groups"]:
            columns = ["member", "baseline", "current", "delta", "contribution_rate"]
            rows = [[group[field] for field in columns] for group in values["groups"]]
        else:
            columns = ["period", "value"]
            rows = [[key, values[key]] for key in ("baseline", "current")]
        return columns, rows, columns[1:], expected.analysis.tolerance
    ref = expected.queries[-1].reference
    return ref.columns, ref.rows, ref.numeric_columns, ref.tolerance


def _excel(content, columns, rows, numeric, tolerance, rows_match):
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        header, *actual_rows = [list(row) for row in workbook["结果"].values]
        return header == columns and rows_match(
            rows, actual_rows, columns, numeric, tolerance
        )
    finally:
        workbook.close()


def _pdf(content, columns, rows, numeric, tolerance, rows_match):
    # The PDF renderer writes text in cell order, including wrapped final cells.
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages)
    body = text.partition("分析结果\n")[2].partition("指标口径与查询证据")[0]
    header = "\n".join(columns) + "\n"
    if not body.startswith(header):
        return False
    # Remove page footers and repeated headers before splitting on the row labels.
    body = body.removeprefix(header)
    body = re.sub(r"(?m)^RetailInsight\n\d+\n", "", body).replace(header, "")
    lines = [line for line in body.splitlines() if line.strip()]
    if not rows:
        return not lines
    if not rows[0] or columns[0] in numeric:
        return False
    starts = [i for i, line in enumerate(lines) if line in {row[0] for row in rows}]
    if not starts or starts[0] != 0 or len(starts) != len(rows):
        return False
    actual_rows = []
    for start, stop in zip(starts, [*starts[1:], len(lines)], strict=True):
        row = lines[start:stop]
        if len(row) < len(columns) - 1:
            return False
        value = "".join(row[len(columns) - 1 :]) or None
        actual_rows.append([*row[: len(columns) - 1], value])
    return rows_match(rows, actual_rows, columns, numeric, tolerance)


def check_delivery(expected, actual, read_artifact, number_matches, rows_match):
    checks = {}
    if not expected.chart and not expected.reports:
        return checks
    columns, rows, numeric, tolerance = _reference_table(expected)
    if spec := expected.chart:
        result = actual.result(spec.step)
        x, y = columns.index(spec.x_field), columns.index(spec.y_field)
        # Line charts use ascending date labels regardless of the source table order.
        points = sorted(rows, key=lambda row: row[x]) if spec.kind == "line" else rows
        checks["chart.content"] = (
            result.get("status") == "success"
            and all(
                result.get(key) == getattr(spec, key)
                for key in ("kind", "x_field", "y_field")
            )
            and result.get("x") == [row[x] for row in points]
            and all(
                isinstance(series := result.get(key), list)
                and len(series) == len(points)
                and all(
                    number_matches(row[y], value, tolerance)
                    for row, value in zip(points, series, strict=True)
                )
                for key in ("values", "y")
            )
        )
    for spec in expected.reports:
        passed = False
        result = actual.result(spec.step)
        artifact = result.get("artifact", {})
        try:
            if (
                read_artifact
                and result.get("status") == "success"
                and artifact.get("format") == spec.format
            ):
                _, content, _ = read_artifact(
                    actual.response.session_id, artifact["artifact_id"]
                )
                check = _excel if spec.format == "xlsx" else _pdf
                passed = check(content, columns, rows, numeric, tolerance, rows_match)
        except (DeliveryIssue, BadZipFile, PdfReadError, KeyError, ValueError, OSError):
            passed = False
        checks[f"{spec.step}.content"] = passed
    return checks


def artifact_table_matches(
    format, content, columns, rows, numeric, tolerance, rows_match
):
    """Check a downloaded report against independent reference rows."""
    check = {"xlsx": _excel, "pdf": _pdf}[format]
    try:
        return check(content, columns, rows, numeric, tolerance, rows_match)
    except (BadZipFile, PdfReadError, KeyError, ValueError, OSError):
        return False

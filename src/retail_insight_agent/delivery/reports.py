import json
import os
from collections.abc import Mapping, Sequence
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from math import ceil
from pathlib import Path
from unicodedata import east_asian_width
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

from .models import Chart, DataView, ReportDocument

INK = "16304A"
ACCENT = "E8F5F1"
FONT = "RetailInsight-CJK"
DEFAULT_FONTS = (
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    Path("/usr/local/share/fonts/NotoSansSC-Regular.ttf"),
    Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
)


@lru_cache(maxsize=1)
def _register_font() -> None:
    configured = os.environ.get("RETAIL_PDF_FONT")
    paths = (Path(configured),) if configured else DEFAULT_FONTS
    for path in paths:
        if path.is_file():
            pdfmetrics.registerFont(TTFont(FONT, str(path)))
            return
    raise ValueError("No embeddable Chinese font available")


def _evidence(data: DataView):
    evidence = data.evidence
    yield "指标", f"{evidence.metric_id} ({evidence.unit})"
    yield "口径", evidence.definition
    yield "日期区间 [start, end)", json.dumps(evidence.time_ranges, ensure_ascii=False)
    yield "筛选", json.dumps(evidence.filters, ensure_ascii=False)
    yield "默认筛选", json.dumps(evidence.default_filters, ensure_ascii=False)
    if evidence.contribution_status:
        yield "贡献状态", evidence.contribution_status
    if evidence.contribution_reason:
        yield "说明", evidence.contribution_reason
    if evidence.reconciliation is not None:
        yield "对账", json.dumps(evidence.reconciliation, ensure_ascii=False)
    if evidence.aligned_groups:
        yield "展示覆盖", f"{evidence.displayed_groups} / {evidence.aligned_groups}"
    for index, query in enumerate(evidence.queries, 1):
        views = ", ".join(query["source_views"])
        yield (
            f"查询 {index} · 来源",
            f"{views} / {query['snapshot_id']} / {query['row_count']} rows / {query['elapsed_ms']} ms",
        )
        yield f"查询 {index} · SQL", query["sql"]
        yield (
            f"查询 {index} · 参数",
            json.dumps(query["parameters"], ensure_ascii=False),
        )


def _excel_value(value, numeric):
    if numeric and isinstance(value, str):
        number = Decimal(value)
        if len(number.as_tuple().digits) <= 15:
            return number
    return value


def _put(sheet, values):
    for index, value in enumerate(values, 1):
        cell = sheet.cell(sheet.max_row, index, value)
        if isinstance(value, str):
            cell.data_type = "s"


def _row(sheet, values):
    sheet.append([None])
    _put(sheet, values)


def _style_sheet(sheet, widths):
    sheet.freeze_panes = "A2"
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor=INK)
        cell.font = Font(bold=True, color="FFFFFF")
    for cells in sheet.iter_rows(min_row=2):
        lines = 1
        for cell, width in zip(cells, widths, strict=False):
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if cell.row % 2 == 0:
                cell.fill = PatternFill("solid", fgColor=ACCENT)
            if isinstance(cell.value, str):
                lines = max(
                    lines,
                    sum(
                        max(
                            1,
                            ceil(
                                sum(
                                    2 if east_asian_width(char) in {"W", "F"} else 1
                                    for char in chunk
                                )
                                / (width - 2)
                            ),
                        )
                        for chunk in cell.value.splitlines()
                    ),
                )
        if lines > 1:
            dimension = sheet.row_dimensions[cells[0].row]
            dimension.height = min(400, max(dimension.height or 0, 16 * lines + 5))


def render_details_xlsx(
    sections: Sequence[DataView], labels: Mapping[str, str]
) -> bytes:
    output = BytesIO()
    workbook = Workbook()
    for index, section in enumerate(sections, 1):
        title = "数据明细" if len(sections) == 1 else f"明细 {index}"
        sheet = workbook.active if index == 1 else workbook.create_sheet()
        sheet.title = title
        fields = section.table.columns
        headers = [labels.get(field, field) for field in fields]
        rate_column = (
            fields.index("contribution_rate") + 1
            if "contribution_rate" in fields
            else None
        )
        _put(sheet, headers)
        for row in section.table.rows:
            _row(
                sheet,
                [
                    _excel_value(value, field in section.numeric_columns)
                    for field, value in zip(fields, row, strict=True)
                ],
            )
            if rate_column:
                sheet.cell(sheet.max_row, rate_column).number_format = "0.00%"
        sheet.auto_filter.ref = sheet.dimensions
        _style_sheet(sheet, [max(23, len(header) * 2 + 4) for header in headers])
    workbook.save(output)
    return output.getvalue()


def render_xlsx(data: DataView | ReportDocument) -> bytes:
    document = data if isinstance(data, ReportDocument) else ReportDocument(main=data)
    data = document.main
    output = BytesIO()
    workbook = Workbook()
    summary = workbook.active
    summary.title = "摘要"
    _put(summary, ["RetailInsight", data.title])
    _row(summary, ["结论", data.summary])
    summary.row_dimensions[2].height = 72
    for name, value in data.headline.items():
        _row(summary, [name, _excel_value(value, True)])
    for section in document.sections:
        if section.table.rows:
            row = section.table.rows[0]
            _row(
                summary,
                [
                    f"{section.title} ({section.evidence.unit})",
                    _excel_value(row[-1], True),
                ],
            )
    _style_sheet(summary, [23, 94])

    details = workbook.create_sheet("结果")
    _put(details, data.table.columns)
    for row in data.table.rows:
        _row(
            details,
            [
                _excel_value(value, field in data.numeric_columns)
                for field, value in zip(data.table.columns, row, strict=True)
            ],
        )
    details.auto_filter.ref = details.dimensions
    _style_sheet(details, [max(23, len(column) + 4) for column in data.table.columns])
    proof = workbook.create_sheet("口径与证据")
    _put(proof, ["项目", "记录"])
    for label, value in _evidence(data):
        _row(proof, [label, value])
        proof.row_dimensions[proof.max_row].height = min(
            150, max(24, 15 * (1 + len(value) // 100 + value.count("\n")))
        )
    for section in document.sections:
        for label, value in _evidence(section):
            _row(proof, [f"{section.title} · {label}", value])
    _style_sheet(proof, [24, 108])
    if (chart := document.chart) is not None:
        visual = BarChart()
        visual.title = "买家州销售额排名"
        visual.y_axis.title = chart.unit
        visual.width, visual.height = 26, 13
        x_column = data.table.columns.index(chart.x_field) + 1
        y_column = data.table.columns.index(chart.y_field) + 1
        visual.add_data(
            Reference(details, min_col=y_column, min_row=1, max_row=details.max_row),
            titles_from_data=True,
        )
        visual.set_categories(
            Reference(details, min_col=x_column, min_row=2, max_row=details.max_row)
        )
        workbook.create_sheet("图表").add_chart(visual, "A1")
    workbook.save(output)
    return output.getvalue()


def _pdf_bars(chart: Chart, width: float) -> Drawing:
    drawing = Drawing(width, 155)
    values = [value or 0 for value in chart.y]
    highest, lowest = max(0, *values), min(0, *values)
    if highest == lowest:
        return drawing
    scale = 115 / (highest - lowest)
    zero = 18 - lowest * scale
    drawing.add(Line(0, zero, width, zero, strokeColor=colors.lightgrey))
    gap = width / len(chart.x)
    for index, (label, value) in enumerate(zip(chart.x, values, strict=True)):
        x = (index + 0.15) * gap
        height = scale * value
        drawing.add(
            Rect(
                x,
                zero + min(0, height),
                gap * 0.7,
                abs(height),
                fillColor=colors.HexColor(f"#{INK}" if height >= 0 else "#bf5046"),
                strokeWidth=0,
            )
        )
        drawing.add(String(x, 4, label, fontSize=7))
    return drawing


def render_pdf(data: DataView | ReportDocument) -> bytes:
    report = data if isinstance(data, ReportDocument) else ReportDocument(main=data)
    data = report.main
    output = BytesIO()
    _register_font()
    page_width, _ = landscape(A4)
    available = page_width - 80
    document = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        leftMargin=40,
        rightMargin=40,
        topMargin=38,
        bottomMargin=36,
        title="RetailInsight",
    )
    normal = ParagraphStyle(
        "Body",
        fontName=FONT,
        fontSize=9,
        leading=14,
        wordWrap="CJK",
        textColor=colors.HexColor(f"#{INK}"),
    )
    title = ParagraphStyle("Title", parent=normal, fontSize=22, leading=30)
    heading = ParagraphStyle("Heading", parent=normal, fontSize=13, leading=20)
    header = ParagraphStyle("Header", parent=normal, textColor=colors.white)

    def paragraph(value, style=normal):
        safe = escape(str(value) if value is not None else "").replace("\n", "<br/>")
        return Paragraph(safe, style)

    def table(columns, rows, widths):
        result = LongTable(
            [
                [paragraph(c, header) for c in columns],
                *[[paragraph(value) for value in row] for row in rows],
            ],
            colWidths=widths,
            repeatRows=1,
        )
        result.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(f"#{INK}")),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.white, colors.HexColor(f"#{ACCENT}")],
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor(f"#{INK}")),
                ]
            )
        )
        return result

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.HexColor(f"#{INK}"))
        canvas.drawString(40, 20, "RetailInsight")
        canvas.drawRightString(page_width - 40, 20, str(doc.page))

    story = [
        paragraph(f"RetailInsight / {data.title}", title),
        Spacer(1, 8),
        paragraph(data.summary),
        Spacer(1, 16),
    ]
    if report.sections:
        story.append(
            paragraph(
                "补充结果"
                if any(section.headline for section in report.sections)
                else "核心指标",
                heading,
            )
        )
        for section in report.sections:
            story.append(paragraph(section.summary))
            if section.headline and section.table.columns:
                columns = section.table.columns
                story.append(
                    table(
                        columns,
                        section.table.rows,
                        [available / len(columns)] * len(columns),
                    )
                )
        story.append(Spacer(1, 16))
    if chart := report.chart:
        story.extend(
            [
                paragraph(
                    "维度变化贡献" if data.headline else "买家州销售额排名", heading
                ),
                _pdf_bars(chart, available),
            ]
        )
    story.append(paragraph("分析结果", heading))
    count = len(data.table.columns)
    if count:
        story.append(
            table(data.table.columns, data.table.rows, [available / count] * count)
        )
    story += [
        Spacer(1, 16),
        paragraph("指标口径与查询证据", heading),
        table(
            ["项目", "记录"],
            [
                *list(_evidence(data)),
                *[
                    (f"{section.title} · {key}", value)
                    for section in report.sections
                    for key, value in _evidence(section)
                ],
            ],
            [115, available - 115],
        ),
    ]
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()

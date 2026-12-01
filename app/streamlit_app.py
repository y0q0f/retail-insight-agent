import os
import re
from decimal import Decimal
from html import escape
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import quote

import httpx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from retail_insight_agent.delivery.models import DataView
from retail_insight_agent.delivery.reports import render_details_xlsx

API = os.environ.get("RETAIL_API_URL", "http://127.0.0.1:8000").rstrip("/")
PRESETS = {
    "七月州销售额": "查询 2018 年 7 月各州商品销售额",
    "SP 州类目": "只看 SP 州，再按商品类目拆分",
    "两期贡献与报告": "对比 2018 年 6 月和 7 月 SP 州商品销售额，按类目拆解并生成图表和报告",
}
METRICS = {
    "item_sales_amount": "商品销售额",
    "completed_order_count": "已送达订单数",
    "completed_customer_count": "已送达去重买家数",
    "item_sales_aov": "商品销售客单价",
    "freight_amount": "运费总额",
    "gross_gmv": "含运费成交额",
    "freight_ratio": "运费占比",
    "freight_per_order": "单均运费",
    "sold_item_count": "已售商品件数",
    "canceled_order_count": "取消订单数",
}
FIELDS = METRICS | {
    "customer_state": "买家州",
    "seller_state": "卖家州",
    "product_category": "商品类目",
    "seller_id": "卖家",
    "order_month": "下单月份",
    "order_year": "下单年份",
    "member": "分组成员",
    "period": "期间",
    "baseline": "基期",
    "current": "报告期",
    "delta": "变化额",
    "contribution_rate": "贡献率",
    "value": "指标值",
}
UNITS = {"orders": "单", "customers": "人", "items": "件"}
STEPS = {
    "queued": "等待执行",
    "parse_request": "解析请求",
    "classify_task": "识别任务",
    "build_query_plan": "规划查询",
    "build_task_plan": "规划任务",
    "retrieve_knowledge": "检索业务口径",
    "query_data": "执行 SQL",
    "analyze_metric_change": "计算与对账",
    "create_chart": "生成图表",
    "export_report": "生成报告",
    "get_metric_definition": "读取指标定义",
    "repair_query": "调整查询计划",
}
STEP_STATUS = {
    "running": "执行中",
    "success": "完成",
    "empty": "无数据",
    "error": "失败",
    "needs_clarification": "待补充",
}


class ApiError(RuntimeError):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def api(method, path, *, headers=None, **kwargs):
    try:
        response = httpx.request(
            method, API + path, headers=headers, timeout=5.0, trust_env=False, **kwargs
        )
        if response.is_success:
            return response
        try:
            error = response.json().get("error", {})
        except ValueError:
            error = {}
        raise ApiError(
            error.get("message", "后端暂时无法处理请求。"), error.get("code")
        )
    except httpx.RequestError as error:
        raise ApiError("无法连接后端 API。请确认 FastAPI 已启动。") from error


def progress_text(steps):
    return "\n\n".join(
        f"{STEPS.get(item['step'], item['step'])} · {STEP_STATUS[item['status']]}"
        + (f" · {item['elapsed_ms']:.0f} ms" if item["elapsed_ms"] is not None else "")
        for item in steps
    )


CHART_BLUE = "#18181B"
CHART_NEGATIVE = "#736CD9"
CHART_GRID = "#ECECEF"
CHART_FONT = "-apple-system, BlinkMacSystemFont, system-ui, sans-serif"
PIE_COLORS = (
    "#18181B",
    "#3F3F46",
    "#736CD9",
    "#52525B",
    "#71717A",
    "#9B96E5",
    "#A1A1AA",
    "#27272A",
    "#D4D4D8",
    "#E4E4E7",
)


def chart_tick(value, width=16):
    label = {"baseline": "基期", "current": "报告期"}.get(value, value)
    label = label.replace("_", " ")
    return label if len(label) <= width else f"{label[: width - 1]}…"


def plot(spec, *, visible):
    kind = spec["kind"]
    labels, amounts = spec["x"], spec["y"]
    unit = UNITS.get(spec["unit"], spec["unit"])
    hover = [
        [escape(label), display_value(value, spec["unit"], percent=unit == "ratio")]
        for label, value in zip(labels, spec["values"], strict=True)
    ]
    color = [
        CHART_NEGATIVE if value is not None and value < 0 else CHART_BLUE
        for value in amounts
    ]
    tips = "<b>%{customdata[0]}</b><br>%{customdata[1]}<extra></extra>"
    if kind == "pie":
        figure = go.Figure(
            go.Pie(
                labels=labels,
                values=amounts,
                customdata=hover,
                hole=0.65,
                marker={"colors": PIE_COLORS, "line": {"color": "#ffffff", "width": 1}},
                textinfo="none",
                sort=False,
                hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]} · %{percent:.1%}<extra></extra>",
            )
        )
        figure.add_annotation(
            text="占比",
            showarrow=False,
            x=0.5,
            y=0.5,
            font={"size": 15, "color": "#4E4E56"},
        )
    elif kind == "horizontal_bar":
        figure = go.Figure(
            go.Bar(
                x=amounts,
                y=labels,
                orientation="h",
                customdata=hover,
                hovertemplate=tips,
                marker_color=color,
                marker_cornerradius=5,
            )
        )
    elif kind == "bar":
        figure = go.Figure(
            go.Bar(
                x=labels,
                y=amounts,
                customdata=hover,
                hovertemplate=tips,
                marker_color=color,
                marker_cornerradius=5,
            )
        )
    else:
        figure = go.Figure(
            go.Scatter(
                x=labels,
                y=amounts,
                customdata=hover,
                hovertemplate=tips,
                mode="lines+markers",
                line={"color": CHART_BLUE, "width": 2.7},
                marker={
                    "size": 6,
                    "color": CHART_BLUE,
                    "line": {"width": 1.5, "color": "#fff"},
                },
                fill="tozeroy",
                fillcolor="rgba(24,24,27,.06)",
            )
        )

    tickfont = {"size": 11, "color": "#4E4E56"}
    number_axis = {
        "automargin": True,
        "gridcolor": CHART_GRID,
        "showgrid": True,
        "nticks": 5,
        "zerolinecolor": "#D4D4D8",
        "zerolinewidth": 1,
        "tickfont": tickfont,
        "tickformat": ".0%" if unit == "ratio" else "~s",
        "fixedrange": True,
    }
    label_axis = {
        "type": "category",
        "automargin": True,
        "showgrid": False,
        "categoryorder": "array",
        "categoryarray": labels,
        "tickfont": tickfont,
    }
    total = len(labels)
    zoomed = visible < total
    if zoomed:
        start = (total - visible) // 2 if kind == "line" else 0
        window = [start - 0.5, start + visible - 0.5]
        label_axis.update(
            range=window[::-1] if kind == "horizontal_bar" else window,
            minallowed=-0.5,
            maxallowed=total - 0.5,
        )
    else:
        label_axis["fixedrange"] = True
    if kind == "horizontal_bar":
        label_axis.update(
            tickvals=labels,
            ticktext=[escape(chart_tick(value, 21)) for value in labels],
        )
        if not zoomed:
            label_axis["autorange"] = "reversed"
    else:
        limit = 12 if all(len(label) <= 4 for label in labels) else 7
        step = max(1, (visible + limit - 1) // limit)
        ticks = labels[::step]
        monthly = kind == "line" and all(
            re.fullmatch(r"\d{4}-\d{2}-01", label) for label in labels
        )
        label_axis.update(
            tickangle=0,
            tickvals=ticks,
            ticktext=[
                escape(label[:7] if monthly else chart_tick(label, 12))
                for label in ticks
            ],
        )
    figure.update_layout(
        height=214,
        margin={"l": 14, "r": 24, "t": 24, "b": 14},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#141416", "family": CHART_FONT, "size": 12},
        hoverlabel={
            "bgcolor": "#ffffff",
            "bordercolor": "#E4E4E8",
            "font": {"color": "#141416", "size": 12},
        },
        hovermode="closest",
        dragmode="pan" if zoomed else False,
        bargap=0.34,
        showlegend=kind == "pie" and len(labels) <= 10,
        xaxis=number_axis if kind == "horizontal_bar" else label_axis,
        yaxis=label_axis if kind == "horizontal_bar" else number_axis,
    )
    st.plotly_chart(
        figure,
        theme=None,
        width="stretch",
        config={
            "displaylogo": False,
            "responsive": True,
            "scrollZoom": False,
            "doubleClick": False,
            "modeBarButtonsToRemove": [
                "zoom2d",
                "pan2d",
                "select2d",
                "lasso2d",
                "zoomIn2d",
                "zoomOut2d",
                "autoScale2d",
                "resetScale2d",
            ],
        },
    )


def chart_controls(request_id, chart):
    total = len(chart["x"])
    can_zoom = chart["kind"] != "pie" and total > 4
    lower = max(4, (total + 2) // 3)
    active_request, visible = st.session_state.get("chart_window", (None, total))
    if active_request != request_id:
        visible = total
    step = max(1, (total + 5) // 6)

    def set_window(target):
        st.session_state.chart_window = request_id, target

    with st.container(
        horizontal=True,
        horizontal_alignment="right",
        vertical_alignment="center",
        key="chart_controls",
        gap="xxsmall",
    ):
        if can_zoom:
            for label, target in (
                ("放大", max(lower, visible - step)),
                ("缩小", min(total, visible + step)),
                ("复位", total),
            ):
                st.button(
                    label,
                    disabled=target == visible,
                    key=f"chart-{label}-{request_id}",
                    on_click=set_window,
                    args=(target,),
                )
        st.button(
            "全屏",
            key=f"chart-fullscreen-{request_id}",
            help="全屏查看图表",
        )
    return visible if can_zoom else total


def show_evidence(evidence):
    with st.container(border=True, key=f"evidence_def_{evidence['metric_id']}"):
        st.markdown(f"**指标口径 · {evidence['metric_id']}**")
        st.write(evidence["definition"])
        for period in evidence["time_ranges"]:
            st.caption(f"日期区间：[{period['start']}, {period['end']}) · 单位：{evidence['unit']}")
        for source in evidence["queries"]:
            if (threshold := source.get("min_metric_exclusive")) is not None:
                st.text(f"分组指标严格大于 {display_value(threshold, evidence['unit'])}")
        st.json(
            {"筛选": evidence["filters"], "默认筛选": evidence["default_filters"]},
            expanded=False,
        )
    if evidence["reconciliation"] is not None:
        check = evidence["reconciliation"]
        with st.container(border=True, key=f"evidence_rec_{evidence['metric_id']}"):
            st.write("对账通过" if check["passed"] else "对账未通过")
            st.json(
                {
                    name: check[name]
                    for name in ("baseline_error", "current_error", "delta_error")
                },
                expanded=True,
            )
            st.caption(
                f"展示 {evidence['displayed_groups']} 个成员 · {evidence['aligned_groups']} 个成员参与对账"
            )
            st.caption("贡献率表示净变化份额，仅用于描述性分析。")
    if evidence["contribution_reason"]:
        st.info(evidence["contribution_reason"])
    for index, source in enumerate(evidence["queries"], 1):
        name = ", ".join(source["source_views"])
        with st.expander(f"SQL 证据 {index} · {name}"):
            st.code(source["sql"], language="sql")
            st.caption(
                f"快照 {source['snapshot_id']} · {source['row_count']} 行 · {source['elapsed_ms']:.1f} ms"
            )


def show_reports(response, session, headers):
    job = response["request_id"]

    def export(file_format):
        try:
            api(
                "POST",
                f"/sessions/{session}/reports",
                headers=headers,
                json={"request_id": job, "format": file_format},
            )
        except RuntimeError as error:
            st.session_state.chatbi_error = str(error)

    cols = st.columns(2, gap="small")
    for col, (fmt, label, description) in zip(
        cols,
        (
            ("xlsx", "Excel 工作簿 (.xlsx)", "含摘要页、全量对齐明细与 SQL 证据。"),
            ("pdf", "PDF 报告 (.pdf)", "适合直接分享与审阅的排版报告。"),
        ),
        strict=True,
    ):
        artifacts = [
            item
            for item in response["artifacts"]
            if item["format"] == fmt
            and re.fullmatch(r"[a-f0-9]{32}", item["artifact_id"])
        ]
        with col, st.container(border=True, key=f"file_{job}_{fmt}"):
            st.markdown(f"**{label}**")
            st.caption(description)
            if not artifacts:
                st.button(
                    f"生成 {fmt.upper()}",
                    key=f"{job}-{fmt}",
                    disabled=response["status"] != "completed",
                    on_click=export,
                    args=(fmt,),
                    width="stretch",
                )
            for artifact in artifacts:
                identifier = artifact["artifact_id"]

                def get_bytes(artifact_id=identifier):
                    return api(
                        "GET",
                        f"/artifacts/{artifact_id}",
                        headers=headers,
                        params={"session_id": session},
                    ).content

                st.download_button(
                    f"下载 {fmt.upper()}",
                    data=get_bytes,
                    file_name=artifact["filename"],
                    mime=(
                        "application/pdf"
                        if fmt == "pdf"
                        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    ),
                    key=f"download-{identifier}",
                    on_click="ignore",
                    type="primary",
                    width="stretch",
                )


def display_value(value, unit="", *, percent=False):
    if value is None:
        return "—"
    number = Decimal(str(value))
    if percent or unit == "ratio":
        return f"{number:.2%}"
    if unit in UNITS:
        return f"{number:,.0f} {UNITS[unit]}"
    return f"{number:,.2f}" + (f" {unit}" if unit else "")


def _kpi_polarity_class(field, raw_value):
    if field not in ("delta", "growth_rate") or raw_value is None:
        return ""
    number = Decimal(str(raw_value))
    if number > 0:
        return "is-pos"
    if number < 0:
        return "is-neg"
    return ""


def _delta_text_style(value):
    if pd.isna(value):
        return ""
    if value > 0:
        return "color: #14532D; font-weight: 600;"
    if value < 0:
        return "color: #881337; font-weight: 600;"
    return ""


def show_kpis(view):
    table, evidence, headline = view["table"], view["evidence"], view["headline"]
    unit = evidence["unit"]
    unit_label = UNITS.get(unit, unit or "")
    metric = METRICS.get(evidence["metric_id"], view["title"])
    if headline:
        labels = {
            "current": "报告期",
            "baseline": "基期",
            "delta": "变化额",
            "growth_rate": "变化率",
        }
        cards = [
            (
                label,
                display_value(headline[field], percent=field == "growth_rate"),
                "环比" if field == "growth_rate" else unit_label,
                _kpi_polarity_class(field, headline[field]),
            )
            for field, label in labels.items()
        ]
    elif len(table["columns"]) == 1 and len(table["rows"]) == 1:
        cards = [(metric, display_value(table["rows"][0][0]), unit_label, "")]
    else:
        return
    content = "".join(
        f'<div><dt>{escape(label)}</dt><dd class="{escape(cls)}">{escape(value)}</dd>'
        f"<small>{escape(sub)}</small></div>"
        for label, value, sub, cls in cards
    )
    st.html(f'<dl class="ri-kpis" aria-label="指标摘要">{content}</dl>')


def result_heading(title, detail=""):
    st.html(
        f'<div class="ri-section-heading"><h4>{escape(title)}</h4>'
        f"<span>{escape(detail)}</span></div>"
    )


def panel_header(response, dashboard=None):
    if response and response.get("sections"):
        main = response["sections"][-1]
        evidence = main["evidence"]
        unit = evidence["unit"]
        metric = METRICS.get(evidence["metric_id"], main["title"])
        periods = " · ".join(
            f"[{item['start']}, {item['end']})" for item in evidence["time_ranges"]
        )
        unit_label = "%" if unit == "ratio" else UNITS.get(unit, unit)
        subtitle = " · ".join(part for part in (periods, unit_label) if part)
    elif dashboard and dashboard.get("status") == "ready":
        metric = "经营分析"
        cov = dashboard["coverage"]
        base_str = (
            f" · 对比 {dashboard['baseline_label']}"
            if dashboard.get("baseline_label")
            else ""
        )
        subtitle = (
            f"最新期 {dashboard['period_label']}{base_str}"
            f" · 覆盖 {cov['start']} 至 {cov['end']}"
        )
    else:
        metric, subtitle = "分析看板", "发送问题后生成指标、图表与报告"
    st.html(
        f'<div class="ri-panel-header"><h2>{escape(metric)}</h2>'
        f"<p>{escape(subtitle)}</p></div>"
    )


def show_result_data(response):
    sections = response["sections"]
    main = sections[-1]
    evidence = main["evidence"]
    metric = METRICS.get(evidence["metric_id"], main["title"])
    show_kpis(main)
    if (chart := response["chart"]) and chart["status"] == "success":
        with st.container(border=True, key="chart_surface"):
            chart_title = FIELDS.get(chart["y_field"], chart["title"])
            if chart_title == metric:
                dimension = FIELDS.get(chart["x_field"], chart["x_field"])
                chart_title = f"按{dimension}分布"
            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
                key="chart_header",
            ):
                result_heading(chart_title, f"{len(chart['x'])} 项")
                visible = chart_controls(response["request_id"], chart)
            if visible < len(chart["x"]):
                st.caption(f"显示 {visible}/{len(chart['x'])} 项，可拖动查看")
            plot(chart, visible=visible)
    detail_sections = [section for section in sections if section["table"]["rows"]]
    if detail_sections or sections:
        with st.container(border=True, key="table_surface"):
            if detail_sections:

                def details_file():
                    return render_details_xlsx(
                        [DataView.model_validate(section) for section in detail_sections],
                        FIELDS,
                    )

                row_count = sum(
                    len(section["table"]["rows"]) for section in detail_sections
                )
                with st.container(
                    horizontal=True,
                    horizontal_alignment="distribute",
                    vertical_alignment="center",
                    gap="small",
                    key="details_toolbar",
                ):
                    result_heading("数据明细", f"{row_count:,} 行")
                    st.download_button(
                        "导出 Excel",
                        data=details_file,
                        file_name="RetailInsight-数据明细.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key=f"details-export-{response['request_id']}",
                        on_click="ignore",
                        icon=":material/download:",
                    )
            for section in sections:
                table = section["table"]
                if len(sections) > 1:
                    st.caption(section["summary"])
                if not table["rows"]:
                    st.caption("当前筛选范围没有匹配的数据。")
                    continue
                numeric = set(section["numeric_columns"])
                count_unit = section["evidence"]["unit"]

                def format_cell(value, *, percent=False, unit=count_unit):
                    if unit == "ratio":
                        percent = True
                    formatted = display_value(
                        value, percent=percent, unit=unit if unit in UNITS else ""
                    )
                    return formatted.removesuffix(f" {UNITS.get(unit, unit)}")

                columns = table["columns"]
                frame = pd.DataFrame(table["rows"], columns=columns, dtype=object)
                for field in numeric.intersection(columns):
                    frame[field] = pd.to_numeric(frame[field])
                number_format = {
                    field: format_cell
                    for field in columns
                    if field in numeric and field != "contribution_rate"
                }
                if "contribution_rate" in numeric:
                    number_format["contribution_rate"] = lambda value: format_cell(
                        value, percent=True
                    )
                styler = frame.style.format(number_format, na_rep="—")
                if "delta" in columns and "delta" in numeric:
                    styler = styler.map(_delta_text_style, subset=["delta"])
                st.dataframe(
                    styler,
                    column_config={
                        field: st.column_config.Column(
                            FIELDS.get(field, field),
                            alignment="right" if field in numeric else "left",
                            pinned=(
                                True if index == 0 and field not in numeric else None
                            ),
                        )
                        for index, field in enumerate(columns)
                    },
                    hide_index=True,
                    width="stretch",
                    height=min(168, 36 + len(frame) * 32),
                    row_height=32,
                )


def show_result(response):
    if response["status"] == "failed":
        st.error(response["answer"], icon=":material/error:")
    elif response["status"] == "needs_clarification":
        st.warning(response["answer"], icon=":material/help:")
    elif not response["sections"]:
        st.text(response["summary"])
    else:
        with st.container(key=f"result_body_{response['request_id']}", gap="small"):
            show_result_data(response)
    if response["task_progress"]:
        with st.expander("执行步骤", icon=":material/route:"):
            st.markdown(progress_text(response["task_progress"]))


def show_empty_result():
    st.html("""
        <div class="ri-empty">
            <div class="ri-empty-icon" aria-hidden="true">↗</div>
            <h3>等待第一条分析</h3>
            <p>发送问题后，可在这里查看指标、图表和数据明细。</p>
        </div>
    """)


def show_dashboard(dashboard, on_ask):
    cards_html = []
    for item in dashboard["kpis"]:
        rate = item.get("rate")
        delta = item.get("delta")
        rate_html = ""
        if delta is not None:
            if item["key"] == "freight_ratio":
                cls = "is-neg" if (rate or 0) > 0 else "is-pos" if (rate or 0) < 0 else ""
                rate_str = delta
            else:
                cls = "is-pos" if (rate or 0) > 0 else "is-neg" if (rate or 0) < 0 else ""
                rate_str = f"{rate:+.2%}" if rate is not None else delta
            rate_html = f' · <span class="{cls}">{escape(rate_str)}</span>'
        cards_html.append(
            f'<div><dt>{escape(item["label"])}</dt>'
            f'<dd>{escape(item["value"])}</dd>'
            f'<small>{escape(item["unit"])}{rate_html}</small></div>'
        )
    st.html(
        f'<dl class="ri-kpis ri-kpis--dash" aria-label="经营总览">{"".join(cards_html)}</dl>'
    )

    trend = dashboard["trend"]
    if trend["months"]:
        with st.container(border=True, key="chart_surface"):
            with st.container(
                horizontal=True,
                horizontal_alignment="distribute",
                vertical_alignment="center",
                key="chart_header",
            ):
                result_heading("近 12 个月销售额趋势", f"{len(trend['months'])} 个月 · 全量 {dashboard['coverage']['total_orders']} 单")
                with st.container(
                    horizontal=True,
                    horizontal_alignment="right",
                    vertical_alignment="center",
                    key="chart_controls",
                    gap="xxsmall",
                ):
                    st.button("全屏", key="dash-chart-fullscreen", help="全屏查看趋势图")
            spec = {
                "kind": "line",
                "title": "月度销售额趋势",
                "unit": "BRL",
                "x_field": "order_month",
                "y_field": "item_sales_amount",
                "x": [f"{m}-01" for m in trend["months"]],
                "y": trend["sales"],
                "values": [f"{val:.2f}" for val in trend["sales"]],
            }
            plot(spec, visible=len(spec["x"]))

    if alerts := dashboard.get("alerts"):
        result_heading("经营异动与快捷归因", "点击按钮直接发起 Agent 分析")
        cols = st.columns(len(alerts), gap="small")
        for idx, (col, alert) in enumerate(zip(cols, alerts, strict=True)):
            with col, st.container(border=True, key=f"dash_alert_{idx}"):
                tone = {"drop": "is-neg", "gain": "is-pos", "logistics": ""}.get(
                    alert["kind"], ""
                )
                st.html(
                    f'<div class="ri-alert-card">'
                    f'<div class="ri-alert-tag">{escape(alert["tag"])}</div>'
                    f'<div class="ri-alert-title">{escape(alert["title"])}</div>'
                    f'<div class="ri-alert-metric {tone}">{escape(alert["metric"])}</div>'
                    f'<p class="ri-alert-detail">{escape(alert["detail"])}</p>'
                    f"</div>"
                )
                st.button(
                    alert["action_label"],
                    key=f"dash-ask-{idx}",
                    on_click=on_ask,
                    args=(alert["prompt"],),
                    width="stretch",
                )


def forget_session(identifier):
    st.session_state.saved_sessions.pop(identifier, None)
    if st.session_state.get("session", {}).get("session_id") == identifier:
        st.session_state.pop("session", None)
    if st.session_state.get("renaming_session") == identifier:
        st.session_state.pop("renaming_session", None)


@st.dialog("重命名会话", width="small")
def rename_session_dialog(identifier):
    saved = st.session_state.get("saved_sessions", {})
    if identifier not in saved:
        st.session_state.pop("renaming_session", None)
        st.rerun()
    credentials, current_title = saved[identifier]
    new_title = st.text_input(
        "会话名称",
        value=current_title,
        max_chars=40,
        key=f"rename-input-{identifier}",
    )
    col_save, col_cancel = st.columns(2, gap="small")
    if col_save.button("保存", type="primary", width="stretch", key=f"save-rename-{identifier}"):
        cleaned = " ".join(new_title.split())
        if cleaned:
            try:
                api(
                    "PATCH",
                    f"/sessions/{identifier}",
                    headers={"X-Session-Token": credentials["session_token"]},
                    json={"title": cleaned},
                )
            except ApiError:
                pass
            saved[identifier] = (credentials, cleaned)
        st.session_state.pop("renaming_session", None)
        st.rerun()
    if col_cancel.button("取消", width="stretch", key=f"cancel-rename-{identifier}"):
        st.session_state.pop("renaming_session", None)
        st.rerun()


def sidebar():
    with st.sidebar:
        st.html("""
            <a class="ri-brand ri-brand--link" href="/" target="_self" title="返回产品介绍页">
                <span class="ri-mark" aria-hidden="true">R</span>
                <strong>RetailInsight</strong>
            </a>
        """)
        if st.button("新建会话", type="primary", icon=":material/add:", width="stretch"):
            st.session_state.pop("session", None)
            st.session_state.pop("renaming_session", None)
            st.rerun()
        st.html('<div class="ri-sidebar-label">历史会话</div>')
        saved = st.session_state.get("saved_sessions", {})
        if not saved:
            st.caption("开始提问后，会话将在这里显示。")
        active = st.session_state.get("session", {}).get("session_id")
        for identifier, (credentials, title) in reversed(saved.items()):
            with st.container(key=f"session_row_{identifier}"):
                entry, action = st.columns(
                    [4, 0.7], gap="xxsmall", vertical_alignment="center"
                )
                if entry.button(
                    title,
                    key=f"session-{identifier}",
                    width="stretch",
                    type="secondary" if identifier == active else "tertiary",
                    disabled=identifier == active,
                ):
                    st.session_state.session = credentials
                    st.rerun()
                with action.popover(
                    "",
                    icon=":material/more_vert:",
                    type="tertiary",
                ):
                    if st.button(
                        "重命名",
                        key=f"rename-{identifier}",
                        icon=":material/edit:",
                        type="tertiary",
                        width="stretch",
                    ):
                        st.session_state.renaming_session = identifier
                        st.rerun()
                    if st.button(
                        "删除",
                        key=f"delete-{identifier}",
                        icon=":material/delete:",
                        type="tertiary",
                        width="stretch",
                    ):
                        try:
                            api(
                                "DELETE",
                                f"/sessions/{identifier}",
                                headers={
                                    "X-Session-Token": credentials["session_token"]
                                },
                            )
                        except ApiError as error:
                            if error.code != "session_not_found":
                                st.error(str(error))
                                continue
                        forget_session(identifier)
                        st.rerun()
        st.html("""
            <div class="ri-sidebar-footer">
                <div>Olist 电商数仓</div>
                <small>2016-09 至 2018-08</small>
            </div>
        """)
    if (renaming := st.session_state.get("renaming_session")) in st.session_state.get(
        "saved_sessions", {}
    ):
        rename_session_dialog(renaming)


def wait_for_result(latest, session, headers):
    with st.status("正在分析", expanded=True) as status:
        placeholder = st.empty()
        try:
            deadline = monotonic() + 30
            while latest["status"] == "running" and monotonic() < deadline:
                placeholder.markdown(progress_text(latest["task_progress"]))
                sleep(0.25)
                latest = api(
                    "GET",
                    f"/sessions/{session}/requests/{latest['request_id']}",
                    headers=headers,
                ).json()
            labels = {
                "needs_clarification": "待补充条件",
                "failed": "执行失败",
                "completed": "分析完成",
            }
            if latest["status"] == "running":
                st.info("任务仍在处理，可刷新状态。")
                st.button("刷新状态", icon=":material/refresh:")
            else:
                status.update(
                    label=labels[latest["status"]],
                    state="error" if latest["status"] == "failed" else "complete",
                    expanded=latest["status"] == "failed",
                )
        except RuntimeError as error:
            status.update(label="无法刷新进度", state="error")
            st.error(str(error))
            st.button("刷新状态", icon=":material/refresh:")
    return latest


def show_answer(response):
    answer = response["answer"]
    if len(response["sections"]) == 1:
        view = response["sections"][0]
        metric = view["evidence"]["metric_id"]
        table = view["table"]
        if (
            answer.startswith(f"{metric} 为 ")
            and table["columns"] == [metric]
            and len(table["rows"]) == 1
            and table["rows"][0][0] is not None
        ):
            value = display_value(table["rows"][0][0], view["evidence"]["unit"])
            _, separator, note = answer.partition("\n")
            answer = f"{METRICS.get(metric, metric)}为 {value}。{separator}{note}"
    with st.chat_message("assistant", avatar=":material/insights:"):
        if response["status"] == "needs_clarification":
            st.caption("待补充条件")
        elif response["status"] == "failed":
            st.caption("执行失败")
        st.text(answer)


LANDING_PILLS = [
    ("商品销售额 (BRL)", True),
    ("含运费成交额 GMV", False),
    ("已送达订单数", False),
    ("客单价 (AOV)", False),
    ("物流运费占比", False),
    ("单均运费", False),
    ("取消订单数", False),
    ("已售商品件数", False),
    ("已送达去重买家数", False),
    ("买家州 · 发货州 · 类目 · 卖家维度", False),
]

LANDING_PROMPTS = [
    ("环比归因", "2018年8月 watches_gifts 下滑原因按买家州拆解", "对比 2018年7月 和 2018年8月 watches_gifts 类目的商品销售额，按买家州拆解变化贡献"),
    ("物流监控", "查询 2018年8月 各发货州的运费占比", "查询 2018年8月 各发货州的运费占比"),
    ("增长引擎", "2018年8月 health_beauty 类目增长归因拆解", "对比 2018年7月 和 2018年8月 health_beauty 类目的商品销售额，按买家州拆解变化贡献"),
    ("履约取消", "查询 2018年8月 各买家州取消订单数分布", "查询 2018年8月 各买家州取消订单数"),
    ("含运 GMV", "查询 2018年7月 各买家州含运费成交额", "查询 2018年7月 各买家州含运费成交额"),
    ("单均运费", "查询 2018年8月 各商品类目单均运费", "查询 2018年8月 各商品类目单均运费"),
    ("客单价", "查询 2018年8月 各买家州商品销售客单价", "查询 2018年8月 各买家州商品销售客单价"),
    ("口语口径", "商品销售额计算时包含运费吗？", "商品销售额计算时包含运费吗？"),
]


@st.dialog("覆盖业务与数据范围", width="medium")
def show_business_scope_dialog():
    st.markdown(
        "**数仓覆盖**：基于巴西 Olist 电商真实历史数仓（`dwd.fact_order_items`），时间范围 **2016-09 至 2018-08**。\n\n"
        "**四大分析维度**：\n"
        "- `customer_state`（买家州 / 收货地区）\n"
        "- `seller_state`（卖家州 / 发货地区）\n"
        "- `product_category`（商品类目，全库 72 类）\n"
        "- `seller_id`（卖家明细）\n\n"
        "**核心能力**：口语问数、多轮条件追问与替换、两期环比变化与贡献率拆解、经营异动一键归因、图表与 Excel/PDF 报表导出。\n\n"
        "**已知口径边界**：当前数仓不含支付分期、商品成本毛利、评价分数及实际签收时长表；涉及未支持字段时系统会主动提示边界，不编造数据。"
    )


@st.dialog("10 项标准零售指标口径", width="medium")
def show_metric_glossary_dialog():
    st.markdown(
        "- **商品销售额** (`item_sales_amount`)：已送达订单商品行价格之和（不含运费）\n"
        "- **含运费成交额** (`gross_gmv`)：已送达订单商品价格与运费之和\n"
        "- **已送达订单数** (`completed_order_count`)：按 `order_id` 去重统计已送达订单量\n"
        "- **已送达去重买家数** (`completed_customer_count`)：按 `customer_unique_id` 去重统计独立买家\n"
        "- **商品销售客单价** (`item_sales_aov`)：商品销售额 ÷ 已送达去重订单数\n"
        "- **已售商品件数** (`sold_item_count`)：已送达订单商品明细总件数\n"
        "- **取消订单数** (`canceled_order_count`)：订单状态为 `canceled` 的去重订单数\n"
        "- **运费总额** (`freight_amount`)：已送达订单商品行 `freight_value` 之和\n"
        "- **单均运费** (`freight_per_order`)：运费总额 ÷ 已送达去重订单数\n"
        "- **运费占比** (`freight_ratio`)：运费总额 ÷ 含运费成交额"
    )


def show_landing_page(workspace_page=None):
    with st.container(key="landing_shell"):
        st.html('<span class="ri-landing-shell" hidden></span>')
        with st.container(
            horizontal=True,
            horizontal_alignment="distribute",
            vertical_alignment="center",
            key="landing_nav",
        ):
            st.html("""
                <div class="ri-brand ri-brand--landing">
                    <span class="ri-mark" aria-hidden="true">R</span>
                    <strong>RetailInsight</strong>
                </div>
            """)
            with st.container(horizontal=True, horizontal_alignment="right", gap="small", key="landing_nav_links"):
                if st.button("覆盖业务", key="nav_scope", type="tertiary"):
                    show_business_scope_dialog()
                if st.button("指标口径", key="nav_metrics", type="tertiary"):
                    show_metric_glossary_dialog()

        with st.container(key="landing_hero"):
            st.html("""
                <div class="ri-landing-hero-copy">
                    <h1>用自然语言，<br/>完成零售经营分析</h1>
                    <p>支持口语问数、多轮追问、环比变化归因与物流成本排查，一键生成可视化图表与 Excel / PDF 经营报告。</p>
                </div>
            """)
            with st.container(horizontal=True, horizontal_alignment="center", key="landing_cta_row"):
                if st.button("Start 开始分析 →", key="landing_start", type="primary"):
                    if workspace_page is not None:
                        st.switch_page(workspace_page)
                    else:
                        st.session_state.entered_workspace = True
                        st.rerun()

        pill_items = "".join(
            f'<span class="ri-pill {"is-dark" if dark else ""}">'
            f'{"" if dark else "<span class=\"ri-pill-dot\"></span>"}'
            f"{escape(text)}</span>"
            for text, dark in LANDING_PILLS
        )
        card_items = "".join(
            f'<a class="ri-qcard" href="/workspace?ask={quote(prompt)}" target="_self">'
            f'<span class="ri-qcard-tag">{escape(tag)}</span>'
            f'<span class="ri-qcard-text">{escape(label)}</span>'
            f'<span class="ri-qcard-arr" aria-hidden="true">&#8599;</span>'
            f"</a>"
            for tag, label, prompt in LANDING_PROMPTS
        )
        st.html(f"""
            <section class="ri-marquee-section" aria-label="支持查询的指标与问题示例">
                <div class="ri-marquee-wrap">
                    <div class="ri-marquee-track">{pill_items}{pill_items}</div>
                </div>
                <div class="ri-marquee-wrap">
                    <div class="ri-marquee-track is-reverse">{card_items}{card_items}</div>
                </div>
            </section>
        """)


def send_question(message):
    current = st.session_state.get("session")
    if current is None:
        current = api("POST", "/sessions").json()
        st.session_state.session = current
    api(
        "POST",
        "/chat",
        headers={"X-Session-Token": current["session_token"]},
        json={"session_id": current["session_id"], "message": message},
    )


def show_workspace():
    sort_script = Path(__file__).with_name("detail_sort.js").read_text(encoding="utf-8")
    st.html(
        f'<span id="ri-detail-sort" hidden></span><script>{sort_script}</script>',
        unsafe_allow_javascript=True,
    )
    if ask := st.query_params.pop("ask", None):
        st.session_state.pop("session", None)
        try:
            send_question(ask)
        except RuntimeError as error:
            st.session_state.chatbi_error = str(error)
        st.rerun()
    saved = st.session_state.setdefault("saved_sessions", {})
    credentials = st.session_state.get("session")
    session, headers, history = None, {}, []
    dashboard_data = None
    try:
        if credentials:
            session = credentials["session_id"]
            headers = {"X-Session-Token": credentials["session_token"]}
            history = api("GET", f"/sessions/{session}/history", headers=headers).json()
        else:
            api("GET", "/health")
        if not st.session_state.get("_sessions_hydrated"):
            st.session_state._sessions_hydrated = True
            try:
                for item in api("GET", "/sessions").json():
                    saved.setdefault(
                        item["session_id"],
                        (
                            {
                                "session_id": item["session_id"],
                                "session_token": item["session_token"],
                            },
                            item["title"],
                        ),
                    )
            except ApiError:
                pass
        if not history:
            try:
                dashboard_data = api("GET", "/dashboard").json()
            except ApiError:
                dashboard_data = None
    except ApiError as error:
        if session and error.code == "session_not_found":
            forget_session(session)
            st.session_state.chatbi_error = "此会话已过期或已删除，请重新提问。"
            st.rerun()
        sidebar()
        st.error(str(error), icon=":material/cloud_off:")
        st.button("重试连接", icon=":material/refresh:")
        return
    if history and session not in saved:
        title = " ".join(history[0]["message"].split())
        saved[session] = (credentials, f"{title[:22]}…" if len(title) > 22 else title)
    sidebar()
    if error := st.session_state.pop("chatbi_error", None):
        st.error(error, icon=":material/error:")

    def submit(question=None):
        message = (question or st.session_state.question or "").strip()
        if not message:
            return
        try:
            send_question(message)
        except RuntimeError as error:
            st.session_state.chatbi_error = str(error)

    latest = history[-1]["response"] if history else None
    with st.container(key="workspace_columns"):
        conversation, detail = st.columns([0.84, 1.16], gap="medium")
    with conversation, st.container(border=False, key="conversation_panel"):
        st.html("""
            <div class="ri-panel-header ri-panel-header--chat">
                <h2>对话</h2>
                <p>智能问数 · 支持多轮追问与期间对比</p>
            </div>
        """)
        with st.container(
            height=370,
            border=False,
            autoscroll=True,
            key="chat_scroll",
        ):
            if not history:
                st.html("""
                    <div class="ri-chat-welcome">
                        <div class="ri-chat-symbol" aria-hidden="true">R</div>
                        <h3>想了解什么业务问题？</h3>
                        <p>支持销售额、订单、客单价、运费占比、含运 GMV 与取消订单分析，也可直接点击右侧异动卡一键归因。</p>
                    </div>
                """)
            for item in history:
                with st.chat_message("user", avatar=":material/person:"):
                    st.text(item["message"])
                if item["response"]["status"] != "running":
                    show_answer(item["response"])
            if latest and latest["status"] == "running":
                latest = wait_for_result(latest, session, headers)
                if latest["status"] != "running":
                    show_answer(latest)
        pending = bool(latest and latest["status"] == "running")
        with st.container(horizontal=True, key="prompt_actions"):
            for label, question in PRESETS.items():
                st.button(
                    label,
                    disabled=pending or (label == "SP 州类目" and not history),
                    on_click=submit,
                    args=(question,),
                )
        with st.container(key="composer", gap="xxsmall"):
            st.chat_input(
                "输入问题或继续追问…",
                max_chars=2000,
                disabled=pending,
                key="question",
                on_submit=submit,
            )

    with detail, st.container(border=False, key="results_panel"):
        panel_header(latest, dashboard=dashboard_data)
        result_tab, proof_tab, reports_tab = st.tabs(["结果", "查询证据", "报告"])
        with result_tab:
            if latest is None:
                if dashboard_data and dashboard_data.get("status") == "ready":
                    show_dashboard(dashboard_data, submit)
                else:
                    show_empty_result()
            elif latest["status"] == "running":
                st.info("正在处理查询，完成后将在这里显示结果。")
            else:
                show_result(latest)
        with proof_tab:
            analysis_sections = (
                [
                    item
                    for item in latest["sections"]
                    if item["evidence"]["reconciliation"] is not None
                ]
                if latest
                else []
            )
            if len(analysis_sections) > 1:
                for item in analysis_sections:
                    evidence = item["evidence"]
                    dimension = next(
                        (
                            step["dimensions"][0]
                            for step in evidence["queries"]
                            if step["dimensions"]
                        ),
                        "",
                    )
                    st.markdown(f"#### {FIELDS.get(dimension, '贡献对账')}")
                    show_evidence(evidence)
            elif latest and latest["evidence"]:
                show_evidence(latest["evidence"])
            else:
                st.caption("完成查询后可查看指标口径、筛选和 SQL。")
        with reports_tab:
            if latest and latest["sections"]:
                show_reports(latest, session, headers)
            else:
                st.caption("完成查询后可在这里生成并下载报告。")


def main():
    st.set_page_config(page_title="RetailInsight · ChatBI", layout="wide")
    st.html(Path(__file__).with_name("chatbi.css"))
    workspace_page = st.Page(
        show_workspace, title="RetailInsight · ChatBI", url_path="workspace"
    )
    landing_page = st.Page(
        lambda: show_landing_page(workspace_page),
        title="RetailInsight",
        url_path="start",
        default=True,
    )
    nav = st.navigation([landing_page, workspace_page], position="hidden")
    nav.run()


if __name__ == "__main__":
    main()

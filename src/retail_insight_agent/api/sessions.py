import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from hmac import compare_digest
from itertools import pairwise
from secrets import token_urlsafe
from sqlite3 import Error as SQLiteError
from threading import Lock
from time import monotonic
from uuid import uuid4

from ..agent.provenance import YEAR_REPLY
from ..delivery.models import Artifact, Chart, DataView, DeliveryIssue
from ..delivery.views import analysis_view, query_view
from ..query.language import ANNUAL_VOLATILITY, TOP, _number, normalize
from ..query.models import TimeRange
from .models import (
    ChatResponse,
    ErrorInfo,
    HistoryItem,
    Progress,
    SessionCreated,
    SessionSummary,
)
from .multistep import EXTREMES, POSITIVE_RANK


def _annual_sales_effects(sales_rows, order_rows):
    sales = {year: Decimal(value) for year, value in sales_rows if value is not None}
    orders = {year: Decimal(value) for year, value in order_rows if value}
    years = sorted(sales.keys() & orders.keys())
    lines = []
    for first, last in pairwise(years):
        if int(last) - int(first) != 1:
            continue
        q0, q1 = orders[first], orders[last]
        a0, a1 = sales[first] / q0, sales[last] / q1
        volume = ((q1 - q0) * (a0 + a1) / 2).quantize(Decimal("0.01"))
        delta = sales[last] - sales[first]
        rate = delta - volume
        main = (
            "订单量"
            if abs(volume) > abs(rate)
            else "客单价"
            if abs(rate) > abs(volume)
            else "两者相当"
        )
        lines.append(
            f"{first}→{last} 年：销售额 {delta:+,.2f} BRL，订单量影响 {volume:+,.2f}，"
            f"客单价影响 {rate:+,.2f}，绝对影响较大项为{main}。"
        )
    return (
        "\n".join(
            [
                "按相邻年份平均客单价和平均订单量做对称分解。首尾年份可能只覆盖部分月份。",
                *lines,
            ]
        )
        if lines
        else "相邻年份缺少可用于分解的销售额或非零订单数。"
    )


def _annual_state_swings(rows, limit):
    scopes = {}
    for year, state, amount in rows:
        if amount is not None:
            scopes.setdefault(state, {})[int(year)] = Decimal(amount)
    swings = []
    for state, values in scopes.items():
        changes = [
            (abs(value - values[year - 1]), year, value - values[year - 1])
            for year, value in values.items()
            if year - 1 in values
        ]
        if changes:
            magnitude, year, delta = max(changes)
            swings.append((magnitude, state, year, delta))
    leaders = sorted(swings, key=lambda item: (-item[0], item[1]))[:limit]
    if not leaders:
        return "没有足够的相邻已覆盖年份用于比较波动。"
    return (
        "按相邻年份销售额变化的最大绝对值排名。只比较两年均有记录的州，首尾可能是部分年份。\n"
        + "\n".join(
            f"{state}：{year - 1}→{year} 年变化 {delta:+,.2f} BRL"
            for _, state, year, delta in leaders
        )
    )


@dataclass
class Session:
    token: str
    last_used: float = field(default_factory=monotonic)
    history: OrderedDict[str, HistoryItem] = field(default_factory=OrderedDict)
    title: str = ""
    active: str | None = None
    resolved_message: str | None = None
    pending_question: str | None = None


def present(
    request_id, result, make_chart, *, question="", coverage=None
) -> ChatResponse:
    queries, analyses, charts, artifacts = [], [], [], []
    analysis_dimensions = []
    directions = None
    message = normalize(question)
    both = bool(EXTREMES.search(message))
    focused = None
    definition = None
    for record in result.tool_call_records:
        payload = result.results.get(record.result_ref)
        if payload is None:
            continue
        if record.tool_name == "query_data":
            queries.append(query_view(payload))
            if record.step_id == result.focus_step_id:
                focused = queries[-1]
        elif record.tool_name == "analyze_metric_change":
            analyses.append(analysis_view(payload))
            analysis_dimensions.append(payload["request"]["dimension"])
            if payload["groups"] and (both or POSITIVE_RANK.search(message)):
                top = TOP.search(message)
                n = _number(top["n"]) if top else 5
                ordered = sorted(
                    payload["groups"],
                    key=lambda item: (Decimal(item["delta"]), item["member"]),
                )
                positive = [
                    item for item in reversed(ordered) if Decimal(item["delta"]) > 0
                ][:n]
                negative = (
                    [item for item in ordered if Decimal(item["delta"]) < 0][:n]
                    if both
                    else []
                )
                view = analyses[-1]
                view.table.rows = [
                    [item[col] for col in view.table.columns]
                    for item in [*positive, *negative]
                ]
                view.evidence.displayed_groups = len(view.table.rows)
                headings = (
                    [("正向贡献", positive), ("负向贡献", negative)]
                    if both
                    else [("正向贡献", positive)]
                )
                directions = "\n".join(
                    label
                    + "："
                    + (
                        "、".join(
                            f"{item['member']} {Decimal(item['delta']):+,.2f}"
                            for item in groups
                        )
                        or "无"
                    )
                    for label, groups in headings
                )
            if record.step_id == result.focus_step_id:
                focused = analyses[-1]
        elif record.tool_name == "get_metric_definition":
            definition = payload["definition"]
        elif record.tool_name == "create_chart":
            charts.append(Chart.model_validate(payload))
        elif record.tool_name == "export_report":
            artifacts.append(Artifact.model_validate(payload["artifact"]))

    sections = analyses or queries
    main = sections[-1] if sections else None
    chart = charts[-1] if charts else make_chart(main) if main else None
    explanation = (
        definition["definition"] + " " + "；".join(definition["caveats"])
        if definition
        else result.message
    )
    if main and result.status == "success":
        if len(analyses) > 1 and all(view.evidence.reconciliation for view in analyses):
            labels = {
                "customer_state": "买家州",
                "seller_state": "卖家州",
                "product_category": "商品类目",
                "seller_id": "卖家",
            }
            answer = (
                "\n".join(
                    f"{labels.get(dimension, dimension)}对账{'通过' if view.evidence.reconciliation['passed'] else '未通过'}"
                    for dimension, view in zip(
                        analysis_dimensions, analyses, strict=True
                    )
                )
                + f"\n{main.summary}"
            )
        elif not analyses and len(queries) > 1:
            scoped = []
            for view in queries:
                scope = "、".join(str(item["value"]) for item in view.evidence.filters)
                periods = " / ".join(
                    f"[{p['start']}, {p['end']})" for p in view.evidence.time_ranges
                )
                members = (
                    "、".join(str(row[0]) for row in view.table.rows)
                    if (len(view.table.columns) > 1 and len(view.table.rows) <= 10)
                    else ""
                )
                scoped.append(
                    " ".join(
                        part for part in (periods, scope, view.summary, members) if part
                    )
                )
            answer = "\n".join(scoped)
            if {"sales_rank", "orders_rank"} <= {
                record.step_id for record in result.tool_call_records
            } and all(view.table.rows for view in queries):
                sales, orders = [view.table.rows for view in queries]
                sales_first, orders_first = sales[0][0], orders[0][0]
                sales_order_rank = next(
                    (i for i, row in enumerate(orders, 1) if row[0] == sales_first),
                    None,
                )
                orders_sales_rank = next(
                    (i for i, row in enumerate(sales, 1) if row[0] == orders_first),
                    None,
                )
                answer = (
                    f"销售额第一是 {sales_first}，在订单数排名中为第 {sales_order_rank}。"
                    f"订单数第一是 {orders_first}，在销售额排名中为第 {orders_sales_rank}。"
                )
            elif {"annual_sales", "annual_orders"} <= {
                record.step_id for record in result.tool_call_records
            } and len(queries) == 2:
                answer = _annual_sales_effects(
                    queries[0].table.rows, queries[1].table.rows
                )
            elif (
                {"highest_year", "lowest_year"}
                <= {record.step_id for record in result.tool_call_records}
                and len(queries) == 2
                and all(view.table.rows for view in queries)
            ):
                (high_year, high), (low_year, low) = [
                    view.table.rows[0] for view in queries
                ]
                answer = f"最高是 {high_year} 年，{Decimal(high):,.2f} BRL。最低是 {low_year} 年，{Decimal(low):,.2f} BRL。首尾年份可能只覆盖部分月份。"
        else:
            answer = (focused or main).summary
            if ANNUAL_VOLATILITY.search(message) and main.table.columns == [
                "order_year",
                "customer_state",
                "item_sales_amount",
            ]:
                top = re.search(
                    r"波动最大(?:的)?([0-9]+|[一二三四五六七八九十]+)", message
                )
                limit = min(50, _number(top[1])) if top else 5
                answer = _annual_state_swings(main.table.rows, limit)
        if definition:
            answer = f"{explanation}\n{answer}"
    else:
        answer = explanation if main is None else result.message
    if directions and result.status == "success":
        answer += "\n" + directions
    if analyses and result.status == "success" and "同比" in message:
        ranges = analyses[-1].evidence.time_ranges
        if len(ranges) == 2 and all(
            ranges[0][field][5:] == ranges[1][field][5:] for field in ("start", "end")
        ):
            answer += "\n同比使用两个年份共同覆盖的相同月日区间。"
    if (
        coverage
        and result.status == "success"
        and any(
            p["start"] < coverage.start.isoformat()
            or p["end"] > coverage.end.isoformat()
            for view in sections
            for p in view.evidence.time_ranges
        )
    ):
        answer += f"\n部分查询期间超出数仓覆盖范围，仅汇总已有记录。数据覆盖 [{coverage.start}, {coverage.end})。"
    return ChatResponse(
        request_id=request_id,
        status={
            "success": "completed",
            "empty": "completed",
            "error": "failed",
            "needs_clarification": "needs_clarification",
        }[result.status],
        answer=answer,
        summary=main.summary if main else explanation,
        table=main.table if main else None,
        chart=chart,
        evidence=main.evidence if main else None,
        sections=sections,
        artifacts=artifacts,
        task_progress=[
            Progress(
                step=record.tool_name,
                status=record.status,
                elapsed_ms=record.elapsed_ms,
            )
            for record in result.tool_call_records
        ],
        error=ErrorInfo(code=result.error.category, message=result.message)
        if result.error
        else None,
    )


class Sessions:
    def __init__(
        self,
        agent,
        make_chart,
        *,
        max_sessions=32,
        max_turns=12,
        ttl_seconds=3600,
        max_workers=1,
        resolve_follow_up=None,
        store=None,
        coordinator=None,
    ):
        self.agent = agent
        self.make_chart = make_chart
        self.resolve_follow_up = resolve_follow_up
        self.store = store
        self.coordinator = coordinator
        self.max_sessions = max_sessions
        self.max_turns = max_turns
        self.ttl_seconds = ttl_seconds
        self.data: dict[str, Session] = {}
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)), thread_name_prefix="chatbi"
        )
        if self.store is not None:
            for item in self.store.load_all():
                if not item["history"]:
                    continue
                history_map: OrderedDict[str, HistoryItem] = OrderedDict()
                for entry in item["history"]:
                    history_map[entry.response.request_id] = entry
                self.data[item["session_id"]] = Session(
                    token=item["session_token"],
                    history=history_map,
                    title=item["title"],
                )

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        if self.coordinator is not None:
            self.coordinator.close()

    def _expired(self, session: Session, now: float) -> bool:
        if self.coordinator is not None:
            return False
        if self.store is not None and session.history:
            return False
        ttl = self.ttl_seconds if session.history else min(self.ttl_seconds, 300)
        return session.active is None and now - session.last_used >= ttl

    def create(self) -> SessionCreated:
        identifier, token = uuid4().hex, token_urlsafe(32)
        if self.coordinator is not None:
            self.coordinator.create_session(identifier, token)
            with self.lock:
                self.data[identifier] = Session(token)
            return SessionCreated(session_id=identifier, session_token=token)
        with self.lock:
            now = monotonic()
            for key in list(self.data):
                entry = self.data[key]
                if self._expired(entry, now):
                    del self.data[key]
            if len(self.data) >= self.max_sessions:
                raise DeliveryIssue(
                    "session_capacity",
                    "服务端会话已满。请在历史会话中删除不用的会话，或等待闲置会话过期。",
                )
            self.data[identifier] = Session(token)
            return SessionCreated(session_id=identifier, session_token=token)

    def _owned(self, session_id: str, token: str) -> Session:
        if self.coordinator is not None:
            title = self.coordinator.verify_session(session_id, token)
            remote_history = self.coordinator.get_history(session_id)
            with self.lock:
                session = self.data.get(session_id)
                if session is None:
                    session = Session(token=token, title=title)
                    self.data[session_id] = session
                elif title:
                    session.title = title
                if remote_history and not session.active:
                    history_map: OrderedDict[str, HistoryItem] = OrderedDict()
                    for entry in remote_history:
                        history_map[entry.response.request_id] = entry
                    session.history = history_map
                    if remote_history[-1].response.status == "needs_clarification":
                        session.pending_question = remote_history[-1].message
                session.last_used = monotonic()
                return session
        session = self.data.get(session_id)
        if session is None or not compare_digest(
            session.token.encode(), token.encode()
        ):
            raise DeliveryIssue("session_not_found", "会话不存在或凭证无效。")
        if self._expired(session, monotonic()):
            del self.data[session_id]
            raise DeliveryIssue("session_not_found", "会话不存在或凭证无效。")
        session.last_used = monotonic()
        return session

    def authorize(self, session_id: str, token: str) -> None:
        if self.coordinator is not None:
            self._owned(session_id, token)
            return
        with self.lock:
            self._owned(session_id, token)

    def delete(self, session_id: str, token: str) -> None:
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            if self.coordinator.is_session_busy(session_id):
                raise DeliveryIssue("session_busy", "请等查询完成后再删除此会话。")
            with self.lock:
                if session.active:
                    raise DeliveryIssue("session_busy", "请等查询完成后再删除此会话。")
                if session.history:
                    try:
                        self.agent.delete_session(session_id)
                    except SQLiteError as error:
                        raise DeliveryIssue(
                            "session_delete_failed", "暂时无法删除会话，请稍后重试。"
                        ) from error
                if self.store is not None:
                    self.store.delete_session(session_id)
                self.coordinator.delete_session(session_id)
                self.data.pop(session_id, None)
            return
        with self.lock:
            session = self._owned(session_id, token)
            if session.active:
                raise DeliveryIssue("session_busy", "请等查询完成后再删除此会话。")
            # SQLite saver uses its own lock. The session stays authorized if deletion fails.
            if session.history:
                try:
                    self.agent.delete_session(session_id)
                except SQLiteError as error:
                    raise DeliveryIssue(
                        "session_delete_failed", "暂时无法删除会话，请稍后重试。"
                    ) from error
            if self.store is not None:
                self.store.delete_session(session_id)
            del self.data[session_id]

    def list_saved(self) -> list[SessionSummary]:
        if self.store is None:
            return []
        with self.lock:
            result = []
            for session_id, session in self.data.items():
                if not session.history:
                    continue
                first_msg = " ".join(
                    next(iter(session.history.values())).message.split()
                )
                default_title = (
                    f"{first_msg[:22]}…" if len(first_msg) > 22 else first_msg
                )
                result.append(
                    SessionSummary(
                        session_id=session_id,
                        session_token=session.token,
                        title=session.title or default_title,
                    )
                )
            return result

    def rename(self, session_id: str, token: str, title: str) -> None:
        cleaned = " ".join(title.split())
        if not cleaned:
            return
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            with self.lock:
                session.title = cleaned
                history_items = list(session.history.values())
                session_token = session.token
            self.coordinator.rename_session(session_id, cleaned)
            if self.store is not None and history_items:
                self.store.save_session(session_id, session_token, cleaned, history_items)
            return
        with self.lock:
            session = self._owned(session_id, token)
            session.title = cleaned
            if self.store is not None:
                if session.history:
                    self.store.save_session(
                        session_id, session.token, cleaned, list(session.history.values())
                    )
                else:
                    self.store.rename_session(session_id, cleaned)

    def start(self, session_id: str, token: str, message: str) -> ChatResponse:
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            self.coordinator.enforce_rate_limit("chat:global")
            request_id = uuid4().hex
            self.coordinator.acquire_session_lock(session_id, request_id)
            lease_id = None
            try:
                lease_id = self.coordinator.semaphore.acquire()
                with self.lock:
                    if session.active:
                        raise DeliveryIssue("session_busy", "请等待本轮查询完成。")
                    agent_message, pending_question, initial = self._prepare_turn(
                        session, message, request_id
                    )
                self.coordinator.save_request(session_id, initial)
                self.executor.submit(
                    self._execute,
                    session_id,
                    request_id,
                    agent_message,
                    pending_question,
                    lease_id,
                )
                return initial
            except BaseException:
                with self.lock:
                    if session.active == request_id:
                        session.active = None
                        session.history.pop(request_id, None)
                self.coordinator.semaphore.release(lease_id)
                self.coordinator.release_session_lock(session_id, request_id)
                raise

        with self.lock:
            session = self._owned(session_id, token)
            if session.active:
                raise DeliveryIssue("session_busy", "请等待本轮查询完成。")
            request_id = uuid4().hex
            agent_message, pending_question, initial = self._prepare_turn(
                session, message, request_id
            )
            self.executor.submit(
                self._execute,
                session_id,
                request_id,
                agent_message,
                pending_question,
                None,
            )
            return initial

    def _prepare_turn(
        self, session: Session, message: str, request_id: str
    ) -> tuple[str, str | None, ChatResponse]:
        agent_message = message
        pending_question = None
        if session.history:
            previous = next(reversed(session.history.values()))
            if getattr(self.agent, "uses_model", False):
                if previous.response.status == "needs_clarification":
                    pending_question = session.pending_question
            elif self.resolve_follow_up and previous.response.status in {
                "completed",
                "needs_clarification",
            }:
                agent_message = self.resolve_follow_up(
                    session.resolved_message or previous.message, message
                )
        session.resolved_message = agent_message if agent_message != message else None
        initial = ChatResponse(
            request_id=request_id,
            status="running",
            task_progress=[Progress(step="queued", status="running")],
        )
        session.history[request_id] = HistoryItem(message=message, response=initial)
        session.active = request_id
        while len(session.history) > self.max_turns:
            session.history.popitem(last=False)
        return agent_message, pending_question, initial

    def _execute(
        self,
        session_id: str,
        request_id: str,
        message: str,
        pending_question: str | None,
        lease_id: str | None = None,
    ) -> None:
        stages = {}

        def progress(step, status, elapsed_ms=None):
            with self.lock:
                job = self.data[session_id].history[request_id]
                stages[step] = Progress(
                    step=step.split(":")[0], status=status, elapsed_ms=elapsed_ms
                )
                job.response = job.response.model_copy(
                    update={"task_progress": list(stages.values())}
                )
                snapshot = job.response
            if self.coordinator is not None:
                self.coordinator.save_request(session_id, snapshot)

        try:
            try:
                progress("parse_request", "running")
                kwargs = (
                    {"pending_question": pending_question} if pending_question else {}
                )
                result = self.agent.run(
                    session_id, message, on_progress=progress, **kwargs
                )
                planner = getattr(
                    getattr(self.agent, "workflow", None), "planner", None
                )
                coverage = getattr(planner, "dataset_range", None)
                response = present(
                    request_id,
                    result,
                    self.make_chart,
                    question=message,
                    coverage=coverage if isinstance(coverage, TimeRange) else None,
                )
                initial = stages.pop("parse_request", None)
                if initial:
                    stages = {
                        "parse_request": initial.model_copy(
                            update={"status": "success"}
                        ),
                        **stages,
                    }
                final_status = "error" if response.status == "failed" else "success"
                recorded = [
                    item.model_copy(update={"status": final_status})
                    if item.status == "running"
                    else item
                    for item in stages.values()
                ]
                response.task_progress = (
                    recorded
                    if any(":" in key for key in stages)
                    else [*recorded, *response.task_progress]
                )
            except Exception:  # noqa: BLE001 - never return adapter internals to the client
                response = ChatResponse(
                    request_id=request_id,
                    status="failed",
                    answer="查询执行失败。",
                    error=ErrorInfo(code="execution_failed", message="查询执行失败。"),
                )
            with self.lock:
                session = self.data[session_id]
                session.history[request_id].response = response
                if response.status == "needs_clarification":
                    session.pending_question = (
                        pending_question
                        if pending_question and YEAR_REPLY.fullmatch(normalize(message))
                        else message
                    )
                else:
                    session.pending_question = None
                session.active = None
                session.last_used = monotonic()
                if not session.title and session.history:
                    first_msg = " ".join(
                        next(iter(session.history.values())).message.split()
                    )
                    session.title = (
                        f"{first_msg[:22]}…" if len(first_msg) > 22 else first_msg
                    )
                history_items = list(session.history.values())
                session_token = session.token
                session_title = session.title
            if self.coordinator is not None:
                self.coordinator.save_request(session_id, response)
                self.coordinator.save_history(
                    session_id, history_items, self.max_turns
                )
            if self.store is not None:
                self.store.save_session(
                    session_id,
                    session_token,
                    session_title,
                    history_items,
                )
        finally:
            if self.coordinator is not None:
                self.coordinator.semaphore.release(lease_id)
                self.coordinator.release_session_lock(session_id, request_id)

    def history(self, session_id: str, token: str) -> list[HistoryItem]:
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            remote = self.coordinator.get_history(session_id)
            if remote:
                return remote
            with self.lock:
                return list(session.history.values())
        with self.lock:
            return list(self._owned(session_id, token).history.values())

    def get(self, session_id: str, token: str, request_id: str) -> ChatResponse:
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            with self.lock:
                entry = session.history.get(request_id)
            if entry is not None and entry.response.status != "running":
                return entry.response
            remote = self.coordinator.get_request(session_id, request_id)
            if remote is not None:
                return remote
            if entry is not None:
                return entry.response
            raise DeliveryIssue("request_not_found", "请求不存在。")
        with self.lock:
            entry = self._owned(session_id, token).history.get(request_id)
            if entry is None:
                raise DeliveryIssue("request_not_found", "请求不存在。")
            return entry.response

    def report_source(self, session_id: str, token: str, request_id: str) -> DataView:
        response = self.get(session_id, token, request_id)
        if response.status != "completed" or not response.sections:
            raise DeliveryIssue("no_report_source", "此请求没有可导出的已完成结果。")
        return response.sections[-1]

    def append_artifact(
        self, session_id: str, token: str, request_id: str, artifact: Artifact
    ) -> None:
        if self.coordinator is not None:
            session = self._owned(session_id, token)
            updated_response = None
            history_items = None
            session_token = ""
            session_title = ""
            with self.lock:
                item = session.history.get(request_id)
                if item is not None:
                    item.response = item.response.model_copy(
                        update={"artifacts": [*item.response.artifacts, artifact]}
                    )
                    updated_response = item.response
                    history_items = list(session.history.values())
                    session_token = session.token
                    session_title = session.title
            if updated_response is not None and history_items is not None:
                self.coordinator.save_request(session_id, updated_response)
                self.coordinator.save_history(
                    session_id, history_items, self.max_turns
                )
                if self.store is not None:
                    self.store.save_session(
                        session_id, session_token, session_title, history_items
                    )
            return
        with self.lock:
            session = self._owned(session_id, token)
            item = session.history.get(request_id)
            if item is not None:
                item.response = item.response.model_copy(
                    update={"artifacts": [*item.response.artifacts, artifact]}
                )
                if self.store is not None:
                    self.store.save_session(
                        session_id,
                        session.token,
                        session.title,
                        list(session.history.values()),
                    )

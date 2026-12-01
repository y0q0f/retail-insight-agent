"""Store incomplete query scopes and fill explicit calendar replies."""

import re

from ..query.language import (
    DATE,
    ISO_DATE,
    _time,
    interpret_query,
    named_periods,
    normalize,
)
from ..query.models import QueryPlan, StrictModel

YEAR = re.compile(r"([0-9]{4})(?:年(?:的)?)?")


class PendingScope(StrictModel):
    plan: QueryPlan
    period_fragment: str | None = None
    source_request_id: str | None = None


def period_reply(message: str) -> str | None:
    text = normalize(message).strip("。?!")
    core = text.removesuffix("的")
    if DATE.fullmatch(core) or ISO_DATE.fullmatch(core) or YEAR.fullmatch(text):
        return core
    if any(part.span() == (0, len(core)) for part in named_periods(core)):
        return core
    return None


def pending_scope(message, tools, request_id):
    decision = interpret_query(
        message, tools.metrics, tools.limits.max_rows, partial_time=True
    )
    if not decision.missing_time or decision.plan is None:
        return None
    text = normalize(message)
    token = DATE.search(text)
    return PendingScope(
        plan=decision.plan,
        period_fragment=token[0] if token else None,
        source_request_id=request_id,
    )


def fill_period(scope: PendingScope, reply: str) -> QueryPlan | None:
    if year := YEAR.fullmatch(reply):
        reply = f"{year[1]}年{scope.period_fragment or ''}"
    try:
        return scope.plan.model_copy(update={"time_range": _time(reply)})
    except (ValueError, OverflowError):
        return None

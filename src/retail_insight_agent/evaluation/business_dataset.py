"""Phase 08-A input catalog and independently authored acceptance contracts."""

import json
import re
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .reference import ReferenceQuery, execute_reference, reference_change

Category = Literal[
    "BAS",
    "FLT",
    "RNK",
    "GRP",
    "CTX",
    "CMP",
    "CTR",
    "CHT",
    "EXP",
    "KNO",
    "CLR",
    "UNS",
    "EDG",
    "MUL",
    "SES",
]
Behavior = Literal["success", "empty", "clarify", "reject", "partial", "blocked"]
Metric = Literal["item_sales_amount", "completed_order_count", "item_sales_aov"]
Dimension = Literal["customer_state", "product_category", "seller_id"]
Stage = Literal["smoke", "quick", "dev", "core"]
FILES = ("questions.yaml", "acceptance.yaml", "reference_rules.yaml", "manifest.json")
CASE_ID = re.compile(r"[A-Z]{3}-0[1-8]")
UTTERANCE = re.compile(r"[\u3400-\u9fff]")


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Utterance(CatalogModel):
    message: str = Field(min_length=1, max_length=2000)
    session: Literal["primary", "other"] = "primary"

    @model_validator(mode="after")
    def natural_language(self):
        if (
            not UTTERANCE.search(self.message)
            or self.message.lstrip().startswith(("{", "[", "```"))
            or "{{" in self.message
        ):
            raise ValueError("Expected a literal human utterance")
        return self


class Scope(CatalogModel):
    period: str
    metric: Metric
    dimensions: list[Dimension]
    filters: dict[Dimension, str | list[str] | dict[Literal["ne"], str]]
    limit: int | None = Field(ge=1, le=500)
    sort: Literal["desc", "asc"] | None


class AnalysisContract(CatalogModel):
    dimension: Dimension | None
    top_n: int | None
    unsupported: bool
    roles: list[
        Literal["baseline_total", "current_total", "baseline_groups", "current_groups"]
    ]


class ChartContract(CatalogModel):
    kind: Literal["bar", "line"]
    x_field: str
    y_field: str
    status: Literal["success", "empty"] = "success"


class InheritanceContract(CatalogModel):
    keep: list[str]
    change: list[str]


class Contract(CatalogModel):
    behavior: Behavior
    route: Literal["short", "multi", "definition", "clarify", "reset"]
    queries: list[Scope]
    tools: list[str] | None = None
    metric: Metric | None = None
    analysis: AnalysisContract | None = None
    chart: ChartContract | None = None
    reports: list[Literal["xlsx", "pdf"]] = Field(default_factory=list)
    inheritance: InheritanceContract | None = None
    terms: list[str] = Field(default_factory=list)
    reason: str | None = None
    error: str | None = None
    surface: Literal["chat", "capability", "fault"] = "chat"

    @model_validator(mode="after")
    def validate_behavior(self):
        if self.behavior == "blocked" and (self.surface == "chat" or not self.reason):
            raise ValueError("Blocked turns require a documented capability or fixture")
        if self.behavior in {"clarify", "reject"} and (
            self.queries or not self.terms and not self.error
        ):
            raise ValueError(
                "Negative cases require reason assertions and no result oracle"
            )
        if self.analysis and len(self.analysis.roles) != len(self.queries):
            raise ValueError(
                "Each analysis role requires an independent reference scope"
            )
        return self

    @property
    def tool_order(self) -> list[str]:
        if self.tools is not None:
            return self.tools
        return [
            *(["retrieve_knowledge"] if self.route == "short" and self.queries else []),
            *(["query_data"] * len(self.queries)),
            *(["analyze_metric_change"] if self.analysis else []),
            *(["create_chart"] if self.chart else []),
            *(["export_report"] * len(self.reports)),
        ]


class BusinessCase(CatalogModel):
    case_id: str
    category: Category
    split: Literal["dev", "holdout"]
    inputs: list[Utterance]
    expected: list[Contract]


class Catalog:
    def __init__(self, folder: Path, *, development_only: bool = False):
        self.folder = folder
        self.development_only = development_only
        self.manifest = json.loads(
            (folder / "manifest.json").read_text(encoding="utf-8")
        )
        phrases = self._yaml("questions")
        acceptance = self._yaml("acceptance")
        self.rules = self._yaml("reference_rules")
        if phrases.keys() != acceptance.keys():
            raise ValueError("Question and acceptance case IDs differ")
        self.cases = []
        for case_id, utterances in phrases.items():
            if not CASE_ID.fullmatch(case_id) or not isinstance(utterances, list):
                raise ValueError(f"Invalid case ID or turns: {case_id}")
            category, suffix = case_id.split("-")
            case = BusinessCase(
                case_id=case_id,
                category=category,
                split="holdout"
                if suffix in self.manifest["holdout_suffixes"]
                else "dev",
                inputs=[
                    Utterance.model_validate(
                        {"message": line} if isinstance(line, str) else line
                    )
                    for line in utterances
                ],
                expected=[
                    Contract.model_validate(contract)
                    for contract in acceptance[case_id]
                ],
            )
            if not case.inputs or len(case.inputs) != len(case.expected):
                raise ValueError(f"Mismatched turns: {case_id}")
            self.cases.append(case)
        distribution = Counter((case.category, case.split) for case in self.cases)
        shape = (15, {6}, 90) if development_only else (30, {2, 6}, 120)
        if (len(distribution), set(distribution.values()), len(self.cases)) != shape:
            raise ValueError(
                "Expected 15 categories with the declared development and holdout split"
            )
        for stage, count in (("smoke", 5), ("quick", 20)):
            selection = self.select(stage)
            if len(selection) != count or any(
                case.split != "dev" for case in selection
            ):
                raise ValueError(f"Invalid {stage} selection")
        if not set(self.manifest["smoke"]) <= set(self.manifest["quick"]):
            raise ValueError("Quick regression must include smoke")

    def _yaml(self, name: str):
        path = self.folder / f"{name}.yaml"
        if not self.development_only or name not in {"questions", "acceptance"}:
            return yaml.safe_load(path.read_text(encoding="utf-8"))
        selected = []
        include = False
        sealed = {
            suffix.encode("ascii") for suffix in self.manifest["holdout_suffixes"]
        }
        with path.open("rb") as stream:
            for line in stream:
                if header := re.match(rb"^([A-Z]{3}-0[1-8]):", line):
                    include = header[1][-2:] not in sealed
                if include:
                    selected.append(line)
        return yaml.safe_load(b"".join(selected))

    def dataset_hashes(self) -> dict[str, str]:
        return {
            name: sha256((self.folder / name).read_bytes()).hexdigest()
            for name in FILES
        }

    def select(self, stage: Stage, *, case_id: str | None = None) -> list[BusinessCase]:
        if stage == "core" and self.development_only:
            raise ValueError("Holdout is sealed for this run")
        if stage in ("smoke", "quick"):
            ids = self.manifest[stage]
            by_id = {case.case_id: case for case in self.cases}
            selected = [by_id[identifier] for identifier in ids]
        else:
            selected = [
                case for case in self.cases if stage == "core" or case.split == "dev"
            ]
        matched = [
            case for case in selected if case_id is None or case_id == case.case_id
        ]
        if not matched:
            raise ValueError("Case is not in the selected split")
        return matched

    def dates(self, scope: Scope) -> dict[str, str]:
        start, end = self.manifest["periods"][scope.period]
        return {"start": start, "end": end}


def filters(scope: Scope) -> list[dict]:
    return [
        {
            "field": name,
            "operator": "in"
            if isinstance(value, list)
            else "ne"
            if isinstance(value, dict)
            else "eq",
            "value": value["ne"] if isinstance(value, dict) else value,
        }
        for name, value in scope.filters.items()
    ]


def _reference_query(catalog: Catalog, scope: Scope) -> ReferenceQuery:
    rules = catalog.rules
    dimensions = rules["dimensions"]
    projected = [f"{dimensions[name]} AS {name}" for name in scope.dimensions]
    projected.append(f"{rules['metrics'][scope.metric]} AS {scope.metric}")
    conditions = [rules["where"]]
    dates = catalog.dates(scope)
    params = [rules["status"], dates["start"], dates["end"]]
    for clause in filters(scope):
        field, operator, value = clause["field"], clause["operator"], clause["value"]
        if operator == "in":
            marks = ", ".join("?" for _ in value)
            conditions.append(f"{dimensions[field]} IN ({marks})")
            params.extend(value)
        else:
            relation = "<>" if operator == "ne" else "="
            conditions.append(f"{dimensions[field]} {relation} ?")
            params.append(value)
    sql = [
        f"SELECT {', '.join(projected)}",
        rules["from"].strip(),
        f"WHERE {' AND '.join(conditions)}",
    ]
    if scope.dimensions:
        sql.append(
            "GROUP BY " + ", ".join(dimensions[name] for name in scope.dimensions)
        )
    order = [f"{scope.metric} {scope.sort.upper()} NULLS LAST"] if scope.sort else []
    order.extend(f"{name} ASC NULLS LAST" for name in scope.dimensions)
    if order:
        sql.append(f"ORDER BY {', '.join(order)}")
    if scope.limit is not None:
        sql.append("LIMIT ?")
        params.append(scope.limit)
    tolerance = Decimal(".000001") if scope.metric == "item_sales_aov" else Decimal(0)
    return ReferenceQuery("\n".join(sql), tuple(params), (scope.metric,), tolerance)


def build_reference(catalog: Catalog, database: Path) -> dict:
    queries = {}
    analyses = {}
    for case in catalog.cases:
        for index, turn in enumerate(case.expected, 1):
            key = f"{case.case_id}/{index}"
            if turn.analysis:
                analyses[key] = turn.analysis
            for sequence, query in enumerate(turn.queries, 1):
                queries[f"{key}/{sequence}"] = _reference_query(catalog, query)
    results = execute_reference(
        database, queries, expected_sha256=catalog.manifest["warehouse_sha256"]
    )
    changes = {}
    for key, spec in analyses.items():
        by_role = {
            role: results[f"{key}/{sequence}"]
            for sequence, role in enumerate(spec.roles, 1)
        }
        groups = (
            (by_role["baseline_groups"], by_role["current_groups"])
            if "baseline_groups" in by_role
            else None
        )
        changes[key] = reference_change(
            by_role["baseline_total"],
            by_role["current_total"],
            by_member=groups,
            top_n=spec.top_n,
            unsupported=spec.unsupported,
        )
    return {
        "version": catalog.manifest["version"],
        "sources": catalog.dataset_hashes(),
        "database_sha256": catalog.manifest["warehouse_sha256"],
        "queries": results,
        "analyses": changes,
    }

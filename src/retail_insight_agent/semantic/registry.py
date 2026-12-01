from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .schema_extractor import Model

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CompilerKey = Literal[
    "sum_item_price",
    "count_distinct_order",
    "count_distinct_customer",
    "item_sales_per_order",
    "sum_freight_value",
    "sum_gross_gmv",
    "freight_share_of_gmv",
    "freight_per_order",
    "count_order_items",
]
COUNT_DISTINCT_FIELDS = {
    "count_distinct_order": "order_id",
    "count_distinct_customer": "customer_unique_id",
}
INPUTS = {
    "sum_item_price": ("price",),
    "item_sales_per_order": ("price", "order_id"),
    "sum_freight_value": ("freight_value",),
    "sum_gross_gmv": ("price", "freight_value"),
    "freight_share_of_gmv": ("price", "freight_value"),
    "freight_per_order": ("freight_value", "order_id"),
    "count_order_items": ("order_id",),
    **{operation: (field,) for operation, field in COUNT_DISTINCT_FIELDS.items()},
}


class UniqueLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        mapping = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in mapping:
                raise ValueError(f"Invalid or duplicate YAML key: {key!r}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def read_yaml(path: Path):
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader)
    except (yaml.YAMLError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Metric(Metadata):
    metric_id: Text
    display_name: Text
    description: Text
    compiler_key: CompilerKey
    source_model: Text
    time_column: Text
    default_filters: dict[Text, Text] = Field(min_length=1)
    allowed_dimensions: list[Text]
    contribution_dimensions: list[Text] = Field(default_factory=list)
    related_models: dict[Text, list[Text]]
    unit: Text
    caveats: list[Text] = Field(min_length=1)
    aliases: list[Text] = Field(min_length=1)
    version: int = Field(ge=1)
    sources: list[Text] = Field(min_length=1)


class Relationship(Metadata):
    relationship_id: Text
    left_model: Text
    left_column: Text
    right_model: Text
    right_column: Text
    cardinality: Literal["many_to_one", "many_to_zero_or_one"]
    join_type: Literal["inner", "left"]
    sources: list[Text] = Field(min_length=1)


def require_model(catalog: dict[str, Model], name: str, fields=()) -> Model:
    if name not in catalog:
        raise ValueError(f"Unknown model: {name}")
    model = catalog[name]
    missing = set(fields) - model.columns.keys()
    if missing:
        raise ValueError(f"{name}: unknown fields {', '.join(sorted(missing))}")
    return model


def load_registry(root: Path, catalog: dict[str, Model]):
    metrics = {}
    paths = sorted((root / "config/metrics").glob("*.yaml"))
    if not paths:
        raise ValueError("No metric YAML found in config/metrics")
    for path in paths:
        metric = Metric.model_validate(read_yaml(path))
        if metric.metric_id in metrics:
            raise ValueError(f"Duplicate metric ID: {metric.metric_id}")
        if not set(metric.contribution_dimensions) <= set(metric.allowed_dimensions):
            raise ValueError(
                f"{metric.metric_id}: contribution dimensions must be query dimensions"
            )
        require_model(
            catalog,
            metric.source_model,
            (
                metric.time_column,
                *metric.default_filters,
                *metric.allowed_dimensions,
                *INPUTS[metric.compiler_key],
            ),
        )
        for model, fields in metric.related_models.items():
            require_model(catalog, model, fields)
        metrics[metric.metric_id] = (metric, path.relative_to(root).as_posix())

    path = root / "config/relationships.yaml"
    raw_relationships = read_yaml(path)
    if not isinstance(raw_relationships, list) or not raw_relationships:
        raise ValueError(f"{path}: expected a non-empty relationship list")
    relationships = {}
    for entry in raw_relationships:
        relationship = Relationship.model_validate(entry)
        if relationship.relationship_id in relationships:
            raise ValueError(
                f"Duplicate relationship ID: {relationship.relationship_id}"
            )
        left = require_model(
            catalog, relationship.left_model, [relationship.left_column]
        )
        right = require_model(
            catalog, relationship.right_model, [relationship.right_column]
        )
        if (
            left.columns[relationship.left_column]
            != right.columns[relationship.right_column]
        ):
            raise ValueError(
                f"{relationship.relationship_id}: incompatible join field types"
            )
        if (relationship.right_column,) not in (right.primary_key, right.logical_key):
            raise ValueError(
                f"{relationship.relationship_id}: right side needs a unique key"
            )
        relationships[relationship.relationship_id] = relationship
    return metrics, relationships

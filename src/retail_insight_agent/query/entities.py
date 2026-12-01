"""Resolve category labels against the warehouse's Olist translation dictionary."""

import re
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import duckdb

from ..semantic.schema_extractor import open_catalog
from .language import CATEGORY_ALIASES, CATEGORY_CODE, CATEGORY_FAMILIES, normalize


class EntityDictionary:
    """A bounded, lazy metadata read; no model-generated SQL enters this path."""

    def __init__(self, database: Path):
        self.database = database
        self.labels: dict[str, set[str]] | None = None

    def _read_labels(self) -> dict[str, set[str]]:
        try:
            with closing(open_catalog(self.database)) as catalog:
                rows = catalog.execute("""
                    SELECT product_category_name, product_category_name_english
                    FROM ods.category_translation
                    WHERE product_category_name_english IS NOT NULL
                    LIMIT 513
                """).fetchall()
        except (duckdb.Error, OSError) as error:
            raise RuntimeError("商品类目字典不可用。") from error
        if not 0 < len(rows) <= 512:
            raise RuntimeError("商品类目字典为空或超出范围。")
        labels = defaultdict(set)
        codes = {standard for _, standard in rows}
        for original, standard in rows:
            for label in (original, standard, standard.replace("_", " ")):
                labels[normalize(label)].add(standard)
        for label, code in CATEGORY_ALIASES.items():
            if code in codes:
                labels[normalize(label)].add(code)
        for label, values in CATEGORY_FAMILIES.items():
            if set(values) <= codes:
                labels[normalize(label)].update(values)
        for label in ("unknown", "缺失类目", "未知类目", "未分类商品", "已知类目"):
            labels[label].add("UNKNOWN")
        return dict(labels)

    def categories(self, message: str) -> list[tuple[str, str]]:
        if self.labels is None:
            self.labels = self._read_labels()
        labels = self.labels
        matches = []
        for found in CATEGORY_CODE.finditer(message):
            if found[1] not in labels:
                raise ValueError("该商品类目代码不在字典中，请确认类目。")
        if re.search(
            r"(?:只看|只查|仅看|筛选)(?:(?!州|卖家|，|。).){1,20}(?:类目|类别)", message
        ) and not any(label in message for label in labels):
            raise ValueError("请提供可识别的商品类目名称或代码。")
        for label in sorted(labels, key=len, reverse=True):
            if label.isascii():
                match = re.search(
                    rf"(?<![a-z0-9_]){re.escape(label)}(?![a-z0-9_])", message
                )
                position = match.start() if match else -1
            else:
                position = message.find(label)
            if position < 0 or any(
                start <= position and position + len(label) <= start + len(prior)
                for start, prior, _ in matches
            ):
                continue
            values = labels[label]
            if len(values) != 1 and label not in CATEGORY_FAMILIES:
                raise ValueError("该类目名称有多个匹配，请提供唯一类目代码。")
            matches.extend((position, label, code) for code in sorted(values))
        return [(label, code) for _, label, code in sorted(matches)]

    def confirm_sellers(self, sellers: list[str]) -> None:
        try:
            with closing(open_catalog(self.database)) as catalog:
                rows = catalog.execute(
                    "SELECT seller_id FROM ods.sellers WHERE seller_id IN (SELECT unnest(?))",
                    [sellers],
                ).fetchall()
        except (duckdb.Error, OSError) as error:
            raise RuntimeError("卖家字典不可用。") from error
        if {row[0] for row in rows} != set(sellers):
            raise ValueError("卖家编号不在字典中，请确认编号。")

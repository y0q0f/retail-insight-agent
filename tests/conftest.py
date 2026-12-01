import csv

import pytest

from retail_insight_agent.data.readers import SOURCES


@pytest.fixture
def synthetic_olist(tmp_path):
    raw_dir = tmp_path / "synthetic_olist"
    raw_dir.mkdir()
    rows = {
        "orders": [
            ("o1", "c1", "delivered", "2018-06-30 23:59:59"),
            ("o2", "c1", "delivered", "2018-07-01 00:00:00"),
            ("o3", "c2", "canceled", "2018-07-15 10:00:00"),
            ("o4", "c2", "delivered", "2018-08-01 00:00:00"),
        ],
        "order_items": [
            ("o1", 1, "p1", "s1", "10.10", "3"),
            ("o2", 1, "p1", "s1", "20.20", "8.01"),
            ("o2", 2, "p2", "s1", "30.30", "5"),
            ("o2", 3, "p3", "s2", "40.40", "6"),
            ("o3", 1, "p2", "s2", "500.00", "25"),
            ("o4", 1, "p1", "s2", "100.00", "10"),
        ],
        "customers": [("c1", "unique1", "SP"), ("c2", "unique2", "RJ")],
        "products": [("p1", "moveis"), ("p2", ""), ("p3", "sem_traducao")],
        "sellers": [("s1", "PR"), ("s2", "RJ")],
        "category_translation": [("moveis", "furniture")],
    }
    for source in SOURCES:
        with (raw_dir / source.filename).open(
            "w", newline="", encoding="utf-8"
        ) as stream:
            writer = csv.writer(stream)
            writer.writerow(source.columns)
            writer.writerows(rows[source.table])
    return raw_dir

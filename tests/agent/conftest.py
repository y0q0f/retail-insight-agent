from pathlib import Path

import pytest

from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view
from retail_insight_agent.semantic.indexer import rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def dependencies(synthetic_olist, tmp_path):
    warehouse = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, warehouse, synthetic=True)
    database = warehouse / DATABASE_NAME
    install_query_view(database)
    index = tmp_path / "index"
    rebuild_index(database, ROOT, index)
    return QueryTools(database, ROOT), Retriever(index)

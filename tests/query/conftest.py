from pathlib import Path

import pytest

from retail_insight_agent.data.warehouse import DATABASE_NAME, build_warehouse
from retail_insight_agent.query import QueryTools
from retail_insight_agent.query.views import install_query_view

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def query_warehouse(synthetic_olist, tmp_path):
    directory = tmp_path / "warehouse"
    build_warehouse(synthetic_olist, directory, synthetic=True)
    database = directory / DATABASE_NAME
    install_query_view(database)
    return database


@pytest.fixture
def query_tools(query_warehouse):
    return QueryTools(query_warehouse, ROOT)

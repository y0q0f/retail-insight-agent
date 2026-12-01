import os
from contextlib import ExitStack, closing, contextmanager
from datetime import timedelta
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from ..agent import AgentLimits, open_agent
from ..delivery.artifacts import ArtifactStore
from ..delivery.charts import create_chart
from ..evaluation.provider_pilot import ProviderPlanner
from ..query import QueryTools
from ..query.entities import EntityDictionary
from ..query.executor import check_query_view
from ..query.models import TimeRange
from ..query.views import install_query_view
from ..semantic.retriever import Retriever
from ..semantic.schema_extractor import open_catalog
from .application import create_app
from .dashboard import build_dashboard
from .distributed import RedisCoordinator, redis_settings_from_env
from .local_planner import LocalChatPlanner, resolve_query_follow_up
from .multistep import composed_task
from .planner_settings import runtime_provider
from .session_store import SessionMetaStore


@contextmanager
def local_runtime():
    root = Path.cwd()
    index = Path(os.environ.get("RETAIL_INDEX_DIR", root / "data/vector"))
    state = Path(os.environ.get("RETAIL_CHECKPOINT", root / "data/state/chatbi.sqlite"))
    artifacts = ArtifactStore(root)
    configured = runtime_provider()
    redis_settings = redis_settings_from_env()
    local_workers = int(os.environ.get("RETAIL_LOCAL_WORKERS", "1"))
    with ExitStack() as stack:
        coordinator = None
        if redis_settings is not None:
            coordinator = RedisCoordinator(redis_settings)
            coordinator.ping()
            stack.callback(coordinator.close)
        if path := os.environ.get("RETAIL_DATABASE"):
            database = Path(path)
        else:
            source = root / "data/warehouse/retailinsight.duckdb"
            staging = stack.enter_context(TemporaryDirectory(prefix="retail-chatbi-"))
            database = Path(staging) / source.name
            copyfile(source, database)
            install_query_view(database)
        check_query_view(database)
        tools = QueryTools(database, root)
        entities = EntityDictionary(database)
        with closing(open_catalog(database)) as catalog:
            first, last = catalog.execute("""
                SELECT CAST(min(order_purchase_timestamp) AS DATE),
                       CAST(max(order_purchase_timestamp) AS DATE)
                FROM ads.ads_query_order_items WHERE order_status = 'delivered'
            """).fetchone()
        coverage = (
            TimeRange(start=first, end=last + timedelta(days=1))
            if first and last
            else None
        )
        if configured:
            provider, budget = configured
            client = stack.enter_context(provider.client())
            planner = ProviderPlanner(
                client.chat.completions.create,
                provider.model,
                tools.metrics,
                budget,
                qwen_runtime=provider.provider == "qwen",
            )
            planner.compose_task = (
                lambda message, previous, previous_analysis=None: composed_task(
                    message,
                    tools.metrics,
                    tools.limits.max_rows,
                    previous=previous,
                    previous_analysis=previous_analysis,
                    dataset_range=coverage,
                    allow_separate_totals=False,
                    entities=entities,
                )
            )
            planner.interactive_scope = True
            planner.semantic_confirmation = True
            limits = AgentLimits(
                max_steps=8, max_tool_calls=8, max_repairs=0, timeout_seconds=25
            )
        else:
            tools.dataset_coverage = coverage
            planner = LocalChatPlanner(
                tools.metrics,
                tools.limits.max_rows,
                dataset_range=coverage,
                entities=entities,
            )
            limits = AgentLimits(max_steps=10, max_tool_calls=10, max_sql_queries=6)
        agent = stack.enter_context(
            open_agent(
                tools,
                Retriever(index),
                planner,
                checkpoint_path=state,
                limits=limits,
                artifact_store=artifacts,
                local_concurrency=max(1, local_workers),
                distributed_semaphore=(
                    coordinator.gate_semaphore if coordinator is not None else None
                ),
                wal_mode=coordinator is not None,
            )
        )
        yield (
            agent,
            artifacts,
            create_chart,
            {
                "dashboard": build_dashboard(database),
                "session_store": SessionMetaStore(
                    state.with_name("sessions_meta.sqlite")
                ),
                "coordinator": coordinator,
                "max_workers": max(1, local_workers),
            },
        )


app = create_app(local_runtime, resolve_follow_up=resolve_query_follow_up)

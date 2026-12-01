import argparse
import logging
from pathlib import Path

import duckdb

from retail_insight_agent.semantic.indexer import load_embedder, rebuild_index
from retail_insight_agent.semantic.retriever import Retriever

LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a local Schema RAG index.")
    parser.add_argument(
        "--database", type=Path, default=ROOT / "data/warehouse/retailinsight.duckdb"
    )
    parser.add_argument("--index-dir", type=Path, default=ROOT / "data/vector")
    parser.add_argument(
        "--model-dir", type=Path, help="Pre-existing local model snapshot"
    )
    parser.add_argument("--query", help="Run a retrieval smoke query after building")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        embedder = load_embedder(args.model_dir)
        index = rebuild_index(args.database, ROOT, args.index_dir, embedder)
        mode = "hybrid" if index["vector"] else "BM25"
        print(f"Indexed {len(index['documents'])} documents ({mode})")
        if args.query:
            for hit in Retriever(args.index_dir, embedder).search(args.query):
                document = hit.document
                print(
                    f"{hit.rank}. [{document.kind}] {document.doc_id} ({document.source_path})"
                )
    except (OSError, ValueError, duckdb.Error) as error:
        LOGGER.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

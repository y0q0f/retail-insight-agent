import argparse
import logging
from pathlib import Path

import duckdb

from retail_insight_agent.data.warehouse import build_warehouse

LOGGER = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a local DuckDB warehouse from Olist CSVs."
    )
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/olist"))
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument(
        "--synthetic", action="store_true", help="Label sources as synthetic fixtures."
    )
    parser.add_argument(
        "--markdown-profile", type=Path, help="Override the Markdown profile path."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    default_output = Path("data/warehouse")
    if args.synthetic:
        default_output /= "synthetic"
    output_dir = args.output_dir or default_output
    markdown_path = args.markdown_profile
    if markdown_path is None:
        markdown_path = output_dir / "data_profile.md"
        if not args.synthetic and args.output_dir is None:
            markdown_path = Path("docs/data_profile.md")
    try:
        build_warehouse(
            args.raw_dir,
            output_dir,
            synthetic=args.synthetic,
            markdown_path=markdown_path,
        )
    except (OSError, ValueError, duckdb.Error) as error:
        LOGGER.error("%s", error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

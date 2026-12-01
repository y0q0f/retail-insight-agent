import argparse
from pathlib import Path

from retail_insight_agent.query.views import install_query_view


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Install the Phase 03 ADS query view into a local warehouse."
    )
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    install_query_view(args.database)
    print("Installed Phase 03 query view")


if __name__ == "__main__":
    main()

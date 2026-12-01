import fcntl
import json
import logging
import os
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import duckdb

from .quality import reconcile, table_quality, validate_sources
from .readers import SOURCES, read_csv, source_paths
from .transformations import build_models, normalize

LOGGER = logging.getLogger(__name__)
DATABASE_NAME = "retailinsight.duckdb"


def _build_database(
    database: Path, ods_dir: Path, paths: dict[str, Path], profile: dict
) -> None:
    ods_dir.mkdir()
    with closing(duckdb.connect(str(database))) as connection:
        connection.execute("CREATE SCHEMA ods")
        for source in SOURCES:
            path = paths[source.table]
            LOGGER.info("Importing %s", source.filename)
            read_csv(connection, source, path)
            invalid = normalize(connection, source)
            stats = table_quality(connection, source, invalid)
            stats.update(filename=source.filename, csv_bytes=path.stat().st_size)
            profile["sources"][source.table] = stats
            connection.execute(f"DROP TABLE raw_{source.table}")

        validate_sources(connection, profile, SOURCES)
        for source in SOURCES:
            parquet = ods_dir / f"{source.table}.parquet"
            connection.execute(
                f"COPY ods.{source.table} TO ? (FORMAT PARQUET, COMPRESSION ZSTD)",
                [str(parquet)],
            )
            profile["sources"][source.table]["parquet_bytes"] = parquet.stat().st_size
        build_models(connection)
        reconcile(connection, profile)
        connection.execute("CHECKPOINT")


def _markdown_profile(profile: dict) -> str:
    lines = [
        "# Olist 数仓质量报告",
        "",
        f"- 数据来源标记为 `{profile['dataset']}`。",
        f"- DuckDB 大小为 {profile['database_bytes']} 字节。",
        f"- 构建耗时 {profile['build_seconds']:.3f} 秒。",
        f"- UNKNOWN 类目商品行数为 {profile['unknown_category_item_rows']}。",
        "",
        "| 源文件 | 行数 | CSV 字节 | Parquet 字节 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for stats in profile["sources"].values():
        lines.append(
            f"| {stats['filename']} | {stats['rows']} | {stats['csv_bytes']} | "
            f"{stats['parquet_bytes']} |"
        )
    lines += [
        "",
        "## 分层数据量",
        "",
        "| 对象 | 行数 |",
        "| --- | ---: |",
    ]
    for layer, models in profile["layers"].items():
        for name, rows in models.items():
            lines.append(f"| `{layer}.{name}` | {rows} |")
    lines += [
        "",
        "逐字段空值、解析失败、重复键和孤儿外键统计见数仓目录的 `data_profile.json`。",
    ]
    return "\n".join(lines) + "\n"


def _publish(artifacts: list[tuple[Path, Path]]) -> None:
    """Replace the DB last, rolling back auxiliary outputs if publication fails."""
    published = []
    try:
        for staged, target in artifacts[:-1]:
            backup = staged.with_name(f"{staged.name}.previous")
            if target.exists() or target.is_symlink():
                os.replace(target, backup)
            published.append((staged, target, backup))
            os.replace(staged, target)
        os.replace(*artifacts[-1])
    except (OSError, KeyboardInterrupt):
        for staged, target, backup in reversed(published):
            if target.exists() or target.is_symlink():
                os.replace(target, staged)
            if backup.exists() or backup.is_symlink():
                os.replace(backup, target)
        raise


def build_warehouse(
    raw_dir: Path,
    output_dir: Path,
    *,
    synthetic: bool = False,
    markdown_path: Path | None = None,
) -> dict:
    paths = source_paths(raw_dir)
    targets = {
        (output_dir / name).resolve()
        for name in (DATABASE_NAME, "ods", "data_profile.json", ".build.lock")
    }
    if markdown_path is not None:
        markdown_target = markdown_path.resolve()
        if any(
            markdown_target.is_relative_to(target)
            or target.is_relative_to(markdown_target)
            for target in targets
        ):
            raise ValueError("Markdown profile must use a separate output path")
        targets.add(markdown_target)
    raw_locations = {raw_dir.resolve(), *(path.resolve() for path in paths.values())}
    if any(path.is_relative_to(target) for path in raw_locations for target in targets):
        raise ValueError(
            "Warehouse outputs must not replace Olist input files or directories"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / ".build.lock").open("a") as lock, ExitStack() as staging:
        fcntl.flock(lock, fcntl.LOCK_EX)
        file_targets = [output_dir / DATABASE_NAME, output_dir / "data_profile.json"]
        if markdown_path is not None:
            file_targets.append(markdown_path)
        for target in file_targets:
            if target.is_dir():
                raise IsADirectoryError(f"Expected an output file path: {target}")
        started = perf_counter()
        work = Path(
            staging.enter_context(TemporaryDirectory(prefix=".build-", dir=output_dir))
        )
        database = work / DATABASE_NAME
        ods_dir = work / "ods"
        profile = {
            "dataset": "synthetic_fixture" if synthetic else "olist",
            "sources": {},
        }
        _build_database(database, ods_dir, paths, profile)
        profile["database_bytes"] = database.stat().st_size
        profile["build_seconds"] = round(perf_counter() - started, 6)

        report = work / "data_profile.json"
        report.write_text(
            json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        artifacts = [(ods_dir, output_dir / "ods"), (report, output_dir / report.name)]
        if markdown_path is not None:
            markdown_path.parent.mkdir(parents=True, exist_ok=True)
            docs_stage = Path(
                staging.enter_context(
                    TemporaryDirectory(prefix=".profile-", dir=markdown_path.parent)
                )
            )
            staged_markdown = docs_stage / "data_profile.md"
            staged_markdown.write_text(_markdown_profile(profile), encoding="utf-8")
            artifacts.append((staged_markdown, markdown_path))
        artifacts.append((database, output_dir / DATABASE_NAME))
        _publish(artifacts)
        LOGGER.info("Published %s", output_dir / DATABASE_NAME)
        return profile

# Phase 01 开发记录

日期为 2026-11-21。检查了仓库和本地常见下载位置，未找到六份 Olist 原始 CSV。以下构建与数据对账均使用显式标记的合成 fixture。

## 变更

- `src/retail_insight_agent/data/` 实现 CSV 读取、类型转换、ODS Parquet、DWD 商品事实表、DWS 汇总、ADS 视图、数据质量检查与构建发布。
- `scripts/build_warehouse.py` 提供构建入口，输出 DuckDB、Parquet、JSON 和 Markdown 质量报告。
- `tests/` 提供合成 CSV、输入校验、销售额与行数对账、日期边界、重复构建和发布失败回滚测试。
- `pyproject.toml` 和 `uv.lock` 新增 DuckDB 2.0.1、pytest 9.2.0 和 Ruff 0.17.6，pytest 默认从 `tests/` 收集。`.gitignore` 排除数仓产物。README 和数据字典记录建库方式、口径与关联粒度。

## 验收记录

| 命令 | 实际结果 |
| --- | --- |
| `uv --no-cache sync --locked --offline` | 成功，现有 Python 3.12 虚拟环境与锁文件一致 |
| `uv run --no-env-file --no-sync --no-cache pytest -q` | 13 个测试全部通过 |
| `uv run --no-env-file --no-sync --no-cache python scripts/build_warehouse.py --raw-dir <fixture> --output-dir <临时目录> --synthetic` | 构建成功，合成 fixture 的 DWD 为 6 行，已送达商品销售额为 BRL 201.00 |
| `uv run --no-env-file --no-sync --no-cache python scripts/build_warehouse.py` | 缺数据时列出六个必需 CSV，退出码为 1 |
| `uv run --no-env-file --no-sync --no-cache ruff check src/retail_insight_agent/data scripts tests` 和同范围的 `ruff format --check` | 通过 |
| `uv run --no-env-file --no-sync --no-cache ruff check .` | 现有千问脚本存在一处导入排序告警 I001 |
| `git diff --check`、`git check-ignore -v .env data/warehouse/ods/orders.parquet data/warehouse/data_profile.json` | 空白检查通过，列出的本地文件都命中忽略规则 |

测试使用临时目录。本阶段未验证真实 Olist 规模、字段分布和完整构建，未生成真实数据报告。下一阶段若需核对真实 Schema，先放入数据契约规定的六份 CSV，完成全量构建并查看质量报告。本阶段未执行千问脚本或访问 Kaggle。

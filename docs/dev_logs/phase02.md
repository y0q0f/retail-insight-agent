# Phase 02 开发记录

日期为 2026-11-21。

## 数据库与口径核对

复查 Phase 01 的读取、转换、质量检查、仓库发布和数据字典。开始前运行既有测试，13 项通过。使用本机已有的六份 Olist CSV 构建 `data/warehouse/retailinsight.duckdb`。只读 Catalog 确认 15 个对象，其中 4 个为 ADS 视图，未声明物理主键。由 Phase 01 质量检查确认的 ODS 逻辑键与 DWD 商品行逻辑键在索引中单独标明。检查本次真实快照，已送达订单中无缺失商品行的记录。指标注册表中的去重订单数限定在商品明细及请求维度范围。

销售额口径、时间边界与 NULL 规则沿用原有数据契约。业务定义与关联来源列在各 YAML 或 Markdown 文档内。三份固定 SQL 示例在真实 DuckDB 中执行，索引仅收录示例 SQL、示例计划、适用范围与出处。

## 交付

- `config/metrics/` 和 `config/relationships.yaml` 提供三个指标和五条已核对的关联。DuckDB 对象、字段和关联目标键会在构建时校验。
- `knowledge/business_rules/` 和 `knowledge/sql_examples/` 提供来源可追溯的知识文档。
- `src/retail_insight_agent/semantic/` 和 `scripts/build_knowledge_index.py` 提供 Catalog 抽取、索引重建、BM25、元数据过滤、本地 Chroma 和 RRF。无本地模型时仍可完成索引构建与查询。
- `tests/semantic/` 覆盖 YAML 缺字段或重复、错误表和字段、15 个检索问题、SQL 示例数值、模型缺失、Chroma 本地查询及重建。
- Git 和打包规则排除 `src/` 内已有的原始数据副本，Git 规则排除 `data/models/` 和 `data/vector/`。

## 验收

| 验收项 | 实际结果 |
| --- | --- |
| `uv run --no-env-file --no-cache --no-sync python scripts/build_warehouse.py --raw-dir ~/Downloads/olist` | 真实 Olist 数仓构建成功 |
| `uv run --no-env-file --no-cache --no-sync python scripts/build_knowledge_index.py --query '七月各州销售额排行'` | 真实 DuckDB 的知识源构建出 29 份文档，返回州销售 ADS 和对应 SQL 示例 |
| 指定不存在的 `--model-dir` 后运行构建与查询 | 记录模型不可用并成功回退 BM25 |
| `uv run --no-env-file --no-cache --no-sync pytest -q` | 39 项通过。实际本地 Chroma 使用测试向量验证持久化、过滤、RRF、删除失效文档和降级 |
| `UV_NO_ENV_FILE=1 uv --no-cache sync --locked --offline --extra vector` | 通过，ChromaDB 1.5.9 |
| Phase 02 范围 `ruff check` 与 `ruff format --check` | 通过。全仓 Ruff 仍报告既有千问脚本的导入排序问题 I001 |
| `uv build --offline --no-cache` 与归档检查 | sdist 和 wheel 均无原始 CSV |

15 个问题用于回归验证。未做人工相关性标注，因此未计算 Recall@K。已实现功能和库集成测试均可在离线环境执行。

## 真实 Embedding 验证

经用户授权下载 [paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42) 的 PyTorch safetensors 权重、配置及 tokenizer。快照保存在 `data/models/paraphrase-multilingual-MiniLM-L12-v2/`，总大小为 484,798,061 字节。权重的 SHA-256 为 `eaa086f0ffee582aeb45b36e34cdd1fe2d6de2bef61f8a559a1bbc9bd955917b`，与官方公布值一致。分段续传用时 125.91 秒，包含已下载前缀复用和最终校验，初次连接与前缀下载时间另计。

使用 Sentence Transformers 6.3.0 和 PyTorch 2.15.0 在本机 CPU 上运行，设置 `HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`、`OMP_NUM_THREADS=2` 和 `MKL_NUM_THREADS=2`。真实 DuckDB 的 29 份知识文档全部写入 Chroma，向量为 384 维且均通过单位范数检查。新进程重新打开默认索引，确认持久化和混合检索有效。模型、索引和数据库均命中 Git 忽略规则。

| 本机单次小样本测量 | 结果 |
| --- | --- |
| 模型加载，含导入与本地文件指纹计算，首次依赖导入预热后测量 | 2.365 秒 |
| 新索引构建，含读取知识源、编码与写入 Chroma | 0.456 秒 |
| 新进程重新打开索引后的热查询，三个问题各测两次 | 中位数 7.30 ms，范围 7.27–7.41 ms |
| 进程峰值 RSS | 构建 1003.0 MiB，重新打开和查询 919.8 MiB |

州销售额问题命中 `ads.ads_sales_by_state` 第 1，缺失分类问题在规则过滤后命中 `rule:nulls_and_grain` 第 1。客单价问题的 SQL 示例在无过滤检索中排第 1，预期指标文档未进前五。限定 `kind="metric"` 后该指标排第 2，BM25 单路排第 1。这些是冒烟结果，未用于估计整体检索质量。安装模型运行依赖后，39 个 pytest 测试和 Phase 02 范围 Ruff 检查通过。未调用千问或上传数据。

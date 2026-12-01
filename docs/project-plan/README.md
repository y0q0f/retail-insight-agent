# RetailInsight Data Agent｜Codex 开发文档包

这套文档用于在**已经创建好的** `retail-insight-agent`
项目中，分阶段开发一个可复现的电商 Data Agent。

## 项目目标

基于公开 Olist 巴西电商数据，开发一个面向运营分析场景的 ChatBI / Data
Agent，支持自然语言查数、指标口径问答、Schema
RAG、多轮追问、指标对比、维度贡献拆解、SQL 证据展示和自动化评测。

第一版采用**单 Agent + 多个确定性工具**。不为了展示概念而堆
Multi-Agent、Kafka、Flink、Kubernetes 等组件。

## 文档目录

``` text
retailinsight_codex_pack/
├── README.md
├── AGENTS.md
├── 00_MASTER_PLAN.md
├── 10_CODEX_WORKFLOW.md
├── 11_DATASET_AND_DATA_CONTRACT.md
└── phases/
    ├── 00_ENVIRONMENT_AUDIT.md
    ├── 01_DATA_PIPELINE_WAREHOUSE.md
    ├── 02_SEMANTIC_LAYER_SCHEMA_RAG.md
    ├── 03_NL2SQL.md
    ├── 04_LANGGRAPH_AGENT.md
    ├── 05_ATTRIBUTION_REPORTING.md
    ├── 06_API_CHATBI.md
    ├── 07_EVALUATION_OBSERVABILITY.md
    └── 08_HARDENING_RELEASE.md
```

## 放到现有项目

1.  解压压缩包。
2.  将 `AGENTS.md` 复制到
    `retail-insight-agent/AGENTS.md`。若已有同名文件，先比较并合并，不要覆盖。
3.  将
    `00_MASTER_PLAN.md`、`10_CODEX_WORKFLOW.md`、`11_DATASET_AND_DATA_CONTRACT.md`
    和 `phases/` 复制到 `retail-insight-agent/docs/project-plan/`。
4.  在 Codex 中打开现有 `retail-insight-agent` 文件夹。
5.  先让 Codex 阅读根目录 `AGENTS.md` 和
    `docs/project-plan/00_MASTER_PLAN.md`，再执行 Phase 00。

## 当前环境约定

你已经完成项目初始化，当前约定为：

-   macOS Apple Silicon、Python 3.12、uv；
-   已有
    `.venv`、`pyproject.toml`、`uv.lock`、`src/retail_insight_agent/`；
-   根目录已有 `.env`、`.env.example`、`.gitignore`；
-   `.env` 使用
    `LLM_PROVIDER`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`；
-   已安装 `openai` 和 `python-dotenv`，并完成过千问 API 最小调用测试。

**不要重新 `uv init`，不要重建 `.venv`，不要覆盖 `.env`，不要输出 API
Key。** Phase 00 先检查现状，再决定最小修改。

## 推荐开源参考

本项目采用"参考开源架构模式 +
自己实现业务模块"的方式，不直接部署整个大型平台：

-   [LangGraph 官方 SQL Agent 教程（GitHub
    文档源码）](https://github.com/langchain-ai/docs/blob/main/src/oss/langgraph/sql-agent.mdx)：参考专用节点、Schema
    获取、SQL 检查、执行和有限纠错流程。
-   [Wren AI
    架构文档](https://docs.getwren.ai/oss/reference/architecture)：参考显式业务上下文、语义模型、检索记忆、规划、校验和执行分层。
-   [Wren AI MDL
    概念](https://github.com/Canner/WrenAI/blob/main/docs/core/concepts/what_is_mdl.md)：参考把数据结构、语义和业务含义做成可审查、可版本化资产的思路。

不直接部署完整 Wren
AI：它包含独立语义引擎、CLI、连接器等完整组件，对当前单机项目过重。本项目用轻量
YAML 指标注册表、Schema RAG、LangGraph 和 DuckDB
实现核心链路。若直接复用第三方源码，必须检查 LICENSE 并保留相应声明。

## 开发原则

-   一次只让 Codex 实现一个 Phase。
-   每阶段先计划，再编码、测试、验收。
-   Olist 是公开历史数据，不是小米内部数据或真实跨境电商生产数据。
-   数据量、准确率、性能、成本必须实测，不得预先编造。
-   "贡献拆解"是描述性统计，不是因果推断。
-   GitHub 仓库暂不创建、不 Push；项目完成并经你明确授权后再发布。

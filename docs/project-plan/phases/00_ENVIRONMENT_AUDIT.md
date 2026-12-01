# Phase 00｜现有工程与环境核查

## 目标

核查已完成的 Python 3.12、uv、`.env`、`.gitignore`、千问 API smoke test
和 Git 环境。只检查和补缺，不重新初始化项目。

## 先检查

-   当前目录、`pyproject.toml`、`uv.lock`、`src/retail_insight_agent/`。
-   `openai`、`python-dotenv` 是否已列入依赖。
-   `.env.example` 是否包含
    `LLM_PROVIDER`、`LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`（只检查模板，不读取真实
    `.env`）。
-   `.gitignore` 是否忽略
    `.env`、`.venv/`、本地数据、数据库、向量索引、状态库和日志。
-   `.env` 是否被 Git 忽略、是否已经被 Git 跟踪。
-   现有 `test_qwen_api.py` 的位置和运行方式；不得打印密钥。

## 不做

不得执行 `uv init`、删除 `.venv`、重建环境、覆盖 `.env`、调用真实
API、创建 GitHub 仓库或 Push。

## 实施

先输出当前环境清单和风险，再做最小且安全的修复。若 `.env` 已被 Git
跟踪，先报告风险，不要自行改写 Git 历史。保留现有 smoke
test，除非迁移有明确收益且不破坏旧入口。将结果写入
`docs/dev_logs/phase00.md`。

## 验收命令

``` bash
python --version
uv --version
uv sync
uv run python -c "import openai, dotenv; print('imports ok')"
git status --short
git check-ignore -v .env
```

## Codex 任务

请先阅读 `AGENTS.md`、`00_MASTER_PLAN.md` 和本文件。只做 Phase 00
环境核查。不要重新初始化，不要读取/输出 `.env`，不要调用真实 API，不要
Push。报告真实命令输出、发现的问题和最小修复。

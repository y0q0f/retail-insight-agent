# Phase 08｜工程加固与 GitHub 发布准备

## 目标

使 RetailInsight 可复现、可审查、可公开展示。本阶段默认只做本地发布准备，不创建远程仓库、不 Push。

## 工程加固

- 配置集中管理；代码不写死个人 Mac 绝对路径。
- ETL、知识索引、评测和报告生成可重复执行。
- 统一错误码、日志结构、API 响应和工具输出 Schema。
- 检查 Agent 工具预算、超时、有限重试和异常停止逻辑。
- 检查报告文件路径限制、artifact ID 下载权限和文件清理策略。
- 移除未使用依赖前先确认引用。
- README、示例配置和实际命令保持一致。

## 安全检查

- `.env` 未被跟踪、未出现在 Git 历史；`.env.example` 不含真实 Key。
- 原始 CSV、ODS Parquet、DuckDB、Chroma 索引、SQLite 状态库、Embedding 模型缓存、报告产物和日志均未误提交。
- Trace、截图、测试报告和 README 不泄露密钥、个人路径或不必要的用户数据。
- SQL AST、只读连接、表/字段白名单、参数化、超时和结果上限测试通过。
- Agent 无任意 Shell/Python/文件系统/网络执行能力；报告导出只能写入指定目录。
- 若密钥曾进入 Git 历史，先撤销/轮换 Key，再制定历史清理方案；仅删除当前 `.env` 不代表泄露已解决。

## README 必须包括

- 项目定位、业务场景和能力边界。
- 系统架构图、主要模块和技术栈。
- Olist 数据来源、准备方式、实测数据规模和数据限制。
- 指标定义、维度支持范围和贡献分析边界。
- 安装、配置、建库、知识索引构建、启动 ChatBI 和运行测试。
- Demo 问题、真实运行截图或结果（不得伪造）。
- Agent 工具列表、安全边界和评测方法。
- 实测评测结果、失败案例和已知局限。
- 开源参考、第三方依赖和许可证说明。

## 可复现检查

在干净环境按 README 实测。以下命令仅作预期示例，必须以项目最终入口为准：

```bash
uv sync
# 用户手动准备 Olist 原始 CSV
uv run python scripts/build_warehouse.py --raw-dir data/raw/olist
uv run python scripts/build_knowledge_index.py
uv run pytest -q
# 按实际实现启动 FastAPI 和 Streamlit
```

至少验证：

1. 新环境可安装依赖。
2. 可从原始 CSV 重建 DuckDB。
3. 可重建知识索引。
4. 可启动 API 和 ChatBI。
5. 可完成简单查数、多轮追问、多步骤分析和报告下载。
6. 可运行自动测试和评测脚本。

## 开源合规与 Git

- 标注 Olist 数据来源并遵守数据集适用条款；不重新分发原始数据，除非条款明确允许。
- 复用代码前检查 LICENSE 并保留必要声明。
- 检查整个 Git 提交历史，而不只是当前工作区。
- 只整理本地提交建议；未经用户明确授权，不创建 GitHub 仓库、不添加远程、不 Push、不发布 Release。

## 验收

全量 pytest、Ruff、数仓重建、知识索引重建、ChatBI 主流程、报告导出、真实评测报告、README 干净环境复现和 Git 安全检查均有实际证据。不能验证的项目明确列为未完成。

## Codex 任务

只执行 Phase 08 本地发布准备。先做审查清单，再逐项修复。不要创建 GitHub 仓库或 Push。完成 README、架构图、启动步骤、安全检查和发布 checklist，等待用户明确授权后再做远程发布。

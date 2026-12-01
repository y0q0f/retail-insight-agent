# Phase 08-D 离线预检

日期为 2026-11-24（上海）。**真实运行未启动，新增供应商请求、计费 Token 和费用均为 0。** 现有预算可以约束一轮有序运行，不能保证两种模式都跑完。正式启动还需补齐保留集文件隔离与逐请求用量落盘，并取得本轮独立授权。

## 冻结清单与会话

按已存在的 Pilot 顺序核对。每个模式独立初始化会话，每个用例独立。CTX-02 的两轮、CTX-07 的四轮分别在各自同一会话连续提交。

| 顺序 | 用例 | 轮数 | 冻结预期路由 | 预计模型请求／模式 |
| --- | --- | ---: | --- | ---: |
| 1 | BAS-01（回归） | 1 | short | 2 |
| 2 | BAS-02 | 1 | short | 2 |
| 3 | BAS-03 | 1 | short | 2 |
| 4 | FLT-02（回归） | 1 | short | 2 |
| 5 | RNK-01 | 1 | short | 2 |
| 6 | GRP-01 | 1 | short | 2 |
| 7 | CTX-02 | 2 | short × 2 | 4 |
| 8 | CTX-07 | 4 | clarify，short × 3 | 7 |
| 9 | CMP-02 | 1 | multi | 2 |
| 10 | CTR-01 | 1 | multi | 2 |
| 11 | CHT-01 | 1 | multi | 2 |
| 12 | EXP-04 | 1 | multi | 2 |
| 13 | KNO-02 | 1 | definition | 1 |
| 14 | CLR-02 | 1 | clarify | 1 |
| 15 | CLR-07（回归） | 1 | clarify | 1 |
| 16 | UNS-01 | 1 | clarify | 1 |
| 17 | UNS-07 | 1 | multi | 2 |
| 18 | EDG-03 | 1 | short | 2 |
| | 合计 | **22** | | **39** |

同样本本地端到端离线重跑 **18/18 例、22/22 轮**。历史完整开发集仍为 70 通过、16 失败、4 阻塞，已核对历史 Score 哈希，本次没有重跑 90 条。对应冻结独立参考有 25 条查询、4 项分析。三条回归样本在后续报告单列，不能用来声称未见样本泛化。

## 源码、配置和隔离

- 工作区没有可用 Git HEAD，未创建提交。源树 SHA-256 为 `2659cd8db6ce79f4ebc813d0f787919cc34b75fafe0d341156468d815464e50f`，与 C-3 离线回归一致。保存源树、评测脚本、Intent／QueryPlan／TaskPlan Schema、实际六工具 Schema、Prompt v4、Phase 07、业务问题/验收、仓库及参考哈希。
- `.env` 的供应商为千问，模型为 `qwen3.7-flash`，官方兼容端点 `https://maas.qianwenaiapi.com/compatible-mode/v1`。确认密钥存在，只做本机核对。拟冻结 `temperature=0`、top_p 保留供应商默认、非思考 JSON Object、单次输出参数 1,190 Token（为平台可能的 10 Token 误差留余量）。SDK 零重试、零 fallback，HTTP 超时配置 10 秒。Mode E 仍受 Agent 15 秒任务上限约束。
- 预检探针在**二进制**扫描时先按开发 ID 过滤，未将保留集正文解码、反序列化、提取或用于执行。文件完整哈希按不透明字节计算。现有正式 `Catalog._yaml` 与 `_load` 虽然在反序列化前过滤，但其文本行流会先解码同一文件中的保留集正文。因此正式入口尚未满足严格隔离要求。启动前需按开发 ID 隔离出只含获准记录的输入，或给正式评测入口使用经过验证的字节先过滤读法。本轮没有改动生产入口或冻结文件。
- Mode P 保存同一用例已通过检查的计划，后续轮次从该计划延续。此模式没有真实业务 SQL 或报告，状态由计划校验推进，不能等同于 Mode E 成功后才保存的状态。Mode E 使用真实 FastAPI、Agent、Olist 副本、字典、日期来源门禁、SQLGlot 白名单、绑定参数和只读连接。模型只能获得原话、运行时上下文及程序推导的范围，独立评分参考只供评分。
- 正式脚本默认仍发送旧的 `max_tokens`，且无逐请求的缓存用量和供应商请求 ID 持久化。C-3 冒烟已单独验证非思考和输出限制的请求参数，但其本地诊断包装只限三例。完整 Pilot 前需要把等价的固定请求参数、逐请求脱敏落盘、评分关联与停止原因做一次离线验收，然后冻结该评测入口。不得把保守预约当作供应商实际用量。
- EXP-04 的冻结预期是四条查询、一次分析、一次图表、两次导出，共 8 步。真实 Pilot 对计划步骤和工具调用均限 6。离线用仓库现有同型八步 Demo 计划通过实际 `require_supported_plan` 验证，结果 `resource_limit`，分派 0 步。真实运行如产生完整同型合规计划，执行层记 `tool-budget-blocked`，保留模型原案。若模型先出现其他错误，单列其第一次偏差，并仍注明完整交付超限。预算不调整。

## 预算、优先级与停止

| 项目 | 值 |
| --- | --- |
| 范围 | Mode P 后 Mode E，均按同一 18 例/22 轮顺序 |
| 次数 | 预计 P 39、E 39，共 78；最坏每模式 44、合计 88；共享硬上限 80 |
| Token | 单次输入 6,000、输出 1,200；共享预扣上限 300,000 |
| 费用 | 估算硬上限 $2.00，与实报计费值分开报告 |
| 按 C-3 实报平均的粗估 | 78 次约 79,186 实报 Token，费用约 ¥0.02075 / $0.00309 |
| 按 C-3 预扣平均的情景 | 78 次需约 451,604 预扣 Token，约 51 次请求就接近 300,000 |
| 按单次满额的离线验证 | 41 次预扣获准（295,200），第 42 次因 Token 上限拒绝 |

估算的 39 次由冻结预期路由计算。查询和多步各两次，澄清与定义各一次，禁用模型修复与模型证据复审。实际可能出现不同路由，39 不作保证。C-3 仅五次请求，其均值不是 Pilot 的新测量。账本按 UTF-8 字节数加协议余量以及输出上限保守预扣，核销不会返还预约差额；实际请求即使低于 80，仍可能触及 Token 预算。按现有账本不能保证完成两模式，单模式的 44 次在极端情况下也不能保证达到。

千问输入 ≤32k 时每百万 Token 的公开价为未缓存输入 ¥0.20、缓存命中输入 ¥0.04、输出 ¥0.80。USD 折算采用 2026-11-24 中间价 6.7111。在 300,000 Token、80 次和单次输出最多 1,200 的联合限制下，按最贵组合 96,000 输出与 204,000 未缓存输入估算价不超过 **¥0.1176，约 $0.01752**。这些数字为公开价估算。 [千问定价](https://platform.qianwenai.com/docs/models/qwen3-7-flash) · [人民币中间价](https://www.chinamoney.com.cn/chinese/bkccpr/index.html?tab=2)

若获授权且完成入口验收，先按顺序跑 P，再按同样顺序尝试 E。两种模式共用一份限额账本。每次调用前核对预约余额，调用后核对实际用量并落盘。若 P 内触顶，则结束，E 全部标未运行。若 E 内触顶，保留已完成的顺序前缀，其余按轮标记 `budget-blocked/not-run`。无可信计费、超时或鉴权失败即停止，不自动重试或重组样本，不调整硬上限。

## 离线结果、执行命令与授权

本次真实请求为 0。pytest 在临时字节过滤适配器下 **307 项通过**，有 anyio/langsmith 已提前导入的两条 pytest 重写警告。Phase 07 冻结 Mock **30/30**。评测相关 Ruff 通过，全仓仍有历史 `test_qwen_api.py:1` I001。没有生成真实评分或用量报告。

使用 `uv run --offline --no-env-file --no-cache --no-sync`。离线探针保存在证据目录，重复执行需用未占用的输出路径。

```bash
uv run --offline --no-env-file --no-cache --no-sync python -B /private/tmp/retail-08d-offline.py pytest
uv run --offline --no-env-file --no-cache --no-sync python -B /private/tmp/retail-08d-offline.py local
uv run --offline --no-env-file --no-cache --no-sync python -B scripts/run_evaluation.py core --output data/logs/phase08d/preflight-20261124/phase07-core.jsonl
uv run --offline --no-env-file --no-cache --no-sync ruff check src/retail_insight_agent/{agent,api,query,evaluation} scripts/{run_llm_pilot,run_business_evaluation}.py tests
```

正式入口通过隔离验收后的固定 CLI 参数为 `--mode planning` 后 `--mode e2e`、两者均 `--subset all --reference data/logs/phase08a/reference.json --approved-host maas.qianwenaiapi.com --approved-model qwen3.7-flash --max-requests 80 --max-tokens 300000 --max-usd 2.00`，分别使用独立输出目录与同一新的预算账本。待验收的新包装才可传入 `--execute-authorized` 和经过验证的 Token 边界开关。

**拟请用户授权：**在补齐正式评测入口且离线复核后，使用固定的 `qwen3.7-flash` 对上述 18 例／22 轮执行有序的 P 和 E，共享 80 次／300,000 Token／$2.00。接受预算触顶时 E 可能仅运行顺序前缀或全未运行，串行、零重试、零 fallback。

证据目录为 `data/logs/phase08d/preflight-20261124/`，包含 `run_manifest.json`、`tool_schema_inventory.json`、`worktree_status.txt`、`budget_probe.json`、同样本本地结果及 Phase 07 摘要。

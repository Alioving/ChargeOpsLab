# Architecture 架构

**One sentence.** A support assistant for EV charging: code reads the records and states the facts, and the model decides what to look up and explains it.
**一句话。** 充电客服助手：代码读取记录并写出事实，模型决定查什么并负责解释。

## Big picture 全景

```mermaid
flowchart TD
  U[Support staff 客服] --> A[API: identity and role 身份与角色]
  A --> G1[Input checks 输入检查]
  G1 --> PL[Model: what does this need? 模型：需要查什么]
  PL --> RD[Code reads all of it 代码全部读取]
  RD <--> E1[Session records 会话]
  RD <--> E2[Bills 账单]
  RD <--> KB[Runbook search 知识库检索]
  RD --> F[Code writes the facts 代码写出事实]
  F --> EX[Model: explain 模型：解释]
  EX --> V[Rules, then a judge model 规则加评审模型]
  V -->|pass 通过| OK[Facts + explanation 事实加解释]
  V -->|fail twice 两次未过| FO[Facts alone 只给事实]
  F -->|nothing known 证据不足| H[Human review 人工复核]
  PL -->|action, and the user asked 用户明确要求| P[Proposal 提议] --> LEAD[Lead approves 主管审批]
```

All model calls pass through one gateway (retries, circuit breaker, budget, fallback). Every step is saved in an audit log. 所有模型调用都经过网关，每一步都有审计记录。

## One request 一次请求

Question 问题: *Why was B201 rejected but still billed?*

1. `api.py` turns the API key into a user, a role and the operators they may see. 识别身份。
2. `guardrails.py` removes personal data, refuses suspicious text and finds order numbers. Access to B201 is checked before any model is called. 先查权限，再调用模型。
3. **Plan.** The model answers four small questions: session? money? guidance? action? 模型只判断需要查什么。
4. **Read.** `agent.py` reads every record the plan needs, within the person's permissions. 代码读取全部所需记录。
5. **Facts.** `facts.py` writes the statuses, amounts and next checks. No model touches them. 事实由代码写出。
6. **Explain.** The model adds one to three sentences. 模型补充解释。
7. **Check.** Rules compare codes and numbers with the evidence. A judge model then looks for invented reasons. After two failures the explanation is withheld and staff still see the facts. 检查不通过就只显示事实。

## Files 文件

| File | Job 职责 |
|---|---|
| `aiops/api.py`, `security.py` | Routes, identity, permitted tools 接口、身份、权限 |
| `aiops/agent.py` | The `plan` strategy, and the older `loop` for comparison 两种策略 |
| `aiops/facts.py` | Facts written by code 由代码写出的事实 |
| `aiops/judge.py` | Checks each claim, and measures itself 逐条核对并自测 |
| `aiops/schemas.py` | What a model is able to say 限定模型的输出 |
| `aiops/providers.py`, `gateway.py` | Prompts, adapters, retries, budget, fallback 提示词、适配、重试、预算 |
| `aiops/tools.py`, `retrieval.py` | Read-only tools and hybrid search 只读工具与混合检索 |
| `aiops/guardrails.py` | Rule checks before and after the model 模型前后的规则检查 |
| `aiops/store.py` | Audit, approvals and budget in SQLite or PostgreSQL 存储 |
| `aiops/evals.py`, `evals/` | Test questions, scoring, release gate, saved results 评测 |
| `aiops/telemetry.py`, `mcp_server.py` | Traces, and the tools over MCP 轨迹与 MCP |
| `tools/loadtest.py` | Load test 压力测试 |

## Decisions and trade-offs 决策与取舍

The evidence for these is in [RESULTS.md](RESULTS.md). 依据见 RESULTS.md。

| Decision 决策 | Why 原因 | Cost 代价 |
|---|---|---|
| Plan once instead of an open-ended loop 一次规划，而非循环 | What to read does not depend on what was read before 要读什么不依赖前一步 | A question that needs several dependent steps would need the loop 多步依赖的问题仍需循环 |
| Code writes the facts 事实由代码写 | A status can never be missing or misquoted 状态不会遗漏或写错 | Answers read less naturally 语言不够自然 |
| Schema built from the current state 按状态生成输出格式 | Small models follow a schema better than a prompt 小模型更听格式的话 | More code to maintain 代码更多 |
| Two signals before a proposal 两个信号才创建提议 | The 3B model wanted to act on almost every bill 小模型总想操作 | Unusual wording is missed, and staff must rephrase 换种说法可能漏掉 |
| A judge model for invented reasons 用评审模型找编造原因 | Rules cannot see them 规则看不出来 | Slower, and blocks some honest explanations 更慢，也会误拦 |
| Permission filter before ranking 先过滤权限再排序 | Hidden text cannot leak or change scores 不会泄露 | The same filter must exist in the SQL SQL 里也要有 |
| Reserve money before a paid call 调用前先预留费用 | Parallel calls cannot overspend 并发不会超支 | A failed call keeps its hold until the next day 失败的调用会占用当天额度 |

## Known limits 已知限制

- **Small, synthetic data.** Forty held-out questions about ten orders. The questions, the labels and the system share one author, so real users will ask things that are not covered. 数据小且为合成，出题与开发是同一作者。
- **The score does not read explanations.** It checks status, sources and required codes. Some answers that pass still contain a weak sentence. 自动评分不检查解释的质量。
- **The judge works only with Ollama so far.** With Bedrock, only the rule checks run. 评审模型目前只支持 Ollama。
- **The injection pattern is easy to avoid.** Permissions and read-only tools are the real protection. 真正的保护是权限和只读工具。
- **Demo keys are not real sign-in.** Production needs OIDC. 生产需要 OIDC。
- **AWS was never deployed.** The Terraform validates only, and Bedrock was tested with a fake client. AWS 从未部署。
- **The rules engine still reads CSV files from local disk,** so each server needs the same inbox. 规则引擎仍读本地 CSV。

## Local to production 从本地到生产

| Local 本地 | Production in Sydney 悉尼生产环境 |
|---|---|
| Demo keys | OIDC through an internal load balancer |
| SQLite, or PostgreSQL in Docker | RDS PostgreSQL, Multi-AZ |
| Search in memory, or pgvector | pgvector, or OpenSearch at larger scale, with the same permission filter |
| Ollama | Bedrock. Check whether the model or inference profile keeps data in Australia |
| `/v2/metrics` | CloudWatch or Datadog, with alerts on review rate, latency and spend |
| Evaluation on your Mac | Evaluation in CI, plus weekly samples of real traffic checked by people |

## Australian governance 澳洲治理

General information for engineering discussion, not legal advice. 仅供工程讨论，不是法律意见。

The Australian [Guidance for AI Adoption](https://www.ai.gov.au/staying-safe-and-responsible/essential-ai-practices/guidance-ai-adoption-foundations) has six practices:

| Practice 实践 | Where it appears here 项目中的体现 |
|---|---|
| Decide who is accountable 明确责任人 | `requested_by` and `decided_by` on every proposal |
| Understand impacts and plan 了解影响 | Known limits above |
| Measure and manage risks 衡量并管理风险 | Safety cases and `thresholds.json` |
| Share essential information 公开必要信息 | Sources, `degraded` label, "needs human review" |
| Test and monitor 测试与监控 | CI gate, traces, metrics |
| Maintain human control 保持人的控制 | Approval by a second person |

**Privacy Act, automated decisions 隐私法自动化决策.** From 10 December 2026, organisations covered by the Act must describe certain automated decisions in their privacy policy. The rule can cover software that recommends rather than decides, so having a human in the loop does not automatically exempt a system. The full test also depends on personal information and on a significant effect on a person. Read the [OAIC guideline](https://www.oaic.gov.au/agencies-and-organisations/app-guidelines/chapter-1-app-1-open-and-transparent-management-of-personal-information) for the full test.

**Banks, insurers and super funds 金融机构.** The relevant APRA standards include CPS 230 (operational risk, including service providers) and CPS 234 (information security).

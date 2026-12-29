# Architecture 架构

**One sentence.** A support assistant for EV charging in which the model proposes each step, and ordinary code decides whether it happens.
**一句话。** 这是充电客服助手：模型只提议下一步，是否执行由普通代码决定。

## Big picture 全景

```mermaid
flowchart TD
  U[Support staff 客服] --> A[API: identity and role 身份与角色]
  A --> G1[Input checks 输入检查]
  G1 --> L[Agent loop 代理循环]
  L <--> GW[Model gateway 模型网关]
  GW --> M1[Ollama]
  GW --> M2[Bedrock]
  GW --> M3[Offline rules 离线规则]
  L <--> T[Tools 工具]
  T --> E1[engine.diagnose]
  T --> E2[engine.reconcile]
  T --> R[Hybrid search 混合检索]
  L --> G2[Answer checks 回答检查]
  G2 --> OK[Answer with sources 带来源的回答]
  G2 --> H[Human review 人工复核]
  T --> P[Proposal 提议] --> LEAD[Lead approves 主管审批]
  L --> S[(Audit log and trace 审计与轨迹)]
```

## One request 一次请求

Question 问题: *Why was B201 rejected but still billed?*

1. `api.py` turns the API key into a user, a role and the operators they may see. 识别用户、角色和可见运营商。
2. `guardrails.py` removes personal data, refuses suspicious text, and finds the order numbers. 去除个人信息，拒绝可疑文本，提取订单号。
3. `security.py` checks that this user may see B201. No model has been called yet. 检查权限，此时尚未调用模型。
4. `agent.py` asks the model for one step. `gateway.py` handles retries, budget and fallback. 向模型要一个步骤，网关负责重试、预算和降级。
5. The model proposes `get_timeline`. Code checks the role, the order and repetition, then runs it. 代码检查后才执行工具。
6. The same happens for `get_billing`. 账单工具同理。
7. The model writes an answer with citations. `verify()` compares its codes, numbers and orders with the cited evidence. 核对代码、数字、订单与引用证据。
8. If the check fails, the model gets one chance to repair the answer. After that, a person reviews it. 失败可修正一次，再失败转人工。
9. The answer, versions, tokens, cost and every step are saved. 保存回答、版本、用量、成本和每一步。

## Files 文件

| File | Job 职责 |
|---|---|
| `aiops/api.py` | HTTP routes 接口 |
| `aiops/security.py` | Identity, roles, permitted tools 身份、角色、工具权限 |
| `aiops/agent.py` | The bounded loop 有上限的循环 |
| `aiops/providers.py` | Prompt and model adapters 提示词与模型适配 |
| `aiops/gateway.py` | Retry, circuit breaker, budget, fallback 重试、熔断、预算、降级 |
| `aiops/tools.py` | Three read-only tools 三个只读工具 |
| `aiops/retrieval.py` | Permission filter, BM25, vectors, rank fusion 权限过滤、关键词、向量、融合 |
| `aiops/guardrails.py` | Checks before and after the model 模型前后的检查 |
| `aiops/store.py` | Audit log, approvals, metrics 审计、审批、指标 |
| `aiops/telemetry.py` | Traces, optional OpenTelemetry export 轨迹 |
| `aiops/evals.py` | Release gate 发布门禁 |
| `aiops/mcp_server.py` | Same tools for MCP clients 供 MCP 客户端使用 |
| `knowledge/`, `evals/` | Runbooks and test questions 知识库与测试题 |

## Decisions and trade-offs 决策与取舍

| Decision 决策 | Why 原因 | Cost 代价 |
|---|---|---|
| Rules diagnose, the model explains 规则诊断，模型解释 | Repeatable and testable 可重复、可测试 | New fault types need new rules 新故障要写新规则 |
| Hand-written loop, no framework 手写循环 | Every control is visible 每一步都可见 | You rebuild what LangGraph offers, such as saved state 需自建状态保存等功能 |
| Filter permissions before ranking 先过滤权限再排序 | Hidden text cannot leak or change scores 隐藏内容不会泄露 | The filter must exist in the search database too 数据库也要支持过滤 |
| Keywords plus vectors 关键词加向量 | Codes need exact matches, and paraphrases need meaning 错误码靠精确，换说法靠语义 | Two indexes to keep in step 要同步两个索引 |
| Rules check the answer 用规则核对回答 | Fast, free and predictable 快、免费、可预测 | Misses false claims that contain no code or number 漏掉不含代码或数字的假话 |
| A second person approves 第二人审批 | One account cannot approve its own request 不能自己批自己 | Slower 更慢 |
| Fallback is labelled `degraded` 降级会标明 | Nobody mistakes rules for the model 不会把规则当成模型 | Clients must show the label 前端要显示 |

## Known limits 已知限制

- **No real model result yet.** The 100% score belongs to offline rules, written alongside the test questions. It proves that the pipeline and gate work, not that a model is good. A real model still has to be measured. 100% 是离线规则的成绩，不代表模型质量；真实模型仍待评测。
- **`verify()` is not a fact checker.** "AUTH_REJECTED because the battery is broken" passes, because it contains no false code or number. 它不能识别不含代码或数字的编造原因。
- **The injection pattern is easy to avoid.** Permissions and read-only tools are the real protection. 正则容易绕过，真正的保护是权限和只读工具。
- **SQLite and one server.** Use PostgreSQL before running several copies. The circuit breaker is also per process. 多副本前要换 PostgreSQL。
- **The budget is checked before each call.** Calls running at the same time can go slightly over. 并发调用可能略微超支。
- **Demo keys are not real sign-in.** Production needs OIDC, such as Entra ID or Cognito. 生产需要 OIDC。
- **AWS was never deployed.** `infra/main.tf` passes `terraform validate` only. Bedrock was tested with a fake client. AWS 从未部署，Bedrock 只用模拟客户端测试。
- **All data is synthetic.** 数据均为合成。

## Local to production 从本地到生产

| Local 本地 | Production in Sydney 悉尼生产环境 |
|---|---|
| Demo keys | OIDC through an internal load balancer |
| SQLite | RDS PostgreSQL, Multi-AZ |
| Search in memory | OpenSearch or pgvector, with the same permission filter |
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

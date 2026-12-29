---
id: REC
operator: shared
scope: all
revision: 1
status: current
title: Daily reconciliation 每日对账
---
## Difference types 差异类型
MATCH agrees. DIFF means fields differ, so check tariff version, refund records and energy. DUPLICATE means quarantine the duplicate rows and verify the original batch. PLATFORM_ONLY means check late records and the operator settlement day. OPERATOR_ONLY means check for a missing platform order.
## Net amount 净额
Net equals energy plus service minus refund, in integer Australian cents. A difference is not proof that a customer was charged. 差异不能证明已扣款。

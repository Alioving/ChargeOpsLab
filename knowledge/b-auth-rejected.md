---
id: B-17
operator: B
scope: ops
revision: 2
status: current
title: B:R17 AUTH_REJECTED
---
## Meaning 含义
Operator B returns B:R17 when the token is denied. Our code is AUTH_REJECTED. The same number means something else at operator A. 授权被拒。
## Action 处理
Check authorisation expiry and the customer identity mapping. Then look for a second attempt that succeeded before discussing any bill. 核对授权有效期和用户映射，另查是否重试。

---
id: A-17
operator: A
scope: ops
revision: 2
status: current
title: A:R17 PORT_BUSY
---
## Meaning 含义
Operator A returns A:R17 when the charging port is busy. Our code is PORT_BUSY. 枪口占用。
## Action 处理
Check which session currently holds the connector and confirm the session binding. Do not send another start. 核对枪口占用与会话绑定。

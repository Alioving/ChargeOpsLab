"""Facts written by code. Statuses and amounts shown to staff never pass through a model."""
import re
from typing import Any

# code: (English meaning, Chinese meaning, English next check). The engine supplies the Chinese one.
MEANING = {
    "ACTIVE_CONFIRMED": ("charging started", "已启动充电",
                         "Check callback delivery. Do not send another start."),
    "UNKNOWN": ("not enough evidence to say", "证据不足，无法判断",
                "Query the operator session and the meter, then escalate if needed."),
    "NO_POWER": ("accepted, but no energy measured", "已受理但没有功率",
                 "Check scheduled charging in the vehicle and connector alarms."),
    "PORT_BUSY": ("the port is in use", "枪口被占用", "Check which record is holding the connector."),
    "AUTH_REJECTED": ("authorisation rejected", "授权被拒",
                      "Check authorisation expiry and the customer mapping."),
    "END_CONFIRMED": ("the session has ended", "会话已结束", "Check the final callback and bill."),
    "STOP_UNCONFIRMED": ("power continued after the stop request", "停止请求后仍有功率",
                         "Send a person to check, with high priority. Do not repeat the stop."),
    "MATCH": ("both bills agree", "双方账单一致", "Nothing to do."),
    "DIFF": ("the two bills differ", "双方账单有差异",
             "Check tariff version, refund records and energy."),
    "DUPLICATE": ("the bill appears more than once", "账单重复",
                  "Set the duplicate rows aside and check the original batch."),
    "PLATFORM_ONLY": ("only our platform has a bill", "只有平台有账单",
                      "Check late records and the operator settlement day."),
    "OPERATOR_ONLY": ("only the operator has a bill", "只有运营商有账单",
                      "Check for a missing platform order."),
    "NOT_FOUND": ("no bill found", "没有找到账单", "Check the order number and settlement day."),
    "WAITING": ("bills have not arrived", "账单未到齐", "Wait for both files."),
    "HOLD": ("bill files changed and need checking", "账单文件已变化", "Check and seal the files again."),
}


def is_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def describe(evidence: dict[str, Any], chinese: bool) -> str:
    lines = []
    for key, value in evidence.items():
        kind, _, order = key.partition(":")
        if kind == "kb":
            continue
        code = value["code"] if kind == "timeline" else value["status"]
        english, translated, check = MEANING[code]
        amount = value.get("delta_cents")
        fields = ", ".join(value.get("fields", []))
        if chinese:
            label = "会话" if kind == "timeline" else "账单"
            extra = f"，运营商减平台 = {amount} 分（{fields}）" if amount else ""
            lines.append(f"{order} {label}：{code}（{translated}）{extra}。下一步：{value['next']}。")
        else:
            label = "session" if kind == "timeline" else "bill"
            extra = f", operator minus platform = {amount} cents ({fields})" if amount else ""
            lines.append(f"{order} {label}: {code} ({english}){extra}. Next: {check}")
    return "\n".join(lines)

"""Who is calling, and what they may see. The model never influences this file's answers."""
import hashlib
import hmac
import json
import os
from dataclasses import dataclass

ROLE_TOOLS = {
    "ops": {"get_timeline", "get_billing", "search_knowledge", "propose_action"},
    "finance": {"get_billing", "search_knowledge", "propose_action"},
    "lead": {"get_timeline", "get_billing", "search_knowledge"},
}
# Published demo identities. They work only when APP_ENV=local.
DEMO_KEYS = {
    "demo-ops-a": {"user": "olivia", "role": "ops", "operators": ["A"]},
    "demo-ops-b": {"user": "ben", "role": "ops", "operators": ["B"]},
    "demo-finance": {"user": "fiona", "role": "finance", "operators": ["A", "B"]},
    "demo-lead": {"user": "liam", "role": "lead", "operators": ["A", "B"]},
}


@dataclass(frozen=True)
class Principal:
    user: str
    role: str
    operators: frozenset[str]

    @property
    def tools(self) -> set[str]:
        return ROLE_TOOLS[self.role]

    def may_access(self, order: str) -> bool:
        return order[:1] in self.operators


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def authenticate(key: str | None, env: str = "local") -> Principal | None:
    """Outside local, API_KEYS_JSON maps the SHA-256 of each key to an identity."""
    if not key:
        return None
    if env == "local":
        table = {_digest(k): v for k, v in DEMO_KEYS.items()}
    else:
        table = json.loads(os.environ.get("API_KEYS_JSON", "{}"))
    supplied = _digest(key)
    for known, who in table.items():
        if hmac.compare_digest(known, supplied) and who["role"] in ROLE_TOOLS:
            return Principal(who["user"], who["role"], frozenset(who["operators"]))
    return None

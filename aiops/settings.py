"""All configuration comes from environment variables, read in one place."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    env: str = "local"
    strategy: str = "plan"  # plan | loop
    provider: str = "offline"  # offline | ollama | bedrock
    fallback: str = "offline"  # offline | none
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    embed_model: str = ""
    judge_model: str = ""
    bedrock_model: str = ""
    aws_region: str = "ap-southeast-2"
    input_usd_per_mtok: float = 0.0
    output_usd_per_mtok: float = 0.0
    daily_budget_usd: float = 1.0
    max_steps: int = 6
    timeout_s: float = 45.0
    database_url: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        get = os.environ.get
        return cls(
            env=get("APP_ENV", "local"),
            strategy=get("AI_STRATEGY", "plan"),
            provider=get("AI_PROVIDER", "offline"),
            fallback=get("AI_FALLBACK", "offline"),
            ollama_url=get("OLLAMA_BASE_URL", cls.ollama_url).rstrip("/"),
            ollama_model=get("OLLAMA_MODEL", ""),
            embed_model=get("OLLAMA_EMBED_MODEL", ""),
            judge_model=get("OLLAMA_JUDGE_MODEL", ""),
            bedrock_model=get("BEDROCK_MODEL_ID", ""),
            aws_region=get("AWS_REGION", cls.aws_region),
            input_usd_per_mtok=float(get("COST_INPUT_USD_PER_MTOK", "0")),
            output_usd_per_mtok=float(get("COST_OUTPUT_USD_PER_MTOK", "0")),
            daily_budget_usd=float(get("DAILY_BUDGET_USD", "1")),
            timeout_s=float(get("AI_TIMEOUT_S", "45")),
            database_url=get("DATABASE_URL", ""),
        )

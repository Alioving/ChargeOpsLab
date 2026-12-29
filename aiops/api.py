"""HTTP layer for the assistant, mounted by app.py under /v2."""
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse

from .agent import Assistant, build
from .schemas import Ask, Decision, Result
from .security import Principal, authenticate
from .settings import Settings

router = APIRouter()


@lru_cache
def assistant() -> Assistant:
    return build()


def caller(x_api_key: Annotated[str | None, Header()] = None) -> Principal:
    who = authenticate(x_api_key, Settings.from_env().env)
    if not who:
        raise HTTPException(401, "缺少或无效的 X-API-Key / missing or invalid X-API-Key")
    return who


Who = Annotated[Principal, Depends(caller)]
Bot = Annotated[Assistant, Depends(assistant)]


@router.get("/console", include_in_schema=False)
def console() -> FileResponse:
    return FileResponse(Path(__file__).with_name("console.html"))


@router.post("/v2/assist")
def assist(body: Ask, who: Who, bot: Bot) -> Result:
    return bot.ask(who, body.question, body.cutoff)


@router.get("/v2/traces/{trace_id}")
def trace(trace_id: str, who: Who, bot: Bot) -> dict:
    found = bot.store.trace(trace_id, who)
    if not found:
        raise HTTPException(404, "trace not found")
    return found


@router.get("/v2/proposals")
def proposals(who: Who, bot: Bot) -> list[dict]:
    return bot.store.proposals(who)


@router.post("/v2/proposals/{proposal_id}/decision")
def decide(proposal_id: int, body: Decision, who: Who, bot: Bot) -> dict:
    outcome = bot.store.decide(proposal_id, who, body.approve)
    codes = {"not_found": 404, "forbidden": 403, "conflict": 409}
    if outcome in codes:
        raise HTTPException(codes[outcome], outcome)
    return {"id": proposal_id, "status": outcome, "executed": False}


@router.get("/v2/metrics", response_class=PlainTextResponse)
def metrics(who: Who, bot: Bot) -> str:
    if who.role != "lead":
        raise HTTPException(403, "lead only")
    return bot.store.metrics()

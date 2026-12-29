"""How many people can use this at once?  python tools/loadtest.py --users 50 --servers 2

Starts a stand-in model that answers correctly after a fixed delay, then the real API, then users who
ask one question after another. It measures our code, not a real model. Needs DATABASE_URL.
"""
import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MODEL_PORT, API_PORT = 18434, 18010
QUESTIONS = [("demo-ops-a", "Did A101 start after the timeout?"), ("demo-ops-b", "Did B203 stop?"),
             ("demo-finance", "Why does the bill for B202 differ?"),
             ("demo-ops-b", "Why was B201 rejected but still billed?")]


async def fake_model(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, delay: float) -> None:
    from aiops.providers import OfflinePlanner
    head = await reader.readuntil(b"\r\n\r\n")
    length = next(int(line.split(b":")[1]) for line in head.split(b"\r\n")
                  if line.lower().startswith(b"content-length"))
    payload = json.loads(json.loads(await reader.readexactly(length))["prompt"])
    await asyncio.sleep(delay)
    body = json.dumps({"response": OfflinePlanner().complete(payload)[0]}).encode()
    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                 b"Content-Length: %d\r\n\r\n" % len(body) + body)
    await writer.drain()
    writer.close()


async def user(http: httpx.AsyncClient, number: int, stop: float, times: list, errors: list) -> None:
    while time.perf_counter() < stop:
        key, question = QUESTIONS[number % len(QUESTIONS)]
        number += 1
        start = time.perf_counter()
        try:
            reply = await http.post("/v2/assist", headers={"X-API-Key": key}, json={"question": question})
            ok = reply.status_code == 200 and reply.json()["reason"] == "verified"
            (times if ok else errors).append(time.perf_counter() - start)
        except httpx.HTTPError as exc:
            errors.append(type(exc).__name__)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--users", type=int, nargs="+", default=[10, 50, 100])
    parser.add_argument("--servers", type=int, default=1)
    parser.add_argument("--delay", type=float, default=0.5, help="seconds per model call")
    parser.add_argument("--seconds", type=float, default=8)
    args = parser.parse_args()
    if not os.environ.get("DATABASE_URL"):
        parser.error("set DATABASE_URL, because several servers need a shared database")
    model = await asyncio.start_server(lambda r, w: fake_model(r, w, args.delay), "127.0.0.1", MODEL_PORT,
                                       backlog=1000)
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--port", str(API_PORT), "--workers", str(args.servers),
         "--log-level", "warning"], cwd=ROOT, env={
            **os.environ, "AI_PROVIDER": "ollama", "OLLAMA_MODEL": "stand-in", "AI_FALLBACK": "none",
            "OLLAMA_BASE_URL": f"http://127.0.0.1:{MODEL_PORT}", "OLLAMA_EMBED_MODEL": ""})
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{API_PORT}", timeout=60, trust_env=False,
                                     limits=httpx.Limits(max_connections=1000)) as http:
            for _ in range(60):
                try:
                    if (await http.get("/readyz")).status_code == 200:
                        break
                except httpx.HTTPError:
                    await asyncio.sleep(0.5)
            await asyncio.sleep(2)
            for users in args.users:
                times: list[float] = []
                errors: list = []
                start = time.perf_counter()
                await asyncio.gather(*(user(http, n, start + args.seconds, times, errors)
                                       for n in range(users)))
                took = time.perf_counter() - start
                times.sort()
                p50, p95 = (times[len(times) // 2], times[int(len(times) * .95)]) if times else (0, 0)
                print(f"servers={args.servers} users={users:<4} answers/s={len(times) / took:6.1f} "
                      f"p50={p50:5.2f}s p95={p95:5.2f}s errors={len(errors)}", flush=True)
    finally:
        server.terminate()
        server.wait(10)
        model.close()


if __name__ == "__main__":
    asyncio.run(main())

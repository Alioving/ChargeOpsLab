# ChargeOps AI

An AI assistant for EV charging support, built with Python, FastAPI and PostgreSQL. **Code reads the records and states the facts. The model decides what to look up and explains it.**

Staff ask questions such as *"Why was B201 rejected but still billed?"* The assistant reads session events, bills and runbooks, then answers with its sources or hands over to a person. All data is synthetic, and the system cannot control chargers or move money.

## What the measurements showed

| On 40 held-out questions, with a local 3B model | Correct |
|---|---|
| Agent loop: the model picks one step at a time | 45% |
| Plan once, let code read and state the facts, then explain | **95%** (84–99%) |

The first version scored 100% on its own questions and 31% with a real model. Reading the explanations one by one then found misleading sentences in 6 of 27 from the 3B model, and in 0 of 21 from a 7B model with a judge. [docs/RESULTS.md](docs/RESULTS.md) covers what failed, what changed, and what the scores still miss.

## Features

- **Facts written by code.** Statuses and amounts never pass through a model
- **A measured judge** that looks for invented reasons: 16 of 16 caught, 12 of 16 honest answers passed, on unseen pairs
- **Permissions before search**, in memory and in SQL (pgvector), so hidden runbooks cannot leak
- **Human approval:** an action needs the user's explicit request and a second person's decision
- **Model gateway:** retries, circuit breaker, labelled fallback, and a budget that parallel servers cannot overspend
- **Release gate** in CI, tested with deliberately faulty models
- **Audit log, traces and metrics**, with optional OpenTelemetry export
- **MCP server** with the same read-only tools

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the design, trade-offs and known limits.

## Run it

Requires Python 3.12. No model or API key is needed, because the default mode uses offline rules.

```bash
bash start.sh
```

Open http://127.0.0.1:8000/console. To include PostgreSQL, run `docker compose up --build` and open http://127.0.0.1:8010/console.

With a real model, through [Ollama](https://ollama.com):

```bash
ollama pull qwen2.5:7b && ollama pull bge-m3
AI_PROVIDER=ollama OLLAMA_MODEL=qwen2.5:7b OLLAMA_JUDGE_MODEL=qwen2.5:7b OLLAMA_EMBED_MODEL=bge-m3 bash start.sh
```

## Test it

```bash
source .venv/bin/activate
pip install -r requirements-extra.txt
python -m unittest
python -m aiops.evals
python -m aiops.evals --fault lie   # must fail
```

Set `TEST_DATABASE_URL` to run the storage tests on PostgreSQL too.

## Status

A portfolio project, not a production service. The Terraform in `infra/` validates but has not been deployed. The Amazon Bedrock adapter has only been tested with a fake client.

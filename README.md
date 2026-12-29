# ChargeOps AI

A governed AI assistant for EV charging support, built with Python and FastAPI. **The model proposes each step, and ordinary code decides whether it happens.**

Staff ask questions such as *"Why was B201 rejected but still billed?"* The assistant reads event timelines, billing records and runbooks, then answers with its sources or hands over to a person.

All data is synthetic. The system cannot control chargers or move money.

## Features

- **Bounded agent loop** with read-only tools and permission checks on every call
- **Checked answers:** codes, numbers and order IDs are compared with the cited evidence, and unsupported answers go to human review
- **Hybrid retrieval:** BM25 and vectors combined by rank, with permissions applied before ranking
- **Model gateway:** retries, circuit breaker, daily budget and clearly labelled fallback
- **Human approval:** proposed actions need a decision from a second person
- **Release gate:** a 26-case evaluation, plus fault injection to prove that the gate rejects bad models
- **Observability:** an audit log, step-by-step traces, Prometheus metrics and optional OpenTelemetry export
- **MCP server** exposing the same read-only tools

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, trade-offs and known limits.

## Run it

Requires Python 3.12.

```bash
bash start.sh
```

Open http://127.0.0.1:8000/console. The default mode uses offline rules, so no model or API key is needed.

With Docker, run `docker compose up --build` and open http://127.0.0.1:8010/console.

## Test it

```bash
source .venv/bin/activate
pip install -r requirements-extra.txt
python -m unittest
python -m aiops.evals
python -m aiops.evals --fault lie   # must fail
```

## Use a real model

```bash
ollama pull qwen2.5:3b
AI_PROVIDER=ollama OLLAMA_MODEL=qwen2.5:3b AI_FALLBACK=none python -m aiops.evals
```

An Amazon Bedrock adapter is included. It needs `BEDROCK_MODEL_ID` and the `COST_INPUT_USD_PER_MTOK` and `COST_OUTPUT_USD_PER_MTOK` prices.

## Status

This is a portfolio project, not a production service. The evaluation passes with the offline rules; no language model score has been published yet. The Terraform in `infra/` validates but has not been deployed, and the Bedrock adapter has only been tested with a fake client.

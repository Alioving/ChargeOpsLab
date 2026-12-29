"""Every step becomes a span, stored locally and mirrored to OpenTelemetry when configured."""
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

try:
    from opentelemetry import trace as otel
except ImportError:  # optional dependency
    otel = None


def configure() -> bool:
    """Export spans if OTEL_EXPORTER_OTLP_ENDPOINT is set. Needs requirements-extra.txt."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or otel is None:
        return False
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    provider = TracerProvider(resource=Resource.create({"service.name": "chargeops-ai"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    otel.set_tracer_provider(provider)
    return True


class Tracer:
    def __init__(self) -> None:
        self.trace_id = uuid.uuid4().hex
        self.spans: list[dict[str, Any]] = []
        self.started = time.perf_counter()

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self.started) * 1000, 2)

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[dict[str, Any]]:
        """Never put raw prompts or personal data in attributes."""
        record = {"name": name, "ms": 0.0, "attributes": attributes}
        self.spans.append(record)
        start = time.perf_counter()
        manager = otel.get_tracer("chargeops").start_as_current_span(name) if otel else None
        live = manager.__enter__() if manager else None
        try:
            yield attributes
        except Exception as exc:
            attributes["error.type"] = type(exc).__name__
            raise
        finally:
            record["ms"] = round((time.perf_counter() - start) * 1000, 2)
            if live:
                live.set_attribute("chargeops.trace_id", self.trace_id)
                for key, value in attributes.items():
                    live.set_attribute(key, value if isinstance(value, (str, int, float, bool))
                                       else str(value))
                manager.__exit__(None, None, None)

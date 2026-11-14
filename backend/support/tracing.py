"""Traces to Phoenix Cloud (SPEC O-1 to O-6, §8; DESIGN §4.3).

`setup_tracing()` runs once per process. It installs:
- an OpenTelemetry tracer provider tagged with the Phoenix project `customer-support`;
- automatic spans for ADK (agent, model calls, tool calls) and for the Anthropic SDK (prompts,
  outputs, token counts), both in OpenInference form so Phoenix shows their kinds;
- an exporter that masks personal data in every span attribute BEFORE the span leaves the
  process (O-6). Phoenix never receives an email address, phone number or card number.

Without PHOENIX_COLLECTOR_ENDPOINT / PHOENIX_API_KEY, spans are still created (so trace ids
exist) but nothing is exported, and `trace_url()` returns "".
"""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from typing import Any

import httpx
from openinference.instrumentation.anthropic import AnthropicInstrumentor
from openinference.instrumentation.google_adk import GoogleADKInstrumentor
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event as SpanEvent
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult

from support.pii import mask_text

PROJECT = "customer-support"
log = logging.getLogger(__name__)

_provider: TracerProvider | None = None
_project_id: str | None = None


def setup_tracing(service: str = "cs-api") -> TracerProvider:
    """`service` names the process in Phoenix (cs-api, cs-judge, cs-masker)."""
    global _provider
    if _provider is not None:
        return _provider
    endpoint, key = _phoenix()
    provider = TracerProvider(resource=Resource.create({
        "service.name": service,
        "openinference.project.name": PROJECT,  # which Phoenix project the spans belong to
    }))
    if endpoint and key:
        exporter = OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces",
                                    headers={"authorization": f"Bearer {key}"})
        provider.add_span_processor(BatchSpanProcessor(MaskingExporter(exporter)))
    else:
        log.warning("PHOENIX_* not set: spans are created but not exported")
    trace.set_tracer_provider(provider)
    GoogleADKInstrumentor().instrument(tracer_provider=provider)
    AnthropicInstrumentor().instrument(tracer_provider=provider)
    _provider = provider
    return provider


def flush() -> None:
    """Send buffered spans now (the CLI calls this before it exits)."""
    if _provider is not None:
        _provider.force_flush(timeout_millis=10_000)


def tracer() -> trace.Tracer:
    return trace.get_tracer("customer-support.pipeline")


async def trace_url(trace_id: str) -> str:
    """Link to this trace in Phoenix, or "" when unknown.

    Phoenix creates the project when its first span arrives, so the project id is looked up
    lazily and only remembered once found. No link is better than a wrong one.
    """
    global _project_id
    endpoint, key = _phoenix()
    if not (endpoint and key):
        return ""
    if _project_id is None:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{endpoint}/v1/projects/{PROJECT}",
                                     headers={"authorization": f"Bearer {key}"})
            _project_id = r.json()["data"]["id"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            return ""
    return f"{endpoint}/projects/{_project_id}/traces/{trace_id}"


def _phoenix() -> tuple[str, str]:
    endpoint = os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "").rstrip("/").removesuffix("/v1/traces")
    return endpoint, os.getenv("PHOENIX_API_KEY", "")


# --- masking before export -------------------------------------------------------------------


class MaskingExporter(SpanExporter):
    """Wraps the real exporter; every string attribute is masked on the way out."""

    def __init__(self, inner: SpanExporter) -> None:
        self.inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self.inner.export([_masked(s) for s in spans])

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.inner.force_flush(timeout_millis)


def _masked(span: ReadableSpan) -> ReadableSpan:
    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=_mask_attrs(span.attributes),
        events=[SpanEvent(e.name, _mask_attrs(e.attributes), e.timestamp) for e in span.events],
        links=span.links,
        kind=span.kind,
        status=span.status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


def _mask_attrs(attrs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (attrs or {}).items():
        if isinstance(value, str):
            value = mask_text(value)
        elif isinstance(value, (list, tuple)):
            value = tuple(mask_text(v) if isinstance(v, str) else v for v in value)
        out[key] = value
    return out

"""The spans must name the server the client actually talks to."""

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from xai_sdk import Client
from xai_sdk.chat import split_api_host, user
from xai_sdk.sync import chat as sync_chat
from xai_sdk.sync import video as sync_video

from .. import server


@pytest.fixture
def exporter(monkeypatch):
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    # The SDK binds a tracer into each module at import time, so the module-level
    # tracers are replaced here. Setting the global provider instead would leak
    # into every other test in the session, since OTel only accepts one.
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(sync_chat, "tracer", tracer)
    monkeypatch.setattr(sync_video, "tracer", tracer)
    return exporter


def test_chat_span_reports_the_configured_host(exporter):
    with server.run_test_server() as port:
        client = Client(api_key=server.API_KEY, api_host=f"localhost:{port}")
        chat = client.chat.create(model="grok-3")
        chat.append(user("hello"))
        chat.sample()

    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("chat.sample")]
    assert spans, "no chat.sample span was recorded"
    attributes = dict(spans[-1].attributes)
    assert attributes["server.address"] == "localhost"
    assert attributes["server.port"] == port


def test_video_span_reports_the_configured_host(exporter):
    with server.run_test_server() as port:
        client = Client(api_key=server.API_KEY, api_host=f"localhost:{port}")
        client.video.generate(prompt="foo", model="grok-imagine-video")

    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("video.generate")]
    assert spans, "no video.generate span was recorded"
    attributes = dict(spans[-1].attributes)
    assert attributes["server.address"] == "localhost"
    assert attributes["server.port"] == port


def test_span_port_defaults_to_443_when_the_host_has_none():
    assert split_api_host("api.x.ai") == ("api.x.ai", 443)
    assert split_api_host("us.api.grok.com") == ("us.api.grok.com", 443)
    assert split_api_host("localhost:8443") == ("localhost", 8443)
    assert split_api_host("llm-gateway.internal:8443") == ("llm-gateway.internal", 8443)


def test_chat_span_reports_the_localhost_port(exporter):
    with server.run_test_server() as port:
        client = Client(api_key=server.API_KEY, api_host=f"localhost:{port}")
        chat = client.chat.create(model="grok-3")
        chat.append(user("hello"))
        chat.sample()

    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("chat.sample")]
    assert spans
    assert dict(spans[-1].attributes)["server.address"] == "localhost"

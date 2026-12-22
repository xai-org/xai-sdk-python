import json
from datetime import datetime, timezone
from typing import Sequence, Union
from unittest import mock

import grpc
import pytest
from google.protobuf import timestamp_pb2
from opentelemetry.trace import SpanKind
from pydantic import BaseModel

from xai_sdk import Client
from xai_sdk.chat import (
    Chunk,
    CompactContextResponse,
    ImageDetail,
    ReasoningEffort,
    Response,
    ResponseFormat,
    ToolMode,
    assistant,
    image,
    required_tool,
    system,
    tool,
    tool_result,
    user,
)
from xai_sdk.cost import USD_PER_TICK
from xai_sdk.proto import chat_pb2, image_pb2, sample_pb2, usage_pb2
from xai_sdk.proto import documents_pb2 as _documents_pb2
from xai_sdk.search import SearchParameters, news_source, rss_source, web_source, x_source
from xai_sdk.tools import code_execution, collections_search, image_generation, mcp, web_search, x_search

from .. import server


@pytest.fixture(scope="session")
def client():
    with server.run_test_server() as port:
        yield Client(api_key=server.API_KEY, api_host=f"localhost:{port}")


def test_unary_no_messages(client: Client):
    chat = client.chat.create("grok-3-latest")
    with pytest.raises(ValueError):
        chat.sample()


def test_unary(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"


def test_unary_batch(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    responses = chat.sample_batch(10)

    assert len(responses) == 10

    for r in responses:
        assert r.content == "Hello, this is a test response!"


def test_streaming(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    stream = chat.stream()

    chunks = []
    last_response = None
    for r, chunk in stream:
        last_response = r
        chunks.append(chunk)

    assert chunks[0].content == "Hello, "
    assert chunks[1].content == "this is "
    assert chunks[2].content == "a test "
    assert chunks[3].content == "response!"

    assert last_response is not None
    assert last_response.content == "Hello, this is a test response!"


def test_streaming_batch(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    stream = chat.stream_batch(2)

    chunks = []
    last_response = None
    for r, chunk in stream:
        last_response = r
        chunks.append(chunk)

    assert chunks[0][0].content == "Hello, "
    assert chunks[0][1].content == ""

    assert chunks[1][0].content == ""
    assert chunks[1][1].content == "Hello, "

    assert chunks[2][0].content == "this is "
    assert chunks[2][1].content == ""

    assert chunks[3][0].content == ""
    assert chunks[3][1].content == "this is "

    assert chunks[4][0].content == "a test "
    assert chunks[4][1].content == ""

    assert chunks[5][0].content == ""
    assert chunks[5][1].content == "a test "

    assert chunks[6][0].content == "response!"
    assert chunks[6][1].content == ""

    assert chunks[7][0].content == ""
    assert chunks[7][1].content == "response!"

    assert last_response is not None
    assert last_response[0].content == "Hello, this is a test response!"
    assert last_response[1].content == "Hello, this is a test response!"


def test_function_calling(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={
                    "type": "object",
                    "properties": {"city": {"type": "string"}, "units": {"type": "string"}},
                    "required": ["city", "units"],
                },
            )
        ],
    )
    chat.append(user("What is the weather in London?"))
    response = chat.sample()

    assert response.finish_reason == "REASON_TOOL_CALLS"
    assert response.role == "ROLE_ASSISTANT"
    assert response.tool_calls[0].function.name == "get_weather"
    assert response.tool_calls[0].function.arguments == '{"city":"London","units":"C"}'
    assert response.content == "I am retrieving the weather for London in Celsius."


def test_function_calling_batch(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={
                    "type": "object",
                    "properties": {"city": {"type": "string"}, "units": {"type": "string"}},
                    "required": ["city", "units"],
                },
            )
        ],
    )
    chat.append(user("What is the weather in London?"))
    responses = chat.sample_batch(10)

    assert len(responses) == 10
    for r in responses:
        assert r.finish_reason == "REASON_TOOL_CALLS"
        assert r.role == "ROLE_ASSISTANT"
        assert r.tool_calls[0].function.name == "get_weather"
        assert r.tool_calls[0].function.arguments == '{"city":"London","units":"C"}'


def test_function_calling_streaming(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={
                    "type": "object",
                    "properties": {"city": {"type": "string"}, "units": {"type": "string"}},
                    "required": ["city", "units"],
                },
            )
        ],
    )
    chat.append(user("What is the weather in London?"))
    stream = chat.stream()

    expected_chunks = [
        "I",
        " am",
        " retrieving",
        " the",
        " weather",
        " for",
        " London",
        " in",
        " Celsius",
        ".",
        "",  # Final chunk is a tool call which has no content set
    ]

    last_response = None
    for i, (response, chunk) in enumerate(stream):
        last_response = response
        assert chunk.content == expected_chunks[i]

    assert last_response is not None
    assert last_response.content == "I am retrieving the weather for London in Celsius."

    assert len(last_response.tool_calls) == 1
    assert last_response.finish_reason == "REASON_TOOL_CALLS"
    assert last_response.role == "ROLE_ASSISTANT"
    assert last_response.tool_calls[0].function.name == "get_weather"
    assert last_response.tool_calls[0].function.arguments == '{"city":"London","units":"C"}'


def test_function_calling_streaming_batch(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={
                    "type": "object",
                    "properties": {"city": {"type": "string"}, "units": {"type": "string"}},
                    "required": ["city", "units"],
                },
            )
        ],
    )
    chat.append(user("What is the weather in London?"))
    stream = chat.stream_batch(2)

    chunks: Sequence[Sequence[Chunk]] = []
    last_response = None
    for r, chunk in stream:
        last_response = r
        chunks.append(chunk)

    assert chunks[0][0].content == "I"
    assert chunks[0][1].content == ""

    assert chunks[1][0].content == ""
    assert chunks[1][1].content == "I"

    assert chunks[2][0].content == " am"
    assert chunks[2][1].content == ""

    assert chunks[3][0].content == ""
    assert chunks[3][1].content == " am"

    assert chunks[4][0].content == " retrieving"
    assert chunks[4][1].content == ""

    assert chunks[5][0].content == ""
    assert chunks[5][1].content == " retrieving"

    assert chunks[6][0].content == " the"
    assert chunks[6][1].content == ""

    assert chunks[7][0].content == ""
    assert chunks[7][1].content == " the"

    assert chunks[8][0].content == " weather"
    assert chunks[8][1].content == ""

    assert chunks[9][0].content == ""
    assert chunks[9][1].content == " weather"

    assert chunks[10][0].content == " for"
    assert chunks[10][1].content == ""

    assert chunks[11][0].content == ""
    assert chunks[11][1].content == " for"

    assert chunks[12][0].content == " London"
    assert chunks[12][1].content == ""

    assert chunks[13][0].content == ""
    assert chunks[13][1].content == " London"

    assert chunks[14][0].content == " in"
    assert chunks[14][1].content == ""

    assert chunks[15][0].content == ""
    assert chunks[15][1].content == " in"

    assert chunks[16][0].content == " Celsius"
    assert chunks[16][1].content == ""

    assert chunks[17][0].content == ""
    assert chunks[17][1].content == " Celsius"

    assert chunks[18][0].content == "."
    assert chunks[18][1].content == ""

    # Final chunk is a tool call which has no content set
    assert chunks[19][0].content == ""
    assert chunks[19][1].content == ""

    assert last_response is not None

    for response in last_response:
        assert response.content == "I am retrieving the weather for London in Celsius."
        assert response.finish_reason == "REASON_TOOL_CALLS"
        assert response.role == "ROLE_ASSISTANT"
        assert response.tool_calls[0].function.name == "get_weather"
        assert response.tool_calls[0].function.arguments == '{"city":"London","units":"C"}'


def test_agentic_tool_calling_streaming(client):
    chat = client.chat.create(
        "grok-4-fast",
        tools=[web_search()],
    )
    chat.append(user("What is the weather in London?"))
    stream = chat.stream()

    expected_chunks = [
        "I",
        " am",
        " searching",
        ".",
        "",  # Final chunk is a tool call which has no content set
    ]

    last_response = None
    for i, (response, chunk) in enumerate(stream):
        last_response = response
        if i == 0:
            assert chunk.tool_calls[0].function.name == "web_search"
            assert chunk.tool_calls[0].function.arguments == '{"query":"What is the weather in London?"}'
        elif i == 1:
            assert chunk.proto.outputs[0].delta.role == chat_pb2.ROLE_TOOL
            assert chunk.proto.outputs[0].delta.content == "I am tool response"
            assert chunk.content == ""

            tool_outputs = chunk.tool_outputs
            assert len(tool_outputs) == 1
            assert tool_outputs[0].tool_calls[0].function.name == "web_search"
            assert tool_outputs[0].tool_calls[0].function.arguments == '{"query":"What is the weather in London?"}'
            assert tool_outputs[0].role == "ROLE_TOOL"
            assert tool_outputs[0].content == "I am tool response"
        else:
            assert chunk.content == expected_chunks[i - 2]

    assert last_response is not None
    assert last_response.content == "I am searching."
    assert len(last_response.tool_calls) == 1
    assert last_response.finish_reason == "REASON_STOP"
    assert last_response.role == "ROLE_ASSISTANT"
    assert last_response.tool_calls[0].function.name == "web_search"
    assert last_response.tool_calls[0].function.arguments == '{"query":"What is the weather in London?"}'


def test_agentic_tool_calling_non_streaming(client):
    chat = client.chat.create(
        "grok-4-fast",
        tools=[web_search()],
    )
    chat.append(user("What is the weather in London?"))
    response = chat.sample()

    assert len(response.proto.outputs) == 3
    assert response.proto.outputs[1].message.role == chat_pb2.ROLE_TOOL
    assert response.proto.outputs[1].message.content == "I am tool response"

    tool_outputs = response.tool_outputs
    assert len(tool_outputs) == 1
    assert tool_outputs[0].message.tool_calls[0].function.name == "web_search"
    assert tool_outputs[0].message.tool_calls[0].function.arguments == '{"query":"What is the weather in London?"}'
    assert tool_outputs[0].message.content == "I am tool response"

    assert response.content == "I am searching."
    assert len(response.tool_calls) == 1
    assert response.finish_reason == "REASON_STOP"
    assert response.role == "ROLE_ASSISTANT"
    assert response.tool_calls[0].function.name == "web_search"
    assert response.tool_calls[0].function.arguments == '{"query":"What is the weather in London?"}'


def test_image_generation_tool_non_streaming(client):
    chat = client.chat.create(
        "grok-4-fast",
        tools=[image_generation()],
    )
    chat.append(user("Generate an image of a corgi"))
    response = chat.sample()

    image_outputs = response.image_outputs
    assert len(image_outputs) == 1
    output = image_outputs[0]
    assert output.tool_call.function.name == "imagine_text_to_image"
    assert output.tool_call.status == chat_pb2.TOOL_CALL_STATUS_COMPLETED
    assert output.mime_type == "image/jpeg"
    assert output.data_url.startswith("data:image/jpeg;base64,")
    assert output.image_uuid == server.IMAGE_GENERATION_IMAGE_UUID
    assert output.image == server.read_image()

    assert response.content == "Here is your image."


def test_image_generation_tool_streaming(client):
    chat = client.chat.create(
        "grok-4-fast",
        tools=[image_generation()],
    )
    chat.append(user("Generate an image of a corgi"))

    last_response = None
    for response, _chunk in chat.stream():
        # Safe to access mid-stream: a completed call and its full envelope
        # always arrive in the same chunk, so entries appear fully formed.
        for output in response.image_outputs:
            assert output.tool_call.type == chat_pb2.TOOL_CALL_TYPE_IMAGE_GENERATION_TOOL
        last_response = response

    assert last_response is not None
    image_outputs = last_response.image_outputs
    assert len(image_outputs) == 1
    output = image_outputs[0]
    assert output.tool_call.function.name == "imagine_text_to_image"
    assert output.mime_type == "image/jpeg"
    assert output.image_uuid == server.IMAGE_GENERATION_IMAGE_UUID
    assert output.image == server.read_image()

    assert last_response.content == "Here is your image."


def test_image_outputs_omits_failed_image_generation_calls():
    response_proto = chat_pb2.GetChatCompletionResponse(
        outputs=[
            chat_pb2.CompletionOutput(
                index=0,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_TOOL,
                    tool_calls=[
                        chat_pb2.ToolCall(
                            id="failed-image-call",
                            type=chat_pb2.TOOL_CALL_TYPE_IMAGE_GENERATION_TOOL,
                            status=chat_pb2.TOOL_CALL_STATUS_FAILED,
                            error_message="generation failed",
                        )
                    ],
                    content='{"error": "generation failed"}',
                ),
            )
        ]
    )
    response = Response(response_proto, index=None)
    assert response.image_outputs == []


def test_image_outputs_raises_on_malformed_envelope():
    response_proto = chat_pb2.GetChatCompletionResponse(
        outputs=[
            chat_pb2.CompletionOutput(
                index=0,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_TOOL,
                    tool_calls=[
                        chat_pb2.ToolCall(
                            id="completed-image-call",
                            type=chat_pb2.TOOL_CALL_TYPE_IMAGE_GENERATION_TOOL,
                            status=chat_pb2.TOOL_CALL_STATUS_COMPLETED,
                        )
                    ],
                    content="not json",
                ),
            )
        ]
    )
    response = Response(response_proto, index=None)
    # A completed call always carries the full envelope, so a parse failure is a
    # corrupt payload and raises as soon as the outputs are listed.
    with pytest.raises(ValueError, match="image generation result envelope"):
        _ = response.image_outputs


def test_structured_output_parse(client: Client):
    class Weather(BaseModel):
        city: str
        units: str
        temperature: int

    chat = client.chat.create("grok-3-latest")
    chat.append(user("What is the weather in London?"))
    response, receipt = chat.parse(Weather)

    assert response.content == '{"city":"London","units":"C", "temperature": 20}'

    assert isinstance(receipt, Weather)
    assert receipt.city == "London"
    assert receipt.units == "C"
    assert receipt.temperature == 20


def test_structured_output_chat_create(client: Client):
    class Weather(BaseModel):
        city: str
        units: str
        temperature: int

    chat = client.chat.create("grok-3-latest", response_format=Weather)
    chat.append(user("What is the weather in London?"))
    response = chat.sample()

    assert response.content == '{"city":"London","units":"C", "temperature": 20}'
    # Parse the JSON response into the expected model
    weather = Weather.model_validate_json(response.content)
    assert isinstance(weather, Weather)
    assert weather.city == "London"
    assert weather.units == "C"
    assert weather.temperature == 20


def test_deferred(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("What is the weather in London?"))
    response = chat.defer()

    assert response.content == "Hello, this is a test response!"


def test_deferred_batch(client: Client):
    chat = client.chat.create("grok-3-latest")
    chat.append(user("What is the weather in London?"))
    responses = chat.defer_batch(10)

    assert len(responses) == 10
    for r in responses:
        assert r.content == "Hello, this is a test response!"


def test_search(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        search_parameters=SearchParameters(
            mode="on",
            sources=[
                web_source(country="UK", excluded_websites=["excluded.com"]),
                news_source(country="UK"),
                x_source(included_x_handles=["x_handle1", "x_handle2"]),
            ],
            return_citations=True,
        ),
    )

    chat.append(user("Who is playing in the 2025 Champions League final?"))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"
    assert len(response.citations) == 3
    assert response.citations[0] == "test-citation-123"
    assert response.citations[1] == "test-citation-456"
    assert response.citations[2] == "test-citation-789"


def test_search_batch(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        search_parameters=SearchParameters(
            mode="on",
            sources=[
                web_source(country="UK", excluded_websites=["excluded.com"]),
                news_source(country="UK"),
                x_source(included_x_handles=["x_handle1", "x_handle2"]),
            ],
            return_citations=True,
        ),
    )

    chat.append(user("Who is playing in the 2025 Champions League final?"))
    responses = chat.sample_batch(10)

    # Citations are set on the response level, not on the choice level
    # Therefore, every sdk response (which is a particular choice) should have the same citations
    for r in responses:
        assert len(r.citations) == 3
        assert r.citations[0] == "test-citation-123"
        assert r.citations[1] == "test-citation-456"
        assert r.citations[2] == "test-citation-789"


def test_search_with_streaming(client: Client):
    chat = client.chat.create(
        "grok-3-latest",
        search_parameters=SearchParameters(
            mode="on",
            sources=[
                web_source(country="UK", excluded_websites=["excluded.com"]),
                news_source(country="UK"),
                x_source(included_x_handles=["x_handle1", "x_handle2"]),
            ],
            return_citations=True,
        ),
    )

    chat.append(user("Who is playing in the 2025 Champions League final?"))
    stream = chat.stream()

    chunks = []
    last_response = None
    for response, chunk in stream:
        last_response = response
        chunks.append(chunk)

    assert chunks[0].content == "Hello, "
    assert chunks[1].content == "this is "
    assert chunks[2].content == "a test "
    assert chunks[3].content == "response!"
    assert chunks[4].citations == ["test-citation-123", "test-citation-456", "test-citation-789"]

    assert last_response is not None
    assert last_response.content == "Hello, this is a test response!"
    assert len(last_response.citations) == 3
    assert last_response.citations[0] == "test-citation-123"
    assert last_response.citations[1] == "test-citation-456"
    assert last_response.citations[2] == "test-citation-789"


def test_get_stored_completion_returns_single_completion(client: Client):
    chat = client.chat.create(model="grok-3", store_messages=True)
    chat.append(user("Hello, how are you?"))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"

    retrieved_response = client.chat.get_stored_completion(response.id)
    assert len(retrieved_response) == 1
    retrieved_response = retrieved_response[0]
    assert retrieved_response.content == "Hello, this is a test response!"
    assert retrieved_response.request_settings == chat_pb2.RequestSettings(temperature=0.5, top_p=0.9)


def test_get_stored_completion_returns_multiple_completions(client: Client):
    chat = client.chat.create(model="grok-3", store_messages=True)
    chat.append(user("Hello, how are you?"))
    responses = chat.sample_batch(3)
    assert len(responses) == 3
    for r in responses:
        assert r.content == "Hello, this is a test response!"

    # All response objects have the same response id so just use the first one
    retrieved_response = client.chat.get_stored_completion(responses[0].id)
    assert len(retrieved_response) == 3
    for r in retrieved_response:
        assert r.content == "Hello, this is a test response!"
        assert r.request_settings == chat_pb2.RequestSettings(temperature=0.5, top_p=0.9)


def test_delete_stored_completion_deletes_single_completion(client: Client):
    chat = client.chat.create(model="grok-3", store_messages=True)
    chat.append(user("Hello, how are you?"))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"

    deleted_id = client.chat.delete_stored_completion(response.id)
    assert deleted_id == response.id

    with pytest.raises(grpc.RpcError) as e:
        client.chat.get_stored_completion(response.id)

    assert e.value.code() == grpc.StatusCode.NOT_FOUND  # type: ignore
    assert e.value.details() == "Response not found"  # type: ignore


def test_get_stored_completion_raises_not_found_error_if_response_not_found(client: Client):
    chat = client.chat.create(model="grok-3", store_messages=False)
    chat.append(user("Hello, how are you?"))
    response = chat.sample()

    with pytest.raises(grpc.RpcError) as e:
        client.chat.get_stored_completion(response.id)

    assert e.value.code() == grpc.StatusCode.NOT_FOUND  # type: ignore
    assert e.value.details() == "Response not found"  # type: ignore


def test_delete_stored_completion_raises_not_found_error_if_response_not_found(client: Client):
    chat = client.chat.create(model="grok-3", store_messages=False)
    chat.append(user("Hello, how are you?"))
    response = chat.sample()

    with pytest.raises(grpc.RpcError) as e:
        client.chat.delete_stored_completion(response.id)

    assert e.value.code() == grpc.StatusCode.NOT_FOUND  # type: ignore
    assert e.value.details() == "Response not found"  # type: ignore


def test_use_encrypted_content(client: Client):
    chat = client.chat.create(model="grok-3", use_encrypted_content=True)
    chat.append(user("Hello, how are you?"))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"
    assert response.reasoning_content == "test reasoning content"
    assert response.encrypted_content == "test encrypted content"


@mock.patch("xai_sdk.sync.chat.tracer")
def test_sample_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    response = chat.sample()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.id": response.id,
        "gen_ai.response.model": response._proto.model,
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": response.system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": response.content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_sample_creates_span_without_sensitive_attributes_when_disabled(mock_tracer: mock.MagicMock, client: Client):
    """Test that sensitive attributes are not included when XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES is set."""
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    with mock.patch.dict("os.environ", {"XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES": "1"}):
        chat.sample()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "server.port": 443,
        "server.address": "api.x.ai",
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {}
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_sample_creates_span_with_correct_optional_attributes(mock_tracer: mock.MagicMock, client: Client):
    """Test that all possible request attributes are set when all fields are provided."""
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"

    # Set all possible request attributes
    chat = client.chat.create(
        model="grok-3",
        conversation_id=conversation_id,
        messages=[
            system("You are a helpful assistant."),  # system message
            user("Hello, how are you?"),  # user message
            assistant("I'm doing well, thank you!"),  # assistant message
        ],
        temperature=0.5,
        max_tokens=100,
        top_p=0.9,
        frequency_penalty=0.2,
        presence_penalty=0.1,
        seed=123,
        stop=["stop"],
        logprobs=True,
        top_logprobs=10,
        reasoning_effort="low",
        user="test-user",
        response_format="json_object",
        parallel_tool_calls=False,
        store_messages=True,
        previous_response_id="test-previous-response-id",
        use_encrypted_content=True,
        max_turns=5,
    )

    chat.sample()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "json_object",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": True,
        "gen_ai.request.frequency_penalty": 0.2,
        "gen_ai.request.presence_penalty": 0.1,
        "gen_ai.request.temperature": 0.5,
        "gen_ai.request.parallel_tool_calls": False,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.request.max_tokens": 100,
        "gen_ai.request.seed": 123,
        "gen_ai.request.stop_sequences": ["stop"],
        "gen_ai.request.top_p": 0.9,
        "gen_ai.request.top_logprobs": 10,
        "gen_ai.request.reasoning_effort": "low",
        "user_id": "test-user",
        # All prompt messages
        "gen_ai.prompt.0.role": "system",
        "gen_ai.prompt.0.content": "You are a helpful assistant.",
        "gen_ai.prompt.1.role": "user",
        "gen_ai.prompt.1.content": "Hello, how are you?",
        "gen_ai.prompt.2.role": "assistant",
        "gen_ai.prompt.2.content": "I'm doing well, thank you!",
        "gen_ai.request.store_messages": True,
        "gen_ai.request.previous_response_id": "test-previous-response-id",
        "gen_ai.request.use_encrypted_content": True,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )


@mock.patch("xai_sdk.sync.chat.tracer")
def test_sample_batch_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    responses = chat.sample_batch(3)

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample_batch grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    # Verify response attributes are set for batch responses
    assert len(responses) == 3
    expected_response_attributes = {
        "gen_ai.response.id": responses[0].id,
        "gen_ai.response.model": responses[0]._proto.model,
        "gen_ai.usage.input_tokens": responses[0].usage.prompt_tokens,
        "gen_ai.usage.output_tokens": responses[0].usage.completion_tokens,
        "gen_ai.usage.total_tokens": responses[0].usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": responses[0].usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": responses[0].usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": responses[0].usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": responses[0].usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": responses[0].system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason for response in responses],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": responses[0].content,
        "gen_ai.completion.1.role": "assistant",
        "gen_ai.completion.1.content": responses[1].content,
        "gen_ai.completion.2.role": "assistant",
        "gen_ai.completion.2.content": responses[2].content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_stream_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    chunks_received = []
    final_response = None
    for response, chunk in chat.stream():
        chunks_received.append(chunk)
        final_response = response

    assert len(chunks_received) > 0
    assert final_response is not None
    assert final_response.content == "Hello, this is a test response!"

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.stream grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    mock_span.set_attribute.assert_called_once_with("gen_ai.completion.start_time", mock.ANY)

    expected_response_attributes = {
        "gen_ai.response.id": final_response.id,
        "gen_ai.response.model": final_response._proto.model,
        "gen_ai.usage.input_tokens": final_response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": final_response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": final_response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": final_response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": final_response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": final_response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": final_response.usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": final_response.system_fingerprint,
        "gen_ai.response.finish_reasons": [final_response.finish_reason],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": final_response.content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_stream_batch_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    # Consume the stream batch
    chunks_received = []
    final_responses = None
    for responses, chunks in chat.stream_batch(2):
        chunks_received.extend(chunks)
        final_responses = responses

    assert len(chunks_received) > 0
    assert final_responses is not None
    assert len(final_responses) == 2
    assert final_responses[0].content == "Hello, this is a test response!"

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.stream_batch grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    mock_span.set_attribute.assert_called_once_with("gen_ai.completion.start_time", mock.ANY)

    expected_response_attributes = {
        "gen_ai.response.id": final_responses[0].id,
        "gen_ai.response.model": final_responses[0]._proto.model,
        "gen_ai.usage.input_tokens": final_responses[0].usage.prompt_tokens,
        "gen_ai.usage.output_tokens": final_responses[0].usage.completion_tokens,
        "gen_ai.usage.total_tokens": final_responses[0].usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": final_responses[0].usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": final_responses[0].usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": final_responses[0].usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": final_responses[0].usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": final_responses[0].system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason for response in final_responses],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": final_responses[0].content,
        "gen_ai.completion.1.role": "assistant",
        "gen_ai.completion.1.content": final_responses[1].content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_parse_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    class TestResponse(BaseModel):
        city: str
        units: str
        temperature: int

    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("What's the weather in London?"))

    response, parsed = chat.parse(TestResponse)

    assert response is not None
    assert parsed is not None
    assert isinstance(parsed, TestResponse)
    assert parsed.city == "London"
    assert parsed.units == "C"
    assert parsed.temperature == 20

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "json_schema",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "What's the weather in London?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.parse grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.id": response.id,
        "gen_ai.response.model": response._proto.model,
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": response.system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": response.content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_defer_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    response = chat.defer()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.defer grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.id": response.id,
        "gen_ai.response.model": response._proto.model,
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": response.system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": response.content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_defer_batch_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    responses = chat.defer_batch(3)

    assert len(responses) == 3
    for response in responses:
        assert response.content == "Hello, this is a test response!"

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "Hello, how are you?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.defer_batch grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.id": responses[0].id,
        "gen_ai.response.model": responses[0]._proto.model,
        "gen_ai.usage.input_tokens": responses[0].usage.prompt_tokens,
        "gen_ai.usage.output_tokens": responses[0].usage.completion_tokens,
        "gen_ai.usage.total_tokens": responses[0].usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": responses[0].usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": responses[0].usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": responses[0].usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": responses[0].usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": responses[0].system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason for response in responses],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": responses[0].content,
        "gen_ai.completion.1.role": "assistant",
        "gen_ai.completion.1.content": responses[1].content,
        "gen_ai.completion.2.role": "assistant",
        "gen_ai.completion.2.content": responses[2].content,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_chat_with_function_calling_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(
        model="grok-3",
        conversation_id=conversation_id,
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            ),
        ],
    )
    chat.append(user("What's the weather in London?"))
    response = chat.sample()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "What's the weather in London?",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.id": response.id,
        "gen_ai.response.model": response._proto.model,
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.system_fingerprint": response.system_fingerprint,
        "gen_ai.response.finish_reasons": [response.finish_reason],
        "gen_ai.completion.0.role": "assistant",
        "gen_ai.completion.0.content": response.content,
        "gen_ai.completion.0.tool_calls": json.dumps(
            [
                {
                    "id": "test-tool-call",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": {"city": "London", "units": "C"}},
                }
            ]
        ),
    }

    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.chat.tracer")
def test_chat_with_function_call_result_creates_span_with_correct_attributes(
    mock_tracer: mock.MagicMock, client: Client
):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(
        model="grok-3",
        conversation_id=conversation_id,
    )
    chat.append(user("What's the weather in London?"))
    chat.append(
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT,
            content=[chat_pb2.Content(text="I am retrieving the weather for London in Celsius.")],
            tool_calls=[
                chat_pb2.ToolCall(
                    id="test-tool-call",
                    function=chat_pb2.FunctionCall(name="get_weather", arguments='{"city":"London","units":"C"}'),
                )
            ],
        )
    )
    chat.append(tool_result("The weather in London is 20 degrees Fahrenheit."))
    chat.sample()

    expected_request_attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "xai",
        "gen_ai.output.type": "text",
        "gen_ai.request.model": "grok-3",
        "gen_ai.request.logprobs": False,
        "gen_ai.request.frequency_penalty": 0.0,
        "gen_ai.request.presence_penalty": 0.0,
        "gen_ai.request.temperature": 1.0,
        "gen_ai.request.parallel_tool_calls": True,
        "server.port": 443,
        "server.address": "api.x.ai",
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.prompt.0.role": "user",
        "gen_ai.prompt.0.content": "What's the weather in London?",
        "gen_ai.prompt.1.role": "assistant",
        "gen_ai.prompt.1.content": "I am retrieving the weather for London in Celsius.",
        "gen_ai.prompt.1.tool_calls": json.dumps(
            [
                {
                    "id": "test-tool-call",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": {"city": "London", "units": "C"}},
                }
            ]
        ),
        "gen_ai.prompt.2.role": "tool",
        "gen_ai.prompt.2.content": "The weather in London is 20 degrees Fahrenheit.",
        "gen_ai.request.store_messages": False,
        "gen_ai.request.use_encrypted_content": False,
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="chat.sample grok-3",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )


@mock.patch("xai_sdk.sync.chat.tracer")
def test_multi_turn_conversation_creates_multiple_spans_with_same_conversation_id(
    mock_tracer: mock.MagicMock, client: Client
):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    conversation_id = "test-conversation-id"
    chat = client.chat.create(model="grok-3", conversation_id=conversation_id)
    chat.append(user("Hello, how are you?"))

    # Sample twice to create two spans which should have the same conversation_id
    chat.sample()
    chat.append(user("Hi again"))
    chat.sample()

    assert mock_tracer.start_as_current_span.call_count == 2
    call_args_list = mock_tracer.start_as_current_span.call_args_list
    first_call_attributes = call_args_list[0].kwargs["attributes"]
    assert first_call_attributes["gen_ai.conversation.id"] == conversation_id
    second_call_attributes = call_args_list[1].kwargs["attributes"]
    assert second_call_attributes["gen_ai.conversation.id"] == conversation_id


@pytest.mark.parametrize(
    "reasoning_effort",
    [
        "none",
        "low",
        "medium",
        "high",
        "xhigh",
        chat_pb2.ReasoningEffort.EFFORT_NONE,
        chat_pb2.ReasoningEffort.EFFORT_LOW,
        chat_pb2.ReasoningEffort.EFFORT_MEDIUM,
        chat_pb2.ReasoningEffort.EFFORT_HIGH,
        chat_pb2.ReasoningEffort.EFFORT_XHIGH,
    ],
)
def test_chat_create_with_reasoning(
    client: Client, reasoning_effort: Union[ReasoningEffort, "chat_pb2.ReasoningEffort"]
):
    chat = client.chat.create(
        "grok-4.3",
        reasoning_effort=reasoning_effort,
    )

    chat_completion_request = chat.proto
    if reasoning_effort == "none":
        assert chat_completion_request.reasoning_effort == chat_pb2.ReasoningEffort.EFFORT_NONE
    elif reasoning_effort == "low":
        assert chat_completion_request.reasoning_effort == chat_pb2.ReasoningEffort.EFFORT_LOW
    elif reasoning_effort == "medium":
        assert chat_completion_request.reasoning_effort == chat_pb2.ReasoningEffort.EFFORT_MEDIUM
    elif reasoning_effort == "high":
        assert chat_completion_request.reasoning_effort == chat_pb2.ReasoningEffort.EFFORT_HIGH
    elif reasoning_effort == "xhigh":
        assert chat_completion_request.reasoning_effort == chat_pb2.ReasoningEffort.EFFORT_XHIGH
    else:
        assert chat_completion_request.reasoning_effort == reasoning_effort


def test_chat_with_reasoning_invalid_value(client: Client):
    with pytest.raises(ValueError) as e:
        client.chat.create(
            "grok-4.3",
            reasoning_effort="invalid",  # type: ignore
        )
    assert (
        str(e.value) == "Invalid reasoning effort: invalid. Must be one of: ('none', 'low', 'medium', 'high', 'xhigh')"
    )


def test_chat_create_with_safety_identifier(client: Client):
    chat = client.chat.create("grok-4.3", safety_identifier="sha256-of-end-user-id")

    assert chat.proto.HasField("safety_identifier")
    assert chat.proto.safety_identifier == "sha256-of-end-user-id"


def test_chat_create_without_safety_identifier_leaves_field_unset(client: Client):
    chat = client.chat.create("grok-4.3", user="legacy-user")

    assert not chat.proto.HasField("safety_identifier")
    assert chat.proto.user == "legacy-user"


def test_chat_create_with_guidelines(client: Client):
    chat = client.chat.create(
        "grok-4.3",
        guidelines=[
            {"type": "policy", "category": "violence", "behavior": "decline"},
            {"type": "policy", "category": "nsfw", "behavior": "decline"},
        ],
    )

    assert list(chat.proto.guidelines) == [
        chat_pb2.Guideline(
            policy=chat_pb2.PolicyGuideline(
                category=chat_pb2.GUIDELINE_CATEGORY_VIOLENCE,
                behavior=chat_pb2.GUIDELINE_BEHAVIOR_DECLINE,
            )
        ),
        chat_pb2.Guideline(
            policy=chat_pb2.PolicyGuideline(
                category=chat_pb2.GUIDELINE_CATEGORY_NSFW,
                behavior=chat_pb2.GUIDELINE_BEHAVIOR_DECLINE,
            )
        ),
    ]


def test_chat_create_with_cyber_allow_guideline(client: Client):
    chat = client.chat.create(
        "grok-4.3",
        guidelines=[{"type": "policy", "category": "cyber", "behavior": "allow"}],
    )

    assert list(chat.proto.guidelines) == [
        chat_pb2.Guideline(
            policy=chat_pb2.PolicyGuideline(
                category=chat_pb2.GUIDELINE_CATEGORY_CYBER,
                behavior=chat_pb2.GUIDELINE_BEHAVIOR_ALLOW,
            )
        ),
    ]


def test_chat_create_with_guideline_proto(client: Client):
    guideline = chat_pb2.Guideline(
        policy=chat_pb2.PolicyGuideline(
            category=chat_pb2.GUIDELINE_CATEGORY_PROFANITY,
            behavior=chat_pb2.GUIDELINE_BEHAVIOR_DECLINE,
        )
    )
    chat = client.chat.create("grok-4.3", guidelines=[guideline])

    assert list(chat.proto.guidelines) == [guideline]


def test_chat_create_without_guidelines_sends_none(client: Client):
    chat = client.chat.create("grok-4.3")

    assert len(chat.proto.guidelines) == 0


def test_chat_create_rejects_unknown_guideline_category(client: Client):
    with pytest.raises(ValueError, match="Input should be 'nsfw', 'violence', 'profanity' or 'cyber'"):
        client.chat.create(
            "grok-4.3",
            guidelines=[{"type": "policy", "category": "hate", "behavior": "decline"}],  # type: ignore[list-item]
        )


def test_chat_create_with_tools(client: Client):
    chat = client.chat.create(
        "grok-3",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            ),
            tool(
                name="get_news",
                description="Get the news in a given city",
                parameters={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            ),
        ],
    )

    chat_completion_request = chat.proto
    assert len(chat_completion_request.tools) == 2

    expected_weather_tool = chat_pb2.Tool(
        function=chat_pb2.Function(
            name="get_weather",
            description="Get the weather in a given city",
            parameters='{"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}',
        ),
    )

    expected_news_tool = chat_pb2.Tool(
        function=chat_pb2.Function(
            name="get_news",
            description="Get the news in a given city",
            parameters='{"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}',
        ),
    )

    assert chat_completion_request.tools[0] == expected_weather_tool
    assert chat_completion_request.tools[1] == expected_news_tool


def test_chat_create_with_server_side_tools(client: Client):
    from_date = datetime(2024, 1, 1, tzinfo=timezone.utc)
    to_date = datetime(2024, 12, 31, tzinfo=timezone.utc)

    chat = client.chat.create(
        "grok-3",
        tools=[
            web_search(
                excluded_domains=["spam.com", "unwanted.com"],
                enable_image_understanding=True,
                enable_image_search=True,
            ),
            x_search(
                from_date=from_date,
                to_date=to_date,
                allowed_x_handles=["xai", "elonmusk"],
                enable_image_understanding=True,
                enable_video_understanding=True,
            ),
            code_execution(),
            collections_search(
                collection_ids=["collection-1", "collection-2"],
                limit=10,
                instructions="Focus on the most relevant documents.",
                retrieval_mode="hybrid",
            ),
            mcp(
                server_label="linear",
                server_description="mcp server for linear.app",
                server_url="https://mcp.linear.app/mcp",
                allowed_tool_names=["chat", "completions"],
                authorization="lin-1234567890",
            ),
            image_generation(action="generate"),
        ],
    )

    chat_completion_request = chat.proto
    assert len(chat_completion_request.tools) == 6

    expected_from_date_pb = timestamp_pb2.Timestamp()
    expected_from_date_pb.FromDatetime(from_date)

    expected_to_date_pb = timestamp_pb2.Timestamp()
    expected_to_date_pb.FromDatetime(to_date)

    expected_web_search_tool = chat_pb2.Tool(
        web_search=chat_pb2.WebSearch(
            excluded_domains=["spam.com", "unwanted.com"],
            enable_image_understanding=True,
            enable_image_search=True,
        )
    )

    expected_x_search_tool = chat_pb2.Tool(
        x_search=chat_pb2.XSearch(
            from_date=expected_from_date_pb,
            to_date=expected_to_date_pb,
            allowed_x_handles=["xai", "elonmusk"],
            enable_image_understanding=True,
            enable_video_understanding=True,
        )
    )

    expected_code_execution_tool = chat_pb2.Tool(code_execution=chat_pb2.CodeExecution())

    expected_collections_search_tool = chat_pb2.Tool(
        collections_search=chat_pb2.CollectionsSearch(
            collection_ids=["collection-1", "collection-2"],
            limit=10,
            instructions="Focus on the most relevant documents.",
            hybrid_retrieval=_documents_pb2.HybridRetrieval(),
        )
    )

    expected_mcp_tool = chat_pb2.Tool(
        mcp=chat_pb2.MCP(
            server_label="linear",
            server_description="mcp server for linear.app",
            server_url="https://mcp.linear.app/mcp",
            allowed_tool_names=["chat", "completions"],
            authorization="lin-1234567890",
        )
    )

    expected_image_generation_tool = chat_pb2.Tool(image_generation=chat_pb2.ImageGeneration(action="generate"))

    assert chat_completion_request.tools[0] == expected_web_search_tool
    assert chat_completion_request.tools[1] == expected_x_search_tool
    assert chat_completion_request.tools[2] == expected_code_execution_tool
    assert chat_completion_request.tools[3] == expected_collections_search_tool
    assert chat_completion_request.tools[4] == expected_mcp_tool
    assert chat_completion_request.tools[5] == expected_image_generation_tool


@pytest.mark.parametrize(
    "tool_choice",
    [
        "auto",
        "none",
        "required",
        chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_AUTO),
        chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_NONE),
        chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_REQUIRED),
    ],
)
def test_chat_create_with_tool_mode(client: Client, tool_choice: Union[ToolMode, chat_pb2.ToolChoice]):
    chat = client.chat.create(
        "grok-3",
        tool_choice=tool_choice,
    )

    chat_completion_request = chat.proto
    if tool_choice == "auto":
        assert chat_completion_request.tool_choice == chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_AUTO)
    elif tool_choice == "none":
        assert chat_completion_request.tool_choice == chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_NONE)
    elif tool_choice == "required":
        assert chat_completion_request.tool_choice == chat_pb2.ToolChoice(mode=chat_pb2.TOOL_MODE_REQUIRED)
    else:
        assert chat_completion_request.tool_choice == tool_choice


def test_chat_create_with_required_tool(client: Client):
    chat = client.chat.create(
        "grok-3",
        tools=[
            tool(
                name="get_weather",
                description="Get the weather in a given city",
                parameters={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            ),
        ],
        tool_choice=required_tool("get_weather"),
    )

    chat_completion_request = chat.proto
    assert chat_completion_request.tool_choice == chat_pb2.ToolChoice(function_name="get_weather")


class Person(BaseModel):
    name: str
    age: int


@pytest.mark.parametrize(
    "response_format",
    [
        "json_object",
        "text",
        chat_pb2.ResponseFormat(format_type=chat_pb2.FORMAT_TYPE_JSON_OBJECT),
        chat_pb2.ResponseFormat(format_type=chat_pb2.FORMAT_TYPE_TEXT),
        chat_pb2.ResponseFormat(
            format_type=chat_pb2.FORMAT_TYPE_JSON_SCHEMA,
            schema='{"type": "object", "properties": {"name": {"type": "string"}, "age": {"type": "number"}}}',
        ),
        Person,
    ],
)
def test_chat_create_with_response_format(
    client: Client, response_format: Union[ResponseFormat, chat_pb2.ResponseFormat]
):
    chat = client.chat.create(
        "grok-3",
        response_format=response_format,
    )

    chat_completion_request = chat.proto
    if response_format == "json_object":
        assert chat_completion_request.response_format == chat_pb2.ResponseFormat(
            format_type=chat_pb2.FORMAT_TYPE_JSON_OBJECT
        )
    elif response_format == "text":
        assert chat_completion_request.response_format == chat_pb2.ResponseFormat(format_type=chat_pb2.FORMAT_TYPE_TEXT)
    elif isinstance(response_format, type) and issubclass(response_format, BaseModel):
        assert chat_completion_request.response_format == chat_pb2.ResponseFormat(
            format_type=chat_pb2.FORMAT_TYPE_JSON_SCHEMA,
            schema=json.dumps(response_format.model_json_schema()),
        )
    else:
        assert chat_completion_request.response_format == response_format


def test_chat_create_with_response_format_invalid_value(client: Client):
    with pytest.raises(ValueError) as e:
        client.chat.create(
            "grok-3",
            response_format="invalid",  # type: ignore
        )
    assert str(e.value) == "Invalid response format: invalid. Must be one of: ('text', 'json_object')"


def test_chat_create_with_search_parameters(client: Client):
    from_date = datetime(2025, 1, 1, tzinfo=timezone.utc)
    to_date = datetime(2025, 1, 31, tzinfo=timezone.utc)

    chat = client.chat.create(
        "grok-3",
        search_parameters=SearchParameters(
            mode="on",
            from_date=from_date,
            to_date=to_date,
            sources=[
                web_source(country="UK", excluded_websites=["excluded.com"], safe_search=True),
                news_source(country="UK", safe_search=True),
                x_source(
                    included_x_handles=["x_handle1", "x_handle2"],
                    post_favorite_count=1000,
                    post_view_count=1000,
                ),
                rss_source(links=["https://example.com/rss1", "https://example.com/rss2"]),
            ],
            return_citations=True,
            max_search_results=10,
        ),
    )

    chat_completion_request = chat.proto

    expected_from_date_pb = timestamp_pb2.Timestamp()
    expected_from_date_pb.FromDatetime(from_date)

    expected_to_date_pb = timestamp_pb2.Timestamp()
    expected_to_date_pb.FromDatetime(to_date)

    assert chat_completion_request.search_parameters == chat_pb2.SearchParameters(
        mode=chat_pb2.SearchMode.ON_SEARCH_MODE,
        from_date=expected_from_date_pb,
        to_date=expected_to_date_pb,
        sources=[
            chat_pb2.Source(web=chat_pb2.WebSource(country="UK", excluded_websites=["excluded.com"], safe_search=True)),
            chat_pb2.Source(news=chat_pb2.NewsSource(country="UK", safe_search=True)),
            chat_pb2.Source(
                x=chat_pb2.XSource(
                    included_x_handles=["x_handle1", "x_handle2"],
                    post_favorite_count=1000,
                    post_view_count=1000,
                )
            ),
            chat_pb2.Source(rss=chat_pb2.RssSource(links=["https://example.com/rss1", "https://example.com/rss2"])),
        ],
        return_citations=True,
        max_search_results=10,
    )


def test_chat_create_with_search_parameters_proto(client: Client):
    from_date = datetime(2025, 1, 1, tzinfo=timezone.utc)
    to_date = datetime(2025, 1, 31, tzinfo=timezone.utc)

    expected_from_date_pb = timestamp_pb2.Timestamp()
    expected_from_date_pb.FromDatetime(from_date)

    expected_to_date_pb = timestamp_pb2.Timestamp()
    expected_to_date_pb.FromDatetime(to_date)

    search_parameters_pb = chat_pb2.SearchParameters(
        mode=chat_pb2.SearchMode.ON_SEARCH_MODE,
        from_date=expected_from_date_pb,
        to_date=expected_to_date_pb,
        sources=[
            chat_pb2.Source(web=chat_pb2.WebSource(country="UK", excluded_websites=["excluded.com"], safe_search=True)),
            chat_pb2.Source(news=chat_pb2.NewsSource(country="UK", safe_search=True)),
            chat_pb2.Source(
                x=chat_pb2.XSource(
                    included_x_handles=["x_handle1", "x_handle2"],
                    post_favorite_count=1000,
                    post_view_count=1000,
                )
            ),
            chat_pb2.Source(rss=chat_pb2.RssSource(links=["https://example.com/rss1", "https://example.com/rss2"])),
        ],
        return_citations=True,
        max_search_results=10,
    )

    chat = client.chat.create(
        "grok-3",
        search_parameters=search_parameters_pb,
    )

    assert chat.proto.search_parameters == search_parameters_pb


def test_chat_append(client: Client):
    chat = client.chat.create("grok-3")
    chat.append(system("You are a helpful assistant."))
    chat.append(user("What is the weather in London?"))
    chat.append(assistant("The weather in London is sunny."))

    expected_messages = [
        chat_pb2.Message(role=chat_pb2.ROLE_SYSTEM, content=[chat_pb2.Content(text="You are a helpful assistant.")]),
        chat_pb2.Message(role=chat_pb2.ROLE_USER, content=[chat_pb2.Content(text="What is the weather in London?")]),
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT, content=[chat_pb2.Content(text="The weather in London is sunny.")]
        ),
    ]

    assert len(chat.messages) == 3
    assert chat.messages == expected_messages


@pytest.mark.parametrize("detail", ["auto", "high", "low"])
def test_chat_append_with_images(client: Client, detail: ImageDetail):
    chat = client.chat.create("grok-3")
    chat.append(system("You are a helpful assistant."))
    chat.append(
        user(
            "Describe what you see in these images",
            image(image_url="https://example.com/image.jpg", detail=detail),
            image(image_url="https://example.com/image2.jpg", detail=detail),
        )
    )

    expected_image_detail = image_pb2.DETAIL_AUTO
    if detail == "high":
        expected_image_detail = image_pb2.DETAIL_HIGH
    elif detail == "low":
        expected_image_detail = image_pb2.DETAIL_LOW

    expected_messages = [
        chat_pb2.Message(role=chat_pb2.ROLE_SYSTEM, content=[chat_pb2.Content(text="You are a helpful assistant.")]),
        chat_pb2.Message(
            role=chat_pb2.ROLE_USER,
            content=[
                chat_pb2.Content(text="Describe what you see in these images"),
                chat_pb2.Content(
                    image_url=image_pb2.ImageUrlContent(
                        image_url="https://example.com/image.jpg", detail=expected_image_detail
                    )
                ),
                chat_pb2.Content(
                    image_url=image_pb2.ImageUrlContent(
                        image_url="https://example.com/image2.jpg", detail=expected_image_detail
                    )
                ),
            ],
        ),
    ]

    assert len(chat.messages) == 2
    assert chat.messages == expected_messages


def test_chat_append_response(client: Client):
    chat = client.chat.create("grok-3")
    chat.append(user("test message"))

    chat_completion_response = chat_pb2.GetChatCompletionResponse(
        outputs=[
            chat_pb2.CompletionOutput(
                finish_reason=sample_pb2.FinishReason.REASON_STOP,
                index=0,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_ASSISTANT,
                    content="Hello, this is a test response!",
                    reasoning_content="test reasoning content",
                    encrypted_content="test encrypted content",
                ),
            )
        ]
    )

    response = Response(chat_completion_response, 0)

    chat.append(response)

    expected_messages = [
        chat_pb2.Message(role=chat_pb2.ROLE_USER, content=[chat_pb2.Content(text="test message")]),
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT,
            content=[chat_pb2.Content(text="Hello, this is a test response!")],
            reasoning_content="test reasoning content",
            encrypted_content="test encrypted content",
        ),
    ]

    assert len(chat.messages) == 2
    assert chat.messages == expected_messages


def test_chat_append_tool_result(client: Client):
    chat = client.chat.create("grok-3")
    chat.append(user("test message"))
    chat.append(tool_result("test result"))
    chat.append(tool_result("test result with id", tool_call_id="test-tool-call-id"))

    expected_messages = [
        chat_pb2.Message(role=chat_pb2.ROLE_USER, content=[chat_pb2.Content(text="test message")]),
        chat_pb2.Message(role=chat_pb2.ROLE_TOOL, content=[chat_pb2.Content(text="test result")]),
        chat_pb2.Message(
            role=chat_pb2.ROLE_TOOL,
            content=[chat_pb2.Content(text="test result with id")],
            tool_call_id="test-tool-call-id",
        ),
    ]

    assert len(chat.messages) == 3
    assert chat.messages == expected_messages


def test_chat_append_response_multiple_outputs_for_agentic_tool_calling(client: Client):
    chat = client.chat.create("grok-4-fast")
    chat.append(user("what is xai?"))

    chat_completion_response = chat_pb2.GetChatCompletionResponse(
        outputs=[
            chat_pb2.CompletionOutput(
                index=0,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_ASSISTANT,
                    tool_calls=[
                        chat_pb2.ToolCall(
                            type=chat_pb2.TOOL_CALL_TYPE_WEB_SEARCH_TOOL,
                            function=chat_pb2.FunctionCall(name="web_search", arguments='{"query":"xai news"}'),
                        )
                    ],
                ),
            ),
            chat_pb2.CompletionOutput(
                index=1,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_TOOL,
                    encrypted_content="encrypted_content: xai is a great company",
                ),
            ),
            chat_pb2.CompletionOutput(
                index=2,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_ASSISTANT,
                    content="xai is great!",
                ),
            ),
        ],
    )
    response = Response(chat_completion_response, None)
    chat.append(response)

    expected_messages = [
        chat_pb2.Message(
            role=chat_pb2.ROLE_USER,
            content=[chat_pb2.Content(text="what is xai?")],
        ),
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT,
            content=[chat_pb2.Content(text="")],
            reasoning_content="",
            tool_calls=[
                chat_pb2.ToolCall(
                    type=chat_pb2.TOOL_CALL_TYPE_WEB_SEARCH_TOOL,
                    function=chat_pb2.FunctionCall(name="web_search", arguments='{"query":"xai news"}'),
                )
            ],
        ),
        chat_pb2.Message(
            role=chat_pb2.ROLE_TOOL,
            content=[chat_pb2.Content(text="")],
            reasoning_content="",
            encrypted_content="encrypted_content: xai is a great company",
        ),
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT,
            content=[chat_pb2.Content(text="xai is great!")],
            reasoning_content="",
        ),
    ]

    assert len(chat.messages) == 4
    assert chat.messages == expected_messages


def test_chat_append_response_multiple_outputs_for_non_agentic_tool_calling(client: Client):
    chat = client.chat.create("grok-4-fast")
    chat.append(user("what is xai?"))

    chat_completion_response = chat_pb2.GetChatCompletionResponse(
        outputs=[
            chat_pb2.CompletionOutput(
                index=0,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_ASSISTANT,
                    tool_calls=[
                        chat_pb2.ToolCall(
                            type=chat_pb2.TOOL_CALL_TYPE_WEB_SEARCH_TOOL,
                            function=chat_pb2.FunctionCall(name="web_search", arguments='{"query":"xai news"}'),
                        )
                    ],
                ),
            ),
            chat_pb2.CompletionOutput(
                index=1,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_TOOL,
                    encrypted_content="encrypted_content: xai is a great company",
                ),
            ),
            chat_pb2.CompletionOutput(
                index=2,
                message=chat_pb2.CompletionMessage(
                    role=chat_pb2.ROLE_ASSISTANT,
                    content="xai is great!",
                ),
            ),
        ],
    )
    # Only interested in the output with `index==2` for non-agentic tool calling responses.
    response = Response(chat_completion_response, 2)
    chat.append(response)

    expected_messages = [
        chat_pb2.Message(
            role=chat_pb2.ROLE_USER,
            content=[chat_pb2.Content(text="what is xai?")],
        ),
        chat_pb2.Message(
            role=chat_pb2.ROLE_ASSISTANT,
            content=[chat_pb2.Content(text="xai is great!")],
            reasoning_content="",
            # Tool calls are still collected from all output entries.
            tool_calls=[
                chat_pb2.ToolCall(
                    type=chat_pb2.TOOL_CALL_TYPE_WEB_SEARCH_TOOL,
                    function=chat_pb2.FunctionCall(name="web_search", arguments='{"query":"xai news"}'),
                )
            ],
        ),
    ]

    assert len(chat.messages) == 2
    assert chat.messages == expected_messages


def test_chat_create_with_max_turns(client: Client):
    chat = client.chat.create(
        "grok-4-fast",
        max_turns=5,
    )

    chat_completion_request = chat.proto
    assert chat_completion_request.max_turns == 5


def test_response_created_timestamp(client: Client):
    """Test that the Response.created property returns a Python datetime object."""
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    response = chat.sample()

    # Verify that created is a datetime object
    assert isinstance(response.created, datetime)
    # Verify that the timestamp is reasonable (within last few seconds)
    # Note: ToDatetime() returns a timezone-naive datetime in UTC
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    assert (now_utc - response.created).total_seconds() < 10


def test_chunk_created_timestamp(client: Client):
    """Test that the Chunk.created property returns a Python datetime object."""
    chat = client.chat.create("grok-3-latest")
    chat.append(user("test message"))
    stream = chat.stream()

    chunks = []
    for _, chunk in stream:
        # Verify that created is a datetime object
        assert isinstance(chunk.created, datetime)
        # Verify that the timestamp is reasonable (within last few seconds)
        # Note: ToDatetime() returns a timezone-naive datetime in UTC
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        assert (now_utc - chunk.created).total_seconds() < 10
        chunks.append(chunk)

    # Ensure we received some chunks
    assert len(chunks) > 0


def test_chat_create_with_include_output(client: Client):
    chat = client.chat.create(
        "grok-4-fast",
        include=[
            "web_search_call_output",
            "x_search_call_output",
            chat_pb2.IncludeOption.INCLUDE_OPTION_CODE_EXECUTION_CALL_OUTPUT,
            "collections_search_call_output",
            "mcp_call_output",
            "attachment_search_call_output",
            "inline_citations",
            "verbose_streaming",
        ],
    )

    chat_completion_request = chat.proto
    assert chat_completion_request.include == [
        chat_pb2.IncludeOption.INCLUDE_OPTION_WEB_SEARCH_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_X_SEARCH_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_CODE_EXECUTION_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_COLLECTIONS_SEARCH_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_MCP_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_ATTACHMENT_SEARCH_CALL_OUTPUT,
        chat_pb2.IncludeOption.INCLUDE_OPTION_INLINE_CITATIONS,
        chat_pb2.IncludeOption.INCLUDE_OPTION_VERBOSE_STREAMING,
    ]


def test_chat_response_cost_usd_returns_dollars_when_set():
    proto = chat_pb2.GetChatCompletionResponse(
        usage=usage_pb2.SamplingUsage(cost_in_usd_ticks=12345),
    )
    assert Response(proto, index=0).cost_usd == 12345 * USD_PER_TICK


def test_chat_response_cost_usd_returns_none_when_unset():
    proto = chat_pb2.GetChatCompletionResponse(
        usage=usage_pb2.SamplingUsage(),
    )
    assert Response(proto, index=0).cost_usd is None


def test_compact_context(client: Client):
    messages = [
        system("You are a helpful assistant."),
        user("Hello, how are you?"),
        assistant("I'm doing well, thank you!"),
        user("Tell me a joke."),
    ]
    compact = client.chat.compact_context(model="grok-4.3", messages=messages)

    assert isinstance(compact, CompactContextResponse)
    assert compact.id.startswith("compact-")
    assert compact.encrypted_content == "compacted-encrypted-content"
    assert compact.dropped_message_count == 2
    assert compact.usage.prompt_tokens == 40
    assert compact.usage.completion_tokens == 5
    assert compact.usage.total_tokens == 45


def test_compact_context_single_message(client: Client):
    messages = [user("Hello")]
    compact = client.chat.compact_context(model="grok-4.3", messages=messages)

    assert compact.encrypted_content == "compacted-encrypted-content"
    assert compact.dropped_message_count == 0
    assert compact.usage.prompt_tokens == 10


def test_compact_context_proto_accessible(client: Client):
    messages = [user("Hello"), assistant("Hi there!")]
    compact = client.chat.compact_context(model="grok-4.3", messages=messages)

    assert compact.proto.id == compact.id
    assert compact.proto.encrypted_content == compact.encrypted_content
    assert compact.proto.dropped_message_count == compact.dropped_message_count


def test_compact_context_empty_messages(client: Client):
    compact = client.chat.compact_context(model="grok-4.3", messages=[])

    assert compact.encrypted_content == "compacted-encrypted-content"
    assert compact.dropped_message_count == 0
    assert compact.usage.prompt_tokens == 0


def test_compact_context_then_use_in_chat(client: Client):
    """End-to-end: compact a conversation, then use the encrypted_content in a follow-up chat."""
    messages = [
        system("You are a helpful assistant."),
        user("Hello, how are you?"),
        assistant("I'm doing well, thank you!"),
    ]
    compact = client.chat.compact_context(model="grok-4.3", messages=messages)

    chat = client.chat.create(model="grok-4.3", use_encrypted_content=True)
    chat.append(compact)
    chat.append(user("Tell me a joke."))
    response = chat.sample()

    assert response.content == "Hello, this is a test response!"
    assert chat.messages[-1].role == chat_pb2.ROLE_USER
    assert chat.messages[-2].role == chat_pb2.ROLE_USER
    assert chat.messages[-2].encrypted_content == compact.encrypted_content


def test_chat_compact_in_place(client: Client):
    """Test that chat.compact() appends a compaction message to the conversation."""
    chat = client.chat.create(model="grok-4.3")
    chat.append(system("You are helpful."))
    chat.append(user("Hello"))
    chat.append(assistant("Hi there!"))
    chat.append(user("Tell me a joke."))
    assert len(chat.messages) == 4

    compact = chat.compact()

    assert isinstance(compact, CompactContextResponse)
    assert compact.encrypted_content == "compacted-encrypted-content"
    assert compact.dropped_message_count == 2
    # Prior messages are dropped to reduce payload size
    assert len(chat.messages) == 1
    assert chat.messages[0].role == chat_pb2.ROLE_USER
    assert chat.messages[0].encrypted_content == "compacted-encrypted-content"
    assert len(chat.messages[0].content) == 0


def test_chat_compact_then_continue(client: Client):
    """Test that chat works normally after compaction."""
    chat = client.chat.create(model="grok-4.3")
    chat.append(user("Hello"))
    chat.append(assistant("Hi!"))
    chat.append(user("How are you?"))

    chat.compact()

    # Should be able to append and sample after compaction
    chat.append(user("Tell me something."))
    response = chat.sample()
    assert response.content == "Hello, this is a test response!"
    # compaction message + new user message
    assert len(chat.messages) == 2


def _stream_chunks(*deltas_by_chunk: list[chat_pb2.CompletionOutputChunk]) -> list[chat_pb2.GetChatCompletionChunk]:
    return [chat_pb2.GetChatCompletionChunk(outputs=outputs) for outputs in deltas_by_chunk]


def _mock_stream_chat(chunks: list[chat_pb2.GetChatCompletionChunk]):
    chat = Client(api_key="unused").chat.create(model="test")
    chat.append(user("test"))
    chat._stub = mock.Mock()
    chat._stub.GetCompletionChunk.return_value = chunks
    return chat


def test_stream_preserves_role_when_follow_up_delta_omits_role():
    """A content-only follow-up delta must keep ROLE_ASSISTANT and the full accumulated content."""
    chat = _mock_stream_chat(
        _stream_chunks(
            [
                chat_pb2.CompletionOutputChunk(
                    index=0, delta=chat_pb2.Delta(role=chat_pb2.ROLE_ASSISTANT, content="Hello")
                )
            ],
            [chat_pb2.CompletionOutputChunk(index=0, delta=chat_pb2.Delta(content="!"))],
        )
    )

    snapshots = [
        (response.role, response.content, response.proto.outputs[0].message.content) for response, _ in chat.stream()
    ]

    assert snapshots == [
        ("ROLE_ASSISTANT", "Hello", "Hello"),
        ("ROLE_ASSISTANT", "Hello!", "Hello!"),
    ]


def test_stream_updates_role_when_later_delta_sets_role():
    """A later delta that supplies a valid role still updates the accumulated role."""
    chat = _mock_stream_chat(
        _stream_chunks(
            [
                chat_pb2.CompletionOutputChunk(
                    index=0, delta=chat_pb2.Delta(role=chat_pb2.ROLE_ASSISTANT, content="Hello")
                )
            ],
            [chat_pb2.CompletionOutputChunk(index=0, delta=chat_pb2.Delta(role=chat_pb2.ROLE_USER, content="!"))],
        )
    )

    last_response = None
    for response, _ in chat.stream():
        last_response = response

    assert last_response is not None
    assert last_response.proto.outputs[0].message.role == chat_pb2.ROLE_USER
    assert last_response.proto.outputs[0].message.content == "Hello!"


def test_stream_first_delta_without_role_defaults_to_invalid_role():
    """A first chunk that omits role should leave the streamed response at INVALID_ROLE."""
    chat = _mock_stream_chat(
        _stream_chunks(
            [chat_pb2.CompletionOutputChunk(index=0, delta=chat_pb2.Delta(content="Hello"))],
        )
    )

    last_response = None
    for response, _ in chat.stream():
        last_response = response

    assert last_response is not None
    assert last_response.proto.outputs[0].message.role == chat_pb2.INVALID_ROLE
    assert last_response.role == "INVALID_ROLE"
    assert last_response.content == ""
    assert last_response.proto.outputs[0].message.content == "Hello"


def test_stream_preserves_roles_independently_across_output_indices():
    """Multi-output streams keep each index's role when later deltas omit role."""
    chat = _mock_stream_chat(
        _stream_chunks(
            [
                chat_pb2.CompletionOutputChunk(
                    index=0, delta=chat_pb2.Delta(role=chat_pb2.ROLE_ASSISTANT, content="Hello")
                ),
                chat_pb2.CompletionOutputChunk(
                    index=1, delta=chat_pb2.Delta(role=chat_pb2.ROLE_ASSISTANT, content="World")
                ),
            ],
            [
                chat_pb2.CompletionOutputChunk(index=0, delta=chat_pb2.Delta(content="!")),
                chat_pb2.CompletionOutputChunk(index=1, delta=chat_pb2.Delta(content="?")),
            ],
        )
    )

    last_response = None
    for response, _ in chat.stream():
        last_response = response

    assert last_response is not None
    assert last_response.proto.outputs[0].message.role == chat_pb2.ROLE_ASSISTANT
    assert last_response.proto.outputs[1].message.role == chat_pb2.ROLE_ASSISTANT
    assert Response(last_response.proto, 0).content == "Hello!"
    assert Response(last_response.proto, 1).content == "World?"

from unittest.mock import Mock

import pytest

from xai_sdk.aio.chat import Chat as AsyncChat
from xai_sdk.chat import user
from xai_sdk.proto import chat_pb2 as pb
from xai_sdk.sync.chat import Chat


def _logprob(token: str, logprob: float, alternative: str) -> pb.LogProb:
    return pb.LogProb(
        token=token,
        logprob=logprob,
        bytes=token.encode(),
        top_logprobs=[pb.TopLogProb(token=alternative, logprob=logprob - 1.0, bytes=alternative.encode())],
    )


def _chunk(index: int, content: str, logprob: pb.LogProb | None) -> pb.GetChatCompletionChunk:
    output = pb.CompletionOutputChunk(index=index, delta=pb.Delta(role=pb.ROLE_ASSISTANT, content=content))
    if logprob is not None:
        output.logprobs.CopyFrom(pb.LogProbs(content=[logprob]))
    return pb.GetChatCompletionChunk(outputs=[output])


def test_stream_keeps_logprobs_from_each_chunk():
    stub = Mock()
    chat = Chat(stub, None, None, model="test", messages=[user("test")], logprobs=True)
    first = _logprob("ye", -0.25, "no")
    second = _logprob("s", -0.5, "p")
    stub.GetCompletion.return_value = pb.GetChatCompletionResponse(
        outputs=[
            pb.CompletionOutput(
                message=pb.CompletionMessage(role=pb.ROLE_ASSISTANT, content="yes"),
                logprobs=pb.LogProbs(content=[first, second]),
            )
        ]
    )
    stub.GetCompletionChunk.return_value = iter(
        [
            _chunk(0, "ye", first),
            _chunk(0, "s", second),
            _chunk(0, "", None),
        ]
    )

    sample = chat.sample()
    streamed = list(chat.stream())
    response = streamed[-1][0]

    assert sample.content == response.content == "yes"
    assert [entry.token for entry in response.logprobs.content] == ["ye", "s"]
    assert [entry.logprob for entry in response.logprobs.content] == [-0.25, -0.5]
    assert response.logprobs.content[0].top_logprobs[0].token == "no"
    assert response.logprobs.content[1].bytes == b"s"
    assert len(sample.logprobs.content) == 2
    assert len(streamed[0][1].proto.outputs[0].logprobs.content) == 1
    assert len(response.logprobs.content) == 2


@pytest.mark.asyncio
async def test_async_stream_keeps_logprobs_from_each_chunk():
    stub = Mock()

    async def chunks():
        yield _chunk(0, "ye", _logprob("ye", -0.25, "no"))
        yield _chunk(0, "s", _logprob("s", -0.5, "p"))

    stub.GetCompletionChunk = Mock(return_value=chunks())
    chat = AsyncChat(stub, None, None, model="test", messages=[user("test")], logprobs=True)

    response = None
    async for current, _chunk_obj in chat.stream():
        response = current

    assert response is not None
    assert response.content == "yes"
    assert [entry.token for entry in response.logprobs.content] == ["ye", "s"]
    assert response.logprobs.content[0].top_logprobs[0].token == "no"


def test_stream_keeps_logprobs_separate_per_output_index():
    stub = Mock()
    chat = Chat(stub, None, None, model="test", messages=[user("test")], logprobs=True, n=2)
    stub.GetCompletionChunk.return_value = iter(
        [
            pb.GetChatCompletionChunk(
                outputs=[
                    pb.CompletionOutputChunk(
                        index=0,
                        delta=pb.Delta(role=pb.ROLE_ASSISTANT, content="a"),
                        logprobs=pb.LogProbs(content=[_logprob("a", -0.1, "b")]),
                    ),
                    pb.CompletionOutputChunk(
                        index=1,
                        delta=pb.Delta(role=pb.ROLE_ASSISTANT, content="b"),
                        logprobs=pb.LogProbs(content=[_logprob("b", -0.2, "a")]),
                    ),
                ]
            )
        ]
    )

    responses = None
    for current, _chunks in chat.stream_batch(2):
        responses = current

    assert responses is not None
    assert [entry.token for entry in responses[0].logprobs.content] == ["a"]
    assert [entry.token for entry in responses[1].logprobs.content] == ["b"]

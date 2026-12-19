import warnings
from unittest import mock

import pydantic
import pytest
from google.protobuf import timestamp_pb2
from opentelemetry.trace import SpanKind

from xai_sdk import Client
from xai_sdk.cost import USD_PER_TICK
from xai_sdk.proto import batch_pb2, deferred_pb2, image_pb2, usage_pb2, video_pb2
from xai_sdk.video import (
    VideoGenerationError,
    VideoResponse,
    _make_generate_request,
    _make_span_request_attributes,
)

from .. import server


def _span_server_attrs(client) -> dict:
    """server.address/server.port as the client is actually configured."""
    from xai_sdk.chat import split_api_host

    host, port = split_api_host(client._api_host)
    return {"server.address": host, "server.port": port}



@pytest.fixture(scope="session")
def client():
    with server.run_test_server() as port:
        yield Client(api_key=server.API_KEY, api_host=f"localhost:{port}")


def test_generate_returns_video_url_and_optional_prompt(client: Client):
    response = client.video.generate(prompt="foo", model="grok-imagine-video")

    assert response.model == "grok-imagine-video"
    assert response.url
    assert response.duration > 0


def test_generate_passes_duration_aspect_ratio_and_resolution(client: Client):
    server.clear_last_video_request()

    response = client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        duration=3,
        aspect_ratio="16:9",
        resolution="480p",
    )

    assert response.duration == 3

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("duration")
    assert request.duration == 3
    assert request.HasField("aspect_ratio")
    assert request.aspect_ratio == video_pb2.VideoAspectRatio.VIDEO_ASPECT_RATIO_16_9
    assert request.HasField("resolution")
    assert request.resolution == video_pb2.VideoResolution.VIDEO_RESOLUTION_480P


def test_generate_passes_image_url(client: Client):
    server.clear_last_video_request()

    input_image_url = "https://example.com/image.jpg"
    client.video.generate(prompt="foo", model="grok-imagine-video", image_url=input_image_url)

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("image")
    assert request.image.image_url == input_image_url
    assert request.image.detail == image_pb2.ImageDetail.DETAIL_AUTO


def test_generate_passes_video_url(client: Client):
    server.clear_last_video_request()

    input_video_url = "https://example.com/video.mp4"
    client.video.generate(prompt="foo", model="grok-imagine-video", video_url=input_video_url)

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("video")
    assert request.video.url == input_video_url


def test_generate_passes_reference_image_urls(client: Client):
    server.clear_last_video_request()

    ref_urls = ["https://example.com/ref1.jpg", "https://example.com/ref2.jpg"]
    client.video.generate(prompt="foo", model="grok-imagine-video", reference_image_urls=ref_urls)

    request = server.get_last_video_request()
    assert request is not None
    assert len(request.reference_images) == 2
    assert request.reference_images[0].image_url == ref_urls[0]
    assert request.reference_images[0].detail == image_pb2.ImageDetail.DETAIL_AUTO
    assert request.reference_images[1].image_url == ref_urls[1]


def test_prepare_with_reference_image_urls(client: Client):
    """Test that prepare() passes reference_image_urls."""
    ref_urls = ["https://example.com/ref1.jpg", "https://example.com/ref2.jpg"]
    batch_req = client.video.prepare(
        prompt="Generate from references",
        model="grok-imagine-video",
        reference_image_urls=ref_urls,
    )

    assert len(batch_req.video_request.reference_images) == 2
    assert batch_req.video_request.reference_images[0].image_url == ref_urls[0]
    assert batch_req.video_request.reference_images[1].image_url == ref_urls[1]


def test_generate_passes_reference_audios(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        reference_audios=[{"voice_id": "ara"}, {"voice_id": "leo"}],
    )

    request = server.get_last_video_request()
    assert request is not None
    assert [audio.voice_id for audio in request.reference_audios] == ["ara", "leo"]


def test_generate_strips_reference_audio_voice_id_whitespace(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        reference_audios=[{"voice_id": "  ara  "}],
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.reference_audios[0].voice_id == "ara"


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"voice_id": ""}, id="empty"),
        pytest.param({"voice_id": "   "}, id="whitespace"),
        pytest.param({}, id="missing-voice_id"),
        pytest.param({"voice_id": 123}, id="wrong-type"),
    ],
)
def test_generate_rejects_invalid_reference_audio(client: Client, entry):
    with pytest.raises(pydantic.ValidationError):
        client.video.generate(
            prompt="foo",
            model="grok-imagine-video",
            reference_audios=[entry],  # type: ignore[list-item]
        )


def test_generate_passes_generate_audio(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video", generate_audio=False)

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("generate_audio")
    assert request.generate_audio is False


def test_generate_omits_reference_audios_and_generate_audio_by_default(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video")

    request = server.get_last_video_request()
    assert request is not None
    assert len(request.reference_audios) == 0
    assert not request.HasField("generate_audio")


def test_prepare_passes_generate_audio(client: Client):
    batch_req = client.video.prepare(
        prompt="Generate with audio control",
        model="grok-imagine-video",
        generate_audio=True,
    )

    assert batch_req.video_request.HasField("generate_audio")
    assert batch_req.video_request.generate_audio is True
    assert len(batch_req.video_request.reference_audios) == 0


def test_prepare_passes_reference_audios(client: Client):
    batch_req = client.video.prepare(
        prompt="Generate from references",
        model="grok-imagine-video",
        reference_audios=[{"voice_id": "ara"}, {"voice_id": "leo"}],
    )

    assert [audio.voice_id for audio in batch_req.video_request.reference_audios] == ["ara", "leo"]


def test_prepare_strips_reference_audio_voice_id_whitespace(client: Client):
    batch_req = client.video.prepare(
        prompt="foo",
        model="grok-imagine-video",
        reference_audios=[{"voice_id": "  ara  "}],
    )

    assert batch_req.video_request.reference_audios[0].voice_id == "ara"


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param({"voice_id": ""}, id="empty"),
        pytest.param({"voice_id": "   "}, id="whitespace"),
        pytest.param({}, id="missing-voice_id"),
        pytest.param({"voice_id": 123}, id="wrong-type"),
    ],
)
def test_prepare_rejects_invalid_reference_audio(client: Client, entry):
    with pytest.raises(pydantic.ValidationError):
        client.video.prepare(
            prompt="foo",
            model="grok-imagine-video",
            reference_audios=[entry],  # type: ignore[list-item]
        )


def test_prepare_omits_reference_audios_by_default(client: Client):
    batch_req = client.video.prepare(prompt="foo", model="grok-imagine-video")

    assert len(batch_req.video_request.reference_audios) == 0


def test_generate_passes_first_and_last_frame(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="",
        model="grok-imagine-video-1.5",
        image_url="https://example.com/first.jpg",
        last_frame_url="https://example.com/last.jpg",
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.image == image_pb2.ImageUrlContent(
        image_url="https://example.com/first.jpg", detail=image_pb2.ImageDetail.DETAIL_AUTO
    )
    assert request.last_frame == image_pb2.ImageUrlContent(
        image_url="https://example.com/last.jpg", detail=image_pb2.ImageDetail.DETAIL_AUTO
    )


def test_generate_passes_last_frame_file_id(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video-1.5", last_frame_file_id="file_last")

    request = server.get_last_video_request()
    assert request is not None
    assert not request.HasField("image")
    assert request.last_frame == image_pb2.ImageUrlContent(
        file_id="file_last", detail=image_pb2.ImageDetail.DETAIL_AUTO
    )


def test_generate_rejects_last_frame_url_and_file_id(client: Client):
    with pytest.raises(ValueError, match="Only one of last_frame_url or last_frame_file_id can be set"):
        client.video.generate(
            prompt="foo",
            model="grok-imagine-video-1.5",
            last_frame_url="https://example.com/last.jpg",
            last_frame_file_id="file_last",
        )


def test_generate_passes_keyframes(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video-1.5",
        duration=8,
        keyframes=[
            {"image_url": "https://example.com/kf1.jpg", "timestamp": 2.5},
            {"image_file_id": "file_kf2", "timestamp": 5},
        ],
    )

    request = server.get_last_video_request()
    assert request is not None
    assert list(request.keyframes) == [
        video_pb2.VideoKeyframe(
            image=image_pb2.ImageUrlContent(
                image_url="https://example.com/kf1.jpg", detail=image_pb2.ImageDetail.DETAIL_AUTO
            ),
            timestamp_s=2.5,
        ),
        video_pb2.VideoKeyframe(
            image=image_pb2.ImageUrlContent(file_id="file_kf2", detail=image_pb2.ImageDetail.DETAIL_AUTO),
            timestamp_s=5.0,
        ),
    ]


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(
            {"image_url": "https://example.com/a.jpg", "image_file_id": "file_a", "timestamp": 1.0}, id="both-sources"
        ),
        pytest.param({"timestamp": 1.0}, id="missing-source"),
        pytest.param({"image_url": "https://example.com/a.jpg"}, id="missing-timestamp"),
        pytest.param({"image_url": "   ", "timestamp": 1.0}, id="blank-url"),
        pytest.param({"image_url": "https://example.com/a.jpg", "timestamp": "soon"}, id="wrong-timestamp-type"),
        pytest.param({"image_url": "https://example.com/a.jpg", "timestamp": 1.0, "detail": "high"}, id="unknown-key"),
        pytest.param({"image_url": "https://example.com/a.jpg", "timestamp_s": 1.0}, id="rest-timestamp-key"),
    ],
)
def test_generate_rejects_invalid_keyframe(client: Client, entry):
    with pytest.raises(pydantic.ValidationError):
        client.video.generate(
            prompt="foo",
            model="grok-imagine-video-1.5",
            keyframes=[entry],  # type: ignore[list-item]
        )


def test_generate_omits_last_frame_and_keyframes_by_default(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video")

    request = server.get_last_video_request()
    assert request is not None
    assert not request.HasField("last_frame")
    assert len(request.keyframes) == 0


def test_prepare_passes_last_frame_and_keyframes(client: Client):
    batch_req = client.video.prepare(
        prompt="foo",
        model="grok-imagine-video-1.5",
        image_file_id="file_first",
        last_frame_url="https://example.com/last.jpg",
        keyframes=[{"image_url": "https://example.com/kf.jpg", "timestamp": 3.0}],
    )

    request = batch_req.video_request
    assert request.image.file_id == "file_first"
    assert request.last_frame.image_url == "https://example.com/last.jpg"
    assert list(request.keyframes) == [
        video_pb2.VideoKeyframe(
            image=image_pb2.ImageUrlContent(
                image_url="https://example.com/kf.jpg", detail=image_pb2.ImageDetail.DETAIL_AUTO
            ),
            timestamp_s=3.0,
        ),
    ]


def test_generate_audio_included_in_span_request_attributes():
    request = _make_generate_request(
        prompt="foo",
        model="grok-imagine-video",
        image_url=None,
        video_url=None,
        duration=None,
        aspect_ratio=None,
        resolution=None,
        reference_image_urls=None,
        generate_audio=False,
    )
    attributes = _make_span_request_attributes(request)
    assert attributes["gen_ai.request.video.generate_audio"] is False


def test_generate_audio_omitted_from_span_request_attributes_by_default():
    request = _make_generate_request(
        prompt="foo",
        model="grok-imagine-video",
        image_url=None,
        video_url=None,
        duration=None,
        aspect_ratio=None,
        resolution=None,
        reference_image_urls=None,
    )
    attributes = _make_span_request_attributes(request)
    assert "gen_ai.request.video.generate_audio" not in attributes


@mock.patch("xai_sdk.sync.video.tracer")
def test_generate_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    response = client.video.generate(prompt="A beautiful sunset", model="grok-imagine-video")

    expected_request_attributes = {
        "gen_ai.prompt": "A beautiful sunset",
        "gen_ai.operation.name": "generate_video",
        "gen_ai.provider.name": "xai",
        **_span_server_attrs(client),
        "gen_ai.request.model": "grok-imagine-video",
        "gen_ai.output.type": "video",
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="video.generate grok-imagine-video",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.model": "grok-imagine-video",
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.0.video.respect_moderation": response.respect_moderation,
        "gen_ai.response.0.video.url": response.url,
        "gen_ai.response.0.video.duration": response.duration,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.video.tracer")
def test_generate_creates_span_without_sensitive_attributes_when_disabled(mock_tracer: mock.MagicMock, client: Client):
    """Test that sensitive attributes are not included when XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES is set."""
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    with mock.patch.dict("os.environ", {"XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES": "1"}):
        client.video.generate(prompt="A beautiful sunset", model="grok-imagine-video")

    expected_request_attributes = {
        "gen_ai.operation.name": "generate_video",
        "gen_ai.provider.name": "xai",
        **_span_server_attrs(client),
        "gen_ai.request.model": "grok-imagine-video",
        "gen_ai.output.type": "video",
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="video.generate grok-imagine-video",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.model": "grok-imagine-video",
    }

    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


def test_generate_raises_video_generation_error_on_failure(client: Client):
    """Test that generate raises VideoGenerationError when the deferred request fails."""
    failed_response = video_pb2.GetDeferredVideoResponse(
        status=deferred_pb2.DeferredStatus.FAILED,
        response=video_pb2.VideoResponse(
            error=video_pb2.VideoError(
                code="CONTENT_POLICY_VIOLATION",
                message="The prompt violates content policy guidelines.",
            )
        ),
    )

    with mock.patch.object(client.video._stub, "GetDeferredVideo", return_value=failed_response):
        with pytest.raises(VideoGenerationError) as exc_info:
            client.video.generate(prompt="foo", model="grok-imagine-video")

        assert exc_info.value.code == "CONTENT_POLICY_VIOLATION"
        assert exc_info.value.message == "The prompt violates content policy guidelines."
        assert "CONTENT_POLICY_VIOLATION" in str(exc_info.value)
        assert "The prompt violates content policy guidelines." in str(exc_info.value)


def test_generate_raises_video_generation_error_without_details(client: Client):
    """Test that generate raises VideoGenerationError with UNKNOWN code when no error details are provided."""
    failed_response = video_pb2.GetDeferredVideoResponse(
        status=deferred_pb2.DeferredStatus.FAILED,
    )

    with mock.patch.object(client.video._stub, "GetDeferredVideo", return_value=failed_response):
        with pytest.raises(VideoGenerationError) as exc_info:
            client.video.generate(prompt="foo", model="grok-imagine-video")

        assert exc_info.value.code == "UNKNOWN"
        assert "Video generation failed with no error details." in exc_info.value.message


# Tests for video.prepare() batch request method


def test_create_returns_batch_request(client: Client):
    """Test that create() returns a BatchRequest proto."""
    batch_req = client.video.prepare(
        prompt="A timelapse of clouds",
        model="grok-imagine-video",
        batch_request_id="test_video_1",
    )

    assert isinstance(batch_req, batch_pb2.BatchRequest)
    assert batch_req.batch_request_id == "test_video_1"
    assert batch_req.HasField("video_request")
    assert batch_req.video_request.prompt == "A timelapse of clouds"
    assert batch_req.video_request.model == "grok-imagine-video"


def test_create_without_batch_request_id(client: Client):
    """Test that create() works without batch_request_id."""
    batch_req = client.video.prepare(
        prompt="Ocean waves",
        model="grok-imagine-video",
    )

    assert isinstance(batch_req, batch_pb2.BatchRequest)
    assert batch_req.batch_request_id == ""
    assert batch_req.video_request.prompt == "Ocean waves"


def test_create_with_duration_aspect_ratio_and_resolution(client: Client):
    """Test that create() passes duration, aspect_ratio and resolution."""
    batch_req = client.video.prepare(
        prompt="A sunset",
        model="grok-imagine-video",
        batch_request_id="sunset_1",
        duration=5,
        aspect_ratio="16:9",
        resolution="720p",
    )

    assert batch_req.video_request.duration == 5
    assert batch_req.video_request.aspect_ratio == video_pb2.VideoAspectRatio.VIDEO_ASPECT_RATIO_16_9
    assert batch_req.video_request.resolution == video_pb2.VideoResolution.VIDEO_RESOLUTION_720P


def test_create_with_image_url(client: Client):
    """Test that create() passes image_url."""
    input_image_url = "https://example.com/start_frame.jpg"
    batch_req = client.video.prepare(
        prompt="Animate this image",
        model="grok-imagine-video",
        image_url=input_image_url,
    )

    assert batch_req.video_request.HasField("image")
    assert batch_req.video_request.image.image_url == input_image_url


def test_create_with_video_url(client: Client):
    """Test that create() passes video_url."""
    input_video_url = "https://example.com/input.mp4"
    batch_req = client.video.prepare(
        prompt="Extend this video",
        model="grok-imagine-video",
        video_url=input_video_url,
    )

    assert batch_req.video_request.HasField("video")
    assert batch_req.video_request.video.url == input_video_url


def test_prepare_extension_returns_batch_request(client: Client):
    """Test that prepare_extension() returns a BatchRequest with video_extension_request."""
    batch_req = client.video.prepare_extension(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
        batch_request_id="ext_1",
    )

    assert isinstance(batch_req, batch_pb2.BatchRequest)
    assert batch_req.batch_request_id == "ext_1"
    assert batch_req.HasField("video_extension_request")
    assert batch_req.video_extension_request.prompt == "Continue the scene"
    assert batch_req.video_extension_request.model == "grok-imagine-video"
    assert batch_req.video_extension_request.video.url == "https://example.com/input.mp4"


def test_prepare_extension_without_batch_request_id(client: Client):
    """Test that prepare_extension() works without batch_request_id."""
    batch_req = client.video.prepare_extension(
        prompt="Extend this",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
    )

    assert batch_req.batch_request_id == ""
    assert batch_req.HasField("video_extension_request")


def test_prepare_extension_with_duration(client: Client):
    """Test that prepare_extension() passes duration."""
    batch_req = client.video.prepare_extension(
        prompt="More action",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
        duration=8,
    )

    assert batch_req.video_extension_request.duration == 8


def test_generate_warns_on_unknown_status_then_resolves(client: Client):
    """Test that generate emits a warning on unknown deferred status and continues polling."""
    # First poll returns an unknown status (999), second poll returns DONE.
    responses = [
        video_pb2.GetDeferredVideoResponse(status=999),  # type: ignore[arg-type]
        video_pb2.GetDeferredVideoResponse(
            status=deferred_pb2.DeferredStatus.DONE,
            response=video_pb2.VideoResponse(
                model="grok-imagine-video",
                video=video_pb2.GeneratedVideo(url="https://example.com/video.mp4", duration=5),
            ),
        ),
    ]

    with mock.patch.object(client.video._stub, "GetDeferredVideo", side_effect=responses):
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            response = client.video.generate(prompt="foo", model="grok-imagine-video")

    assert response.url == "https://example.com/video.mp4"
    assert len(w) == 1
    assert "Encountered unknown status: 999 whilst waiting for video generation." in str(w[0].message)


# Tests for video.extend()


def test_extend_returns_video_url(client: Client):
    """Test that extend() returns a video response with a URL."""
    response = client.video.extend(
        prompt="The camera zooms out",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
    )

    assert response.model == "grok-imagine-video"
    assert response.url
    assert response.duration > 0


def test_extend_passes_video_url_and_duration(client: Client):
    """Test that extend() correctly passes video_url and duration to the request."""
    server.clear_last_extend_video_request()

    response = client.video.extend(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_url="https://example.com/source.mp4",
        duration=8,
    )

    assert response.duration == 8

    request = server.get_last_extend_video_request()
    assert request is not None
    assert request.prompt == "Continue the scene"
    assert request.model == "grok-imagine-video"
    assert request.HasField("video")
    assert request.video.url == "https://example.com/source.mp4"
    assert request.HasField("duration")
    assert request.duration == 8


def test_extend_without_duration(client: Client):
    """Test that extend() works without specifying duration."""
    server.clear_last_extend_video_request()

    client.video.extend(
        prompt="A bird flies across the sky",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
    )

    request = server.get_last_extend_video_request()
    assert request is not None
    assert not request.HasField("duration")


@mock.patch("xai_sdk.sync.video.tracer")
def test_extend_creates_span_with_correct_attributes(mock_tracer: mock.MagicMock, client: Client):
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    response = client.video.extend(
        prompt="The scene continues",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
    )

    expected_request_attributes = {
        "gen_ai.prompt": "The scene continues",
        "gen_ai.operation.name": "extend_video",
        "gen_ai.provider.name": "xai",
        **_span_server_attrs(client),
        "gen_ai.request.model": "grok-imagine-video",
        "gen_ai.output.type": "video",
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="video.extend grok-imagine-video",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.model": "grok-imagine-video",
        "gen_ai.usage.input_tokens": response.usage.prompt_tokens,
        "gen_ai.usage.output_tokens": response.usage.completion_tokens,
        "gen_ai.usage.total_tokens": response.usage.total_tokens,
        "gen_ai.usage.reasoning_tokens": response.usage.reasoning_tokens,
        "gen_ai.usage.cached_prompt_text_tokens": response.usage.cached_prompt_text_tokens,
        "gen_ai.usage.prompt_text_tokens": response.usage.prompt_text_tokens,
        "gen_ai.usage.prompt_image_tokens": response.usage.prompt_image_tokens,
        "gen_ai.response.0.video.respect_moderation": response.respect_moderation,
        "gen_ai.response.0.video.url": response.url,
        "gen_ai.response.0.video.duration": response.duration,
    }
    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


@mock.patch("xai_sdk.sync.video.tracer")
def test_extend_creates_span_without_sensitive_attributes_when_disabled(mock_tracer: mock.MagicMock, client: Client):
    """Test that sensitive attributes are not included when XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES is set."""
    mock_span = mock.MagicMock()
    mock_tracer.start_as_current_span.return_value.__enter__.return_value = mock_span

    with mock.patch.dict("os.environ", {"XAI_SDK_DISABLE_SENSITIVE_TELEMETRY_ATTRIBUTES": "1"}):
        client.video.extend(
            prompt="The scene continues",
            model="grok-imagine-video",
            video_url="https://example.com/input.mp4",
        )

    expected_request_attributes = {
        "gen_ai.operation.name": "extend_video",
        "gen_ai.provider.name": "xai",
        **_span_server_attrs(client),
        "gen_ai.request.model": "grok-imagine-video",
        "gen_ai.output.type": "video",
    }

    mock_tracer.start_as_current_span.assert_called_once_with(
        name="video.extend grok-imagine-video",
        kind=SpanKind.CLIENT,
        attributes=expected_request_attributes,
    )

    expected_response_attributes = {
        "gen_ai.response.model": "grok-imagine-video",
    }

    mock_span.set_attributes.assert_called_once_with(expected_response_attributes)


def test_extend_raises_video_generation_error_on_failure(client: Client):
    """Test that extend raises VideoGenerationError when the deferred request fails."""
    failed_response = video_pb2.GetDeferredVideoResponse(
        status=deferred_pb2.DeferredStatus.FAILED,
        response=video_pb2.VideoResponse(
            error=video_pb2.VideoError(
                code="CONTENT_POLICY_VIOLATION",
                message="The prompt violates content policy guidelines.",
            )
        ),
    )

    with mock.patch.object(client.video._stub, "GetDeferredVideo", return_value=failed_response):
        with pytest.raises(VideoGenerationError) as exc_info:
            client.video.extend(
                prompt="foo",
                model="grok-imagine-video",
                video_url="https://example.com/input.mp4",
            )

        assert exc_info.value.code == "CONTENT_POLICY_VIOLATION"
        assert exc_info.value.message == "The prompt violates content policy guidelines."


def test_extend_raises_video_generation_error_without_details(client: Client):
    """Test that extend raises VideoGenerationError with UNKNOWN code when no error details are provided."""
    failed_response = video_pb2.GetDeferredVideoResponse(
        status=deferred_pb2.DeferredStatus.FAILED,
    )

    with mock.patch.object(client.video._stub, "GetDeferredVideo", return_value=failed_response):
        with pytest.raises(VideoGenerationError) as exc_info:
            client.video.extend(
                prompt="foo",
                model="grok-imagine-video",
                video_url="https://example.com/input.mp4",
            )

        assert exc_info.value.code == "UNKNOWN"
        assert "Video extension failed with no error details." in exc_info.value.message


def test_extend_warns_on_unknown_status_then_resolves(client: Client):
    """Test that extend emits a warning on unknown deferred status and continues polling."""
    responses = [
        video_pb2.GetDeferredVideoResponse(status=999),  # type: ignore[arg-type]
        video_pb2.GetDeferredVideoResponse(
            status=deferred_pb2.DeferredStatus.DONE,
            response=video_pb2.VideoResponse(
                model="grok-imagine-video",
                video=video_pb2.GeneratedVideo(url="https://example.com/extended.mp4", duration=6),
            ),
        ),
    ]

    with mock.patch.object(client.video._stub, "GetDeferredVideo", side_effect=responses):
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            response = client.video.extend(
                prompt="foo",
                model="grok-imagine-video",
                video_url="https://example.com/input.mp4",
            )

    assert response.url == "https://example.com/extended.mp4"
    assert len(w) == 1
    assert "Encountered unknown status: 999 whilst waiting for video extension." in str(w[0].message)


def test_video_response_cost_usd_returns_dollars_when_set():
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5),
        usage=usage_pb2.SamplingUsage(cost_in_usd_ticks=12345),
    )
    assert VideoResponse(proto).cost_usd == 12345 * USD_PER_TICK


def test_video_response_cost_usd_returns_none_when_unset():
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5),
        usage=usage_pb2.SamplingUsage(),
    )
    assert VideoResponse(proto).cost_usd is None


def test_generate_passes_image_file_id(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video", image_file_id="file_abc")

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("image")
    assert request.image.file_id == "file_abc"
    assert request.image.detail == image_pb2.ImageDetail.DETAIL_AUTO


def test_generate_passes_video_file_id(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video", video_file_id="file_abc")

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("video")
    assert request.video.file_id == "file_abc"


def test_generate_passes_reference_image_file_ids(client: Client):
    server.clear_last_video_request()

    ref_ids = ["file_abc", "file_def"]
    client.video.generate(prompt="foo", model="grok-imagine-video", reference_image_file_ids=ref_ids)

    request = server.get_last_video_request()
    assert request is not None
    assert len(request.reference_images) == 2
    assert request.reference_images[0].file_id == ref_ids[0]
    assert request.reference_images[0].detail == image_pb2.ImageDetail.DETAIL_AUTO
    assert request.reference_images[1].file_id == ref_ids[1]
    assert request.reference_images[1].detail == image_pb2.ImageDetail.DETAIL_AUTO


def test_generate_rejects_image_url_and_file_id(client: Client):
    with pytest.raises(ValueError, match="Only one of image_url or image_file_id can be set"):
        client.video.generate(
            prompt="foo",
            model="grok-imagine-video",
            image_url="https://example.com/image.jpg",
            image_file_id="file_abc",
        )


def test_generate_rejects_video_url_and_file_id(client: Client):
    with pytest.raises(ValueError, match="Only one of video_url or video_file_id can be set"):
        client.video.generate(
            prompt="foo",
            model="grok-imagine-video",
            video_url="https://example.com/video.mp4",
            video_file_id="file_abc",
        )


def test_generate_passes_mixed_reference_image_urls_and_file_ids(client: Client):
    """`reference_image_urls` and `reference_image_file_ids` can be combined; file IDs first."""
    server.clear_last_video_request()

    file_ids = ["file_abc", "file_def"]
    urls = ["https://example.com/ref1.jpg", "https://example.com/ref2.jpg"]
    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        reference_image_urls=urls,
        reference_image_file_ids=file_ids,
    )

    request = server.get_last_video_request()
    assert request is not None
    assert len(request.reference_images) == 4
    assert request.reference_images[0].file_id == "file_abc"
    assert request.reference_images[1].file_id == "file_def"
    assert request.reference_images[2].image_url == "https://example.com/ref1.jpg"
    assert request.reference_images[3].image_url == "https://example.com/ref2.jpg"


def test_extend_passes_video_file_id(client: Client):
    server.clear_last_extend_video_request()

    client.video.extend(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_file_id="file_abc",
    )

    request = server.get_last_extend_video_request()
    assert request is not None
    assert request.HasField("video")
    assert request.video.file_id == "file_abc"


def test_extend_rejects_video_url_and_file_id(client: Client):
    with pytest.raises(ValueError, match="Only one of video_url or video_file_id can be set"):
        client.video.extend(
            prompt="foo",
            model="grok-imagine-video",
            video_url="https://example.com/input.mp4",
            video_file_id="file_abc",
        )


def test_extend_rejects_neither_video_url_nor_file_id(client: Client):
    with pytest.raises(ValueError, match="One of video_url or video_file_id must be set"):
        client.video.extend(
            prompt="foo",
            model="grok-imagine-video",
        )


def test_extend_start_passes_video_file_id(client: Client):
    server.clear_last_extend_video_request()

    client.video.extend_start(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_file_id="file_abc",
    )

    request = server.get_last_extend_video_request()
    assert request is not None
    assert request.HasField("video")
    assert request.video.file_id == "file_abc"


def test_extend_start_rejects_video_url_and_file_id(client: Client):
    with pytest.raises(ValueError, match="Only one of video_url or video_file_id can be set"):
        client.video.extend_start(
            prompt="foo",
            model="grok-imagine-video",
            video_url="https://example.com/input.mp4",
            video_file_id="file_abc",
        )


def test_extend_start_rejects_neither_video_url_nor_file_id(client: Client):
    with pytest.raises(ValueError, match="One of video_url or video_file_id must be set"):
        client.video.extend_start(
            prompt="foo",
            model="grok-imagine-video",
        )


def test_prepare_passes_image_file_id(client: Client):
    batch_req = client.video.prepare(
        prompt="Animate this image",
        model="grok-imagine-video",
        image_file_id="file_abc",
    )

    assert batch_req.video_request.HasField("image")
    assert batch_req.video_request.image.file_id == "file_abc"


def test_prepare_passes_video_file_id(client: Client):
    batch_req = client.video.prepare(
        prompt="Edit this video",
        model="grok-imagine-video",
        video_file_id="file_abc",
    )

    assert batch_req.video_request.HasField("video")
    assert batch_req.video_request.video.file_id == "file_abc"


def test_prepare_passes_reference_image_file_ids(client: Client):
    ref_ids = ["file_abc", "file_def"]
    batch_req = client.video.prepare(
        prompt="Generate from references",
        model="grok-imagine-video",
        reference_image_file_ids=ref_ids,
    )

    assert len(batch_req.video_request.reference_images) == 2
    assert batch_req.video_request.reference_images[0].file_id == ref_ids[0]
    assert batch_req.video_request.reference_images[1].file_id == ref_ids[1]


def test_generate_passes_storage_options(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        storage_options={"filename": "my-video.mp4", "expires_after": 7200},
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "my-video.mp4"
    assert request.storage_options.expires_after == 7200


def test_generate_passes_storage_options_with_filename_only(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        storage_options={"filename": "test.mp4"},
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "test.mp4"


def test_generate_omits_storage_options_by_default(client: Client):
    server.clear_last_video_request()

    client.video.generate(prompt="foo", model="grok-imagine-video")

    request = server.get_last_video_request()
    assert request is not None
    assert not request.HasField("storage_options")


def test_extend_passes_storage_options(client: Client):
    server.clear_last_extend_video_request()

    client.video.extend(
        prompt="Continue",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
        storage_options={"filename": "extended.mp4"},
    )

    request = server.get_last_extend_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "extended.mp4"


def test_prepare_passes_storage_options(client: Client):
    batch_req = client.video.prepare(
        prompt="Generate video",
        model="grok-imagine-video",
        storage_options={"filename": "batch.mp4"},
    )

    assert batch_req.video_request.HasField("storage_options")
    assert batch_req.video_request.storage_options.filename == "batch.mp4"


def test_video_response_file_output_properties():
    file_output = image_pb2.FileOutput(
        file_id="file-xyz789",
        filename="my-video.mp4",
        expires_at=timestamp_pb2.Timestamp(seconds=1720000000),
    )
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5, file_output=file_output),
    )
    response = VideoResponse(proto)
    assert response.file_output is not None
    assert response.file_output.file_id == "file-xyz789"
    assert response.file_output.filename == "my-video.mp4"
    assert response.file_output.expires_at == timestamp_pb2.Timestamp(seconds=1720000000)
    assert response.storage_error is None


def test_video_response_no_file_output():
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5),
    )
    response = VideoResponse(proto)
    assert response.file_output is None
    assert response.storage_error is None


def test_video_response_storage_error():
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5, storage_error="quota exceeded"),
    )
    response = VideoResponse(proto)
    assert response.storage_error == "quota exceeded"


def test_generate_passes_storage_options_with_public_url(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        storage_options={"filename": "my-video.mp4", "public_url": {"expires_after": 86400}},
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "my-video.mp4"
    assert request.storage_options.HasField("public_url")
    assert request.storage_options.public_url.expires_after == 86400


def test_generate_passes_storage_options_with_public_url_true(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        storage_options={"filename": "test.mp4", "public_url": True},
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "test.mp4"
    assert request.storage_options.HasField("public_url")
    assert not request.storage_options.public_url.HasField("expires_after")


def test_generate_passes_storage_options_with_public_url_false(client: Client):
    server.clear_last_video_request()

    client.video.generate(
        prompt="foo",
        model="grok-imagine-video",
        storage_options={"filename": "test.mp4", "public_url": False},
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "test.mp4"
    assert not request.storage_options.HasField("public_url")


def test_video_response_public_url_properties():
    file_output = image_pb2.FileOutput(
        file_id="file-xyz789",
        filename="my-video.mp4",
        public_url="https://files-cdn.x.ai/tok/file-xyz789.mp4",
    )
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5, file_output=file_output),
    )
    response = VideoResponse(proto)
    assert response.public_url == "https://files-cdn.x.ai/tok/file-xyz789.mp4"
    assert response.public_url_error is None


def test_video_response_public_url_error():
    file_output = image_pb2.FileOutput(
        file_id="file-xyz789",
        filename="my-video.mp4",
        public_url_error="content type not allowed",
    )
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5, file_output=file_output),
    )
    response = VideoResponse(proto)
    assert response.public_url is None
    assert response.public_url_error == "content type not allowed"


def test_video_response_public_url_none_when_no_file_output():
    proto = video_pb2.VideoResponse(
        video=video_pb2.GeneratedVideo(url="https://example.com/v.mp4", duration=5),
    )
    response = VideoResponse(proto)
    assert response.public_url is None
    assert response.public_url_error is None


def test_prepare_extension_with_video_file_id(client: Client):
    """Test that prepare_extension() accepts a video_file_id."""
    batch_req = client.video.prepare_extension(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_file_id="file_abc",
    )

    assert batch_req.video_extension_request.video.file_id == "file_abc"


def test_prepare_extension_rejects_video_url_and_file_id(client: Client):
    """Test that prepare_extension() rejects setting both video_url and video_file_id."""
    with pytest.raises(ValueError, match="Only one of video_url or video_file_id can be set"):
        client.video.prepare_extension(
            prompt="foo",
            model="grok-imagine-video",
            video_url="https://example.com/input.mp4",
            video_file_id="file_abc",
        )


def test_prepare_extension_passes_storage_options(client: Client):
    """Test that prepare_extension() passes storage_options through to the request."""
    batch_req = client.video.prepare_extension(
        prompt="Continue the scene",
        model="grok-imagine-video",
        video_url="https://example.com/input.mp4",
        storage_options={"filename": "output.mp4", "public_url": True},
    )

    request = batch_req.video_extension_request
    assert request.HasField("storage_options")
    assert request.storage_options.filename == "output.mp4"
    assert request.storage_options.HasField("public_url")

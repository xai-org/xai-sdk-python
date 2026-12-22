from typing import get_args

from xai_sdk.types import AllModels, ChatModel, ImageGenerationModel, VideoGenerationModel
from xai_sdk.types import model as model_types

RETIRED_CHAT_MODELS = (
    "grok-4-0709",
    "grok-4-1-fast-reasoning",
    "grok-4-fast-reasoning",
    "grok-4-1-fast-non-reasoning",
    "grok-4-fast-non-reasoning",
    "grok-3",
    "grok-code-fast-1",
    "grok-build-0.1",
)

UNCONFIRMED_CHAT_MODELS = (
    "grok-4",
    "grok-4-latest",
    "grok-4-1-fast",
    "grok-4-1-fast-reasoning-latest",
    "grok-4-1-fast-non-reasoning-latest",
    "grok-4-fast",
    "grok-4-fast-reasoning-latest",
    "grok-4-fast-non-reasoning-latest",
    "grok-3-latest",
    "grok-3-mini",
    "grok-3-fast",
    "grok-3-fast-latest",
    "grok-3-mini-fast",
    "grok-3-mini-fast-latest",
)


def test_model_type_aliases_are_reexported():
    assert model_types.ChatModel is ChatModel
    assert model_types.ImageGenerationModel is ImageGenerationModel
    assert model_types.VideoGenerationModel is VideoGenerationModel
    assert model_types.AllModels is AllModels


def test_retired_chat_model_literals_are_removed():
    chat_models = get_args(ChatModel)
    for retired in RETIRED_CHAT_MODELS:
        assert retired not in chat_models


def test_unconfirmed_chat_model_literals_are_preserved():
    chat_models = get_args(ChatModel)
    for alias in UNCONFIRMED_CHAT_MODELS:
        assert alias in chat_models


def test_current_chat_model_literals_remain():
    chat_models = get_args(ChatModel)
    for current in ("grok-4.3", "grok-4.3-latest", "grok-4.5", "grok-4.5-latest", "grok-4.6"):
        assert current in chat_models


def test_retired_image_model_literal_is_removed():
    image_models = get_args(ImageGenerationModel)
    assert "grok-imagine-image-quality" not in image_models
    assert "grok-imagine-image" in image_models
    assert "grok-imagine-image-2.0" in image_models


def test_video_model_literals_include_1_5_lite():
    video_models = get_args(VideoGenerationModel)
    assert video_models == (
        "grok-imagine-video",
        "grok-imagine-video-1.5",
        "grok-imagine-video-1.5-lite",
    )


def test_all_models_still_accepts_runtime_strings():
    assert str in get_args(AllModels)

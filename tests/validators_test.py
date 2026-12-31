"""Regression tests: TypedDict validators must reject unknown/typo keys.

Unknown keys used to be silently dropped by every runtime validator except
``KeyframeValidator``, so a misspelled option never reached the API and no
error told the caller why. Each validator below must raise
``pydantic.ValidationError`` with an ``extra_forbidden`` error, at the top
level and in nested dicts, while still accepting valid payloads.
"""

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from xai_sdk.chat import _GuidelineValidator
from xai_sdk.collections import (
    ChunkConfigurationValidator,
    FieldDefinitionAddValidator,
    FieldDefinitionDeleteValidator,
    FieldDefinitionValidator,
)
from xai_sdk.files import StorageOptionsValidator
from xai_sdk.types.video import KeyframeValidator, ReferenceAudioValidator

_FIELD_DEFINITION = {"key": "title", "required": True, "inject_into_chunk": True, "unique": False}

# (validator, payload containing one unknown/typo key alongside valid keys)
UNKNOWN_KEY_CASES = [
    pytest.param(
        StorageOptionsValidator,
        {"filename": "a.png", "expires_aftr": 10},
        id="storage-options-top-level",
    ),
    pytest.param(
        StorageOptionsValidator,
        {"filename": "a.png", "public_url": {"expires_aftr": 10}},
        id="public-url-options-nested",
    ),
    pytest.param(
        FieldDefinitionValidator,
        {**_FIELD_DEFINITION, "descriptoin": "x"},
        id="field-definition",
    ),
    pytest.param(
        FieldDefinitionAddValidator,
        {"operation": "add", "field_definition": _FIELD_DEFINITION, "operaton": "add"},
        id="field-definition-add-top-level",
    ),
    pytest.param(
        FieldDefinitionAddValidator,
        {"operation": "add", "field_definition": {**_FIELD_DEFINITION, "descriptoin": "x"}},
        id="field-definition-add-nested",
    ),
    pytest.param(
        FieldDefinitionDeleteValidator,
        {"key": "title", "operation": "delete", "operaton": "delete"},
        id="field-definition-delete",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {
            "chars_configuration": {"max_chunk_size_chars": 10, "chunk_overlap_chars": 1},
            "strip_whitespac": True,
        },
        id="chunk-configuration-top-level",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {"chars_configuration": {"max_chunk_size_chars": 10, "chunk_overlap_chars": 1, "max_chunk_size_char": 10}},
        id="chars-configuration-nested",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {
            "tokens_configuration": {
                "max_chunk_size_tokens": 10,
                "chunk_overlap_tokens": 1,
                "encoding_name": "cl100k_base",
                "encoding_nam": "x",
            }
        },
        id="tokens-configuration-nested",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {"bytes_configuration": {"max_chunk_size_bytes": 10, "chunk_overlap_bytes": 1, "chunk_overlap_byte": 1}},
        id="bytes-configuration-nested",
    ),
    pytest.param(
        ReferenceAudioValidator,
        {"voice_id": "ara", "voiceid": "ara"},
        id="reference-audio",
    ),
    pytest.param(
        _GuidelineValidator,
        {"type": "policy", "category": "nsfw", "behavior": "decline", "behaviour": "decline"},
        id="guideline",
    ),
    pytest.param(
        KeyframeValidator,
        {"image_url": "https://example.com/a.png", "timestamp": 1.0, "timestmp": 1.0},
        id="keyframe",
    ),
]


@pytest.mark.parametrize("validator,payload", UNKNOWN_KEY_CASES)
def test_validator_rejects_unknown_keys(validator: TypeAdapter[Any], payload: dict[str, Any]):
    with pytest.raises(ValidationError) as excinfo:
        validator.validate_python(payload)
    assert any(error["type"] == "extra_forbidden" for error in excinfo.value.errors())


VALID_CASES = [
    pytest.param(
        StorageOptionsValidator,
        {"filename": "a.png", "expires_after": 10, "public_url": {"expires_after": 5}},
        id="storage-options",
    ),
    pytest.param(StorageOptionsValidator, {"filename": "a.png", "public_url": True}, id="storage-options-bool-url"),
    pytest.param(FieldDefinitionValidator, _FIELD_DEFINITION, id="field-definition"),
    pytest.param(
        FieldDefinitionAddValidator,
        {"operation": "add", "field_definition": _FIELD_DEFINITION},
        id="field-definition-add",
    ),
    pytest.param(
        FieldDefinitionDeleteValidator,
        {"key": "title", "operation": "delete"},
        id="field-definition-delete",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {
            "chars_configuration": {"max_chunk_size_chars": 10, "chunk_overlap_chars": 1},
            "strip_whitespace": True,
        },
        id="chunk-configuration-chars",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {
            "tokens_configuration": {
                "max_chunk_size_tokens": 10,
                "chunk_overlap_tokens": 1,
                "encoding_name": "cl100k_base",
            }
        },
        id="chunk-configuration-tokens",
    ),
    pytest.param(
        ChunkConfigurationValidator,
        {"bytes_configuration": {"max_chunk_size_bytes": 10, "chunk_overlap_bytes": 1}},
        id="chunk-configuration-bytes",
    ),
    pytest.param(ReferenceAudioValidator, {"voice_id": "ara"}, id="reference-audio"),
    pytest.param(
        _GuidelineValidator,
        {"type": "policy", "category": "nsfw", "behavior": "decline"},
        id="guideline",
    ),
    pytest.param(
        KeyframeValidator,
        {"image_url": "https://example.com/a.png", "timestamp": 1.0},
        id="keyframe",
    ),
]


@pytest.mark.parametrize("validator,payload", VALID_CASES)
def test_validator_accepts_valid_payloads(validator: TypeAdapter[Any], payload: dict[str, Any]):
    assert validator.validate_python(payload) == payload

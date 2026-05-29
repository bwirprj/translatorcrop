import json

from bottranslate.llm_client import extract_json
from bottranslate.telegram_app import is_regenerate_command, is_selection, json_text, response_text
from bottranslate.translator import normalize_responses


def test_extract_json_from_code_fence():
    assert extract_json('```json\n{"ok": true}\n```') == {"ok": True}


def test_json_text_is_json_only():
    payload = {"responses": [{"id": 1, "style": "x", "text": "Looks good."}]}
    assert json.loads(json_text(payload)) == payload


def test_response_text_is_copy_ready():
    payload = {
        "responses": [
            {"id": 1, "style": "casual-professional", "text": "Looks good from my side."},
            {"id": 2, "style": "friendly-collaborative", "text": "This works for me."},
            {"id": 3, "style": "direct-efficient", "text": "Looks good."},
        ]
    }
    assert response_text(payload) == "1. Looks good from my side.\n\n2. This works for me.\n\n3. Looks good."


def test_command_detection():
    assert is_regenerate_command("/generate")
    assert is_regenerate_command("/generate 3")
    assert is_regenerate_command("another version")
    assert not is_regenerate_command("generate this message")


def test_selection_detection():
    assert is_selection("1") == 1
    assert is_selection("3") == 3
    assert is_selection("4") is None


def test_normalize_responses():
    result = normalize_responses(
        {
            "responses": [
                {"id": 10, "style": "wrong", "text": "A"},
                {"id": 2, "style": "wrong", "text": "B"},
                {"id": 3, "style": "wrong", "text": "C"},
            ]
        }
    )
    assert [item["id"] for item in result["responses"]] == [1, 2, 3]
    assert [item["style"] for item in result["responses"]] == [
        "casual-professional",
        "friendly-collaborative",
        "direct-efficient",
    ]

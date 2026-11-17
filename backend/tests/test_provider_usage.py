from app.attachments.provider_usage import token_usage_from_payload


def test_token_usage_accepts_responses_and_chat_completion_fields():
    assert token_usage_from_payload({"usage": {"input_tokens": 12, "output_tokens": 3}}) == (12, 3)
    assert token_usage_from_payload({"usage": {"prompt_tokens": 12, "completion_tokens": 3}}) == (12, 3)


def test_token_usage_rejects_partial_invalid_or_boolean_counts():
    assert token_usage_from_payload({"usage": {"input_tokens": 12}}) is None
    assert token_usage_from_payload({"usage": {"input_tokens": -1, "output_tokens": 3}}) is None
    assert token_usage_from_payload({"usage": {"input_tokens": True, "output_tokens": 3}}) is None
    assert token_usage_from_payload({}) is None

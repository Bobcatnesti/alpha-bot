from types import SimpleNamespace

from alpha_bot.local_api import task_payload


def _fake_verification(**overrides):
    base = dict(
        id="VFY-ABC123",
        school_email="delacruz.123456@campus.sti.edu.ph",
        code_plaintext="123456",
        code_executor="extension",
        code_expires_at="2026-12-16T00:00:00+00:00",
        discord_user_id=42,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_task_payload_includes_message_with_code():
    payload = task_payload(_fake_verification())
    assert payload["task_id"] == "VFY-ABC123"
    assert payload["recipient"] == "delacruz.123456@campus.sti.edu.ph"
    assert "123456" in payload["message"]
    assert "VFY-ABC123" in payload["message"]
    assert payload["executor"] == "extension"
    assert payload["target"] == "teams"


def test_task_payload_defaults_executor():
    payload = task_payload(_fake_verification(code_executor=""))
    assert payload["executor"] == "extension"

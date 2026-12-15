from types import SimpleNamespace

from alpha_bot.cogs.forum import (
    STAGES,
    stage_key_from_title,
    stage_tag,
    stage_title,
)
from alpha_bot.cogs.review import REASON_CHOICES, REJECT_PRESETS


def test_stage_title_format():
    assert stage_title("VFY-ABC123", "bobcatnesti", "in_review") == "🔍 In Review — VFY-ABC123 @bobcatnesti"
    assert stage_title("VFY-ABC123", "bobcatnesti", "verified").startswith("🎉 Verified — VFY-ABC123 @")
    assert stage_title("VFY-ABC123", "bobcatnesti", "code_sent").startswith("📩 Code Sent — ")


def test_stage_title_truncates_to_100():
    title = stage_title("VFY-ABC123", "x" * 200, "approved")
    assert len(title) <= 100


def test_reason_choices_all_have_preset_text_except_other():
    for code, _label, _emoji in REASON_CHOICES:
        if code != "OTHER":
            assert code in REJECT_PRESETS, code


def test_all_stages_have_emoji_and_label():
    for key, (emoji, label) in STAGES.items():
        assert emoji and label, key


def _fake_forum(*tag_names):
    return SimpleNamespace(available_tags=[SimpleNamespace(name=n) for n in tag_names])


def test_stage_tag_exact_then_substring_then_none():
    forum = _fake_forum("📥 Uploaded", "🔍 In Review", "✅ Approved", "📩 Code Sent", "🎉 Verified")
    assert stage_tag(forum, "verified").name == "🎉 Verified"
    assert stage_tag(forum, "in_review").name == "🔍 In Review"
    # Discord caps available tags at 5: Rejected has no tag (title-only stage).
    assert stage_tag(forum, "rejected") is None
    assert stage_tag(None, "verified") is None
    slack = _fake_forum("verified students only")
    assert stage_tag(slack, "verified").name == "verified students only"


def test_stage_key_from_title():
    assert stage_key_from_title("🎉 Verified — VFY-ABC123 @bobcatnesti") == "verified"
    assert stage_key_from_title("🔍 In Review — VFY-ABC123 @bobcatnesti") == "in_review"
    assert stage_key_from_title("random manual post") is None
    assert stage_key_from_title(None) is None
    assert stage_key_from_title("") is None

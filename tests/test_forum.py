from alpha_bot.cogs.forum import STAGES, stage_title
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

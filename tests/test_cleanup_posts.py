from alpha_bot.cogs.cleanup import (
    is_terminal_stage_title,
    parse_vid_from_title,
    post_deletion_reason,
    stage_rank,
)
from alpha_bot.providers.base import CodeTaskPayload, build_message


def test_teams_url_is_deep_link_with_users_and_message():
    payload = CodeTaskPayload(
        executor="extension",
        task_id="VFY-ABC123",
        recipient="student.123@ortigas-cainta.sti.edu.ph",
        message=build_message("123456", "VFY-ABC123"),
    )
    url = payload.teams_url("https://teams.microsoft.com/")
    assert url.startswith(
        "https://teams.microsoft.com/l/chat/0/0?users=student.123%40ortigas-cainta.sti.edu.ph&message="
    )
    from urllib.parse import parse_qs, unquote, urlparse

    params = parse_qs(urlparse(url).query)
    assert params["users"] == ["student.123@ortigas-cainta.sti.edu.ph"]
    assert unquote(url.split("&message=", 1)[1]) == payload.message


def test_teams_url_strips_trailing_v2_base():
    payload = CodeTaskPayload(
        executor="manual", task_id="VFY-ABC123", recipient="a@b.sti.edu.ph", message="hi"
    )
    assert payload.teams_url("https://teams.microsoft.com/v2/").startswith(
        "https://teams.microsoft.com/l/chat/0/0?"
    )


def test_parse_vid_from_title():
    assert parse_vid_from_title("🔍 In Review — VFY-M6K96J @bobcatnesti") == "VFY-M6K96J"
    assert parse_vid_from_title("no id here") is None
    assert parse_vid_from_title(None) is None
    assert parse_vid_from_title("") is None


def test_post_deletion_disabled_when_retention_zero():
    assert (
        post_deletion_reason(
            state="verified", has_record=True, canonical=True,
            age_days=999, retention_days=0, retention_due=True,
        )
        is None
    )


def test_post_deletion_canonical_terminal_only_when_due():
    due = dict(
        state="verified", has_record=True, canonical=True,
        age_days=3, retention_days=30, retention_due=True,
    )
    assert post_deletion_reason(**due) == "retention"
    not_due_young = {**due, "retention_due": False}
    assert post_deletion_reason(**not_due_young) is None
    not_due_old = {**due, "retention_due": False, "age_days": 45}
    assert post_deletion_reason(**not_due_old) == "retention"
    live = {**due, "state": "awaiting_review"}
    assert post_deletion_reason(**live) is None


def test_post_deletion_duplicate_and_orphan():
    dup_terminal = dict(
        state="verified", has_record=True, canonical=False,
        age_days=0, retention_days=30, retention_due=False,
    )
    assert post_deletion_reason(**dup_terminal) == "duplicate"
    dup_live_young = {**dup_terminal, "state": "awaiting_review"}
    assert post_deletion_reason(**dup_live_young) is None
    dup_live_old = {**dup_live_young, "age_days": 31}
    assert post_deletion_reason(**dup_live_old) == "duplicate"

    orphan = dict(
        state=None, has_record=False, canonical=False,
        age_days=29, retention_days=30, retention_due=False,
    )
    assert post_deletion_reason(**orphan) is None
    assert post_deletion_reason(**{**orphan, "age_days": 30}) == "orphan"


def test_stage_helpers():
    assert stage_rank("🎉 Verified — VFY-X @u") == 5
    assert stage_rank("🔍 In Review — VFY-X @u") == 2
    assert stage_rank("random post") == 0
    assert is_terminal_stage_title("🎉 Verified — VFY-X @u")
    assert not is_terminal_stage_title("🔍 In Review — VFY-X @u")


def test_post_deletion_lower_duplicate_with_terminal_sibling():
    # Record already deleted (test resets): young In-Review duplicate whose
    # sibling post shows Verified is no longer needed -> delete now.
    dup = dict(
        state=None, has_record=False, canonical=False,
        age_days=0, retention_days=30, retention_due=False,
        preferred=False, sibling_terminal=True,
    )
    assert post_deletion_reason(**dup) == "duplicate"
    # Same duplicate while the sibling is still live -> grace, keep for now.
    assert post_deletion_reason(**{**dup, "sibling_terminal": False}) is None
    # The preferred Verified sibling itself: young orphan -> kept.
    assert post_deletion_reason(**{**dup, "preferred": True}) is None

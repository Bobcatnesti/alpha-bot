import logging

from alpha_bot.discord_log import DiscordLogHandler, build_overwrites


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, content):
        self.sent.append(content)


class FakeGuild:
    def __init__(self):
        self.default_role = object()
        self.me = object()


def test_handler_enqueues_without_loop():
    handler = DiscordLogHandler(level=logging.WARNING)
    handler.emit(logging.LogRecord("test", logging.WARNING, __file__, 1, "hello %s", ("world",), None))
    assert handler.pending() == 1


async def test_flush_sends_code_block():
    handler = DiscordLogHandler(level=logging.WARNING)
    channel = FakeChannel()
    handler.set_channel(channel)  # type: ignore[arg-type]
    handler.emit(logging.LogRecord("test", logging.WARNING, __file__, 1, "line one", (), None))
    handler.emit(logging.LogRecord("test", logging.ERROR, __file__, 2, "line two", (), None))
    await handler.flush_to_discord()
    assert handler.pending() == 0
    assert len(channel.sent) == 1
    assert "```log" in channel.sent[0]
    assert "line one" in channel.sent[0] and "line two" in channel.sent[0]


def test_overwrites_hide_from_everyone():
    # No admin-role overwrite: only @everyone denied + bot allowed.
    # (Members with Administrator permission bypass overwrites by design.)
    guild = FakeGuild()
    overwrites = build_overwrites(guild)  # type: ignore[arg-type]
    assert overwrites[guild.default_role].view_channel is False
    assert overwrites[guild.me].view_channel is True
    assert list(overwrites) == [guild.default_role, guild.me]

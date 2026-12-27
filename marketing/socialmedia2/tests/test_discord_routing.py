"""Offline tests for per-source Discord webhook routing.

A source listed in config.DISCORD_SOURCE_WEBHOOKS posts to its own channel
webhook (e.g. web_mentions -> #general); an unset per-source webhook SKIPS
Discord instead of falling back to the default channel. Per-publisher
delivery tracking in run_source makes the skip safe (no double-posting).

Plain script runner (no pytest needed); also pytest-compatible.
"""
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from announce import config  # noqa: E402
from announce.discord_client import DiscordPoster  # noqa: E402
from announce.post import Post  # noqa: E402


class _FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b''


def _install_fake_urlopen(calls):
    """Replace urlopen with a recorder; returns the original."""
    original = urllib.request.urlopen

    def fake(req, timeout=None):
        calls.append(getattr(req, 'full_url', str(req)))
        return _FakeResponse()

    urllib.request.urlopen = fake
    return original


def test_webhook_for_mapped_source():
    config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = 'https://example.test/wh-general'
    poster = DiscordPoster()
    post = Post(text='x', source='web_mentions', dedupe_key='k')
    assert poster._webhook_for(post) == 'https://example.test/wh-general'
    # An unmapped source keeps the default webhook.
    other = Post(text='x', source='jokes', dedupe_key='k')
    assert poster._webhook_for(other) == poster.webhook
    config.DISCORD_SOURCE_WEBHOOKS.pop('web_mentions', None)


def test_post_uses_per_source_webhook():
    calls = []
    original = _install_fake_urlopen(calls)
    try:
        config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = 'https://example.test/wh-general'
        poster = DiscordPoster()
        post = Post(text='hello', source='web_mentions', dedupe_key='k')
        assert poster.post(post) is True
        assert calls == ['https://example.test/wh-general']
    finally:
        urllib.request.urlopen = original
        config.DISCORD_SOURCE_WEBHOOKS.pop('web_mentions', None)


def test_unset_source_webhook_skips_without_http():
    """An empty per-source webhook must skip Discord, never fall back to the
    default channel (mentions don't belong in the announcements channel)."""
    calls = []
    original = _install_fake_urlopen(calls)
    try:
        config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = ''
        poster = DiscordPoster()
        post = Post(text='hello', source='web_mentions', dedupe_key='k')
        assert poster.post(post) is False
        assert calls == []  # no HTTP request was made
    finally:
        urllib.request.urlopen = original
        config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = ''


def test_configured_when_only_source_webhook_set():
    original_url = config.DISCORD_WEBHOOK_URL
    config.DISCORD_WEBHOOK_URL = ''
    config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = 'https://example.test/wh'
    try:
        assert DiscordPoster().configured() is True
    finally:
        config.DISCORD_WEBHOOK_URL = original_url
        config.DISCORD_SOURCE_WEBHOOKS['web_mentions'] = ''


def test_routing_table_lists_discord_for_web_mentions():
    assert 'discord' in config.SOURCE_TARGETS['web_mentions']


def _run_all():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"✓ {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"✗ {t.__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(_run_all())
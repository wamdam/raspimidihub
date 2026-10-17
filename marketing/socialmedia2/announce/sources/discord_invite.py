"""Discord invite source — periodic invitation to the RaspiMIDIHub Discord.

A single fixed post, re-shown on a long cycle (30 days by default). Pacing
comes from the SCHEDULE interval (state.due), not from dedup: the item is
marked announced after delivery, and the next due run resets the cycle so
the invite comes around again — same cycle pattern as the curated-list
sources.
"""
import hashlib

from ..post import Post
from ..text import append_link, llm_or_template
from .base import Source

DISCORD_INVITE_URL = 'https://discord.gg/EVdRgMZ7R6'

_SYSTEM = (
    "You write a short, warm Mastodon post inviting musicians and hardware "
    "tinkerers to the RaspiMIDIHub Discord community. 1-2 sentences, "
    "conversational, at most one emoji, NO hashtags, under 240 characters. "
    "Do not include any URL — the invite link is added separately."
)

_FALLBACK = (
    "Building your own MIDI setup? Join the RaspiMIDIHub Discord — setup "
    "help, feature ideas, and hardware tinkering with other makers."
)

# Dedupe on the FIXED source text, never on the LLM output (house rule).
_KEY = hashlib.sha1(f"discord-invite:{DISCORD_INVITE_URL}".encode()).hexdigest()[:12]


class DiscordInviteSource(Source):
    name = 'discord_invite'

    def _item(self) -> dict:
        return {'text': _FALLBACK, 'url': DISCORD_INVITE_URL}

    def find_new(self, state) -> list:
        if state.is_announced(self.name, _KEY):
            state.reset(self.name)  # cycle over — invite again
        return [self._item()]

    def latest(self) -> list:
        return [self._item()]

    def render(self, item, llm) -> Post:
        text = llm_or_template(llm, _SYSTEM, item['text'],
                               fallback=item['text'], max_len=240,
                               temperature=0.7)
        return Post(text=append_link(f"💬 {text}", item['url']),
                    source=self.name, dedupe_key=_KEY)

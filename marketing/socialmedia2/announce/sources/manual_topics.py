"""Manual Topics source — one curated manual topic per day, deep-linked.

The pool is a committed, curated list of interesting things from the user
manual: ``manual_topics/topics.json`` (one JSON file, list of topics). This
source never generates pool content — it reads the prepared list and posts
one topic per run, the same way video_tips reads its prepared tip pool.

Pool item shape (per entry in manual_topics/topics.json):
    id          stable slug, chosen once (never re-slug a posted topic)
    anchor      pandoc heading slug the topic points at (deep-link target)
    title       short human label (fed to the LLM as the spotlight subject)
    material    grounded facts from the manual the LLM writes from
    screenshots optional filenames under docs/screenshots (first available
                one is attached to the post)
    key         sha1(id)[:12] — stable dedupe key

Selection is the MACHINE's job, not the LLM's: find_new() picks uniformly
at random over the unposted topics via random.SystemRandom (kernel
entropy) and resets the cycle when the pool is exhausted — the same
pattern as video_tips. The LLM only writes the post text from the
prepared material; the deep link and the screenshot are deterministic.

The deep link is https://raspimidihub.com/manual/<major>/#<anchor>,
where <major> is the first component of the Makefile's VERSION (read
via content.read_text so it tracks the checkout / GitHub raw). The
source posts to Mastodon only (public ad, would be noise on Discord).
"""
import hashlib
import json
import random
import re
from pathlib import Path

from .. import config, content
from ..post import Post
from ..text import append_link, clean, llm_or_template
from .base import Source

_SYSTEM = (
    "You write engaging daily spotlights about one thing in the "
    "RaspiMIDIHub user manual for hardware enthusiasts and musicians. "
    "Describe the concrete thing and why it is useful in practice. "
    "TWO to FOUR short sentences, under 280 characters total. Do NOT "
    "write like an advertisement: no hype words (seamless, effortless, "
    "instantly, unleash, transform, supercharge, elevate, game-changer), "
    "no second-person sales pitch ('turn your...', 'imagine...'). No "
    "hashtags, no URLs (the manual link is appended automatically). "
    "At most one emoji, only if it fits naturally. Be specific: name the "
    "screen, the control or the behaviour from the material."
)


def _key(topic_id: str) -> str:
    return hashlib.sha1(topic_id.encode()).hexdigest()[:12]


class ManualTopicsSource(Source):
    """One curated manual topic per run, deep-linked into the HTML manual."""

    name = 'manual_topics'

    def _pool_file(self) -> Path:
        return Path(config.MANUAL_TOPICS_FILE)

    def _load_pool(self) -> list:
        """The prepared topic list. A missing/corrupt file is fatal per-run
        (the whole point of this source is a curated pool), but individual
        malformed entries are skipped so one bad topic can't sink the tick.
        """
        f = self._pool_file()
        if not f.exists():
            print(f"   manual_topics: pool file missing: {f}")
            return []
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError) as e:
            print(f"   manual_topics: unreadable pool file {f.name}: {e}")
            return []
        pool = []
        for t in data.get('topics', []):
            if not (t.get('id') and t.get('anchor') and t.get('material')):
                print(f"   manual_topics: skipping malformed topic "
                      f"({t.get('id', '?')})")
                continue
            t = dict(t)
            t['key'] = t.get('key') or _key(t['id'])
            pool.append(t)
        return pool

    def find_new(self, state) -> list:
        pool = self._load_pool()
        if not pool:
            return []
        unposted = [t for t in pool
                    if not state.is_announced(self.name, t['key'])]
        if not unposted:
            # Cycle exhausted — every topic posted once. Reset and rotate
            # over the curated list again (same pattern as video_tips).
            state.reset(self.name)
            unposted = pool
        return [random.SystemRandom().choice(unposted)]

    def latest(self) -> list:
        """Deterministic for --force testing (no side effects, no state)."""
        return self._load_pool()[:1]

    def _manual_major(self) -> str:
        """First component of the Makefile's VERSION (6.0.0 -> 6)."""
        makefile = content.read_text('Makefile') or ''
        m = re.search(r'^VERSION\s*=\s*(\d+)\.', makefile, re.M)
        if m:
            return m.group(1)
        print("   manual_topics: Makefile VERSION not found — "
              f"falling back to SOCIAL_MANUAL_MAJOR={config.MANUAL_MAJOR}")
        return config.MANUAL_MAJOR

    def _deep_link(self, anchor: str) -> str:
        return f"{config.MANUAL_URL_BASE}/{self._manual_major()}/#{anchor}"

    def render(self, item, llm) -> Post:
        url = self._deep_link(item['anchor'])
        user = (f"Spotlight this topic from the RaspiMIDIHub user manual:\n"
                f"{item.get('title', item['id'])}\n\n"
                f"Material from the manual (ground truth — stay within it):\n"
                f'"""\n{item["material"]}\n"""\n\n'
                "Write only the post text.")
        # The material is self-contained factual prose written for this
        # purpose — use it as-is rather than tacking the title on again.
        fallback = clean(item['material'], max_len=280)
        text = llm_or_template(llm, _SYSTEM, user, fallback=fallback,
                               max_len=280, temperature=0.5)
        post = Post(text=append_link(text, url), source=self.name,
                    dedupe_key=item['key'])

        # Attach the first screenshot that actually resolves (local checkout
        # or GitHub raw). Light-theme variants only, like the catalog.
        for shot in item.get('screenshots', []):
            if shot.endswith('-dark.png'):
                continue
            data = content.read_bytes(f"docs/screenshots/{shot}")
            if data:
                post.media_bytes = data
                post.media_mime = 'image/png'
                post.media_desc = item.get('title', item['id'])[:400]
                break
        return post

"""Notices source — user-provided information, announced from a committed pool.

The pool is ``notices/notices.json``: a committed, human-reviewable list of
things to announce — press coverage, community news, events, anything the
project owner wants shared. The owner hands the information over (in chat to
an agent, or by editing the file directly); an agent adds it as an item and
commits it. This source reads the pool and posts the unannounced items in
file order (order = priority) — it never generates content itself, the same
prepared-pool pattern as manual_topics / video_tips.

Pool item shape (per entry in notices/notices.json):
    key    stable slug, chosen once (never re-slug a posted notice). The
           dedupe key is sha1(key)[:12] — hash the SOURCE (the slug), not
           the text: rewording an unposted item keeps its identity.
    added  ISO date the item was handed over (bookkeeping, not logic)
    text   the raw information the post must be based on — facts only; the
           LLM writes from this material and may not invent beyond it
    url    optional link appended to the post
    image  optional repo-relative image path attached to the post

One-shot items: unlike the curated-list sources, the cycle is NOT reset
when the pool is exhausted — a notice is announced once, ever. The announced
list is never pruned (it stays small); an item is only a candidate while it
remains in the pool file, so removing an item cancels it.

Targets: Mastodon + Discord (#general via DISCORD_WEBHOOK_GENERAL) — the
same routing as web_mentions.
"""
import hashlib
import json
from pathlib import Path

from .. import config, content
from ..post import Post
from ..text import append_link, clean, llm_or_template
from .base import Source

_SYSTEM = (
    "You turn provided information into a short announcement post for "
    "RaspiMIDIHub's social channels (hardware synth enthusiasts and "
    "musicians). Write ONLY from the material given — never invent facts, "
    "quotes, or details that are not in it. TWO to FOUR short sentences, "
    "under 280 characters. No hype words, no sales pitch, no hashtags, no "
    "URLs (links are appended automatically). At most one emoji, only if "
    "it fits. Keep the tone warm and factual. Attribution: when the "
    "material describes community members sharing or discussing "
    "RaspiMIDIHub's own content (videos, articles, releases, apps they "
    "did not make), present that content as the project's — never credit "
    "a community member as its creator."
)

_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
         '.gif': 'image/gif', '.webp': 'image/webp'}


def _key(notice_slug: str) -> str:
    return hashlib.sha1(notice_slug.encode()).hexdigest()[:12]


def _load_pool() -> list:
    """Read the committed pool; missing/empty/malformed -> [] (never crash
    the tick over a broken pool file)."""
    path = Path(config.NOTICES_FILE)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
        items = data.get('notices', [])
    except (json.JSONDecodeError, OSError) as e:
        print(f"⚠️  notices: cannot read {path} ({e}) — nothing to announce.")
        return []
    ok = []
    for it in items:
        if isinstance(it, dict) and it.get('key') and it.get('text'):
            ok.append(it)
        else:
            print(f"⚠️  notices: skipping malformed pool entry: {str(it)[:80]}")
    return ok


class NoticesSource(Source):
    """Announce user-provided information from the committed pool."""

    name = 'notices'

    def find_new(self, state) -> list:
        pool = _load_pool()
        out, seen = [], set()
        for it in pool:
            k = _key(it['key'])
            if k in seen or state.is_announced(self.name, k):
                continue
            seen.add(k)
            item = dict(it)
            item['dedupe'] = k
            out.append(item)
            if len(out) >= config.NOTICES_MAX_PER_RUN:
                break
        return out

    def latest(self) -> list:
        """Deterministic for --force testing (no side effects, no state)."""
        out = []
        for it in _load_pool()[:config.NOTICES_MAX_PER_RUN]:
            item = dict(it)
            item['dedupe'] = _key(it['key'])
            out.append(item)
        return out

    def render(self, item, llm) -> Post:
        # Reserve link budget up front: the URL is user-provided and can be
        # long; body + link must stay under Mastodon's 500 hard cap. The 280
        # figure is a TARGET, not the cap: the render prompt states it so the
        # LLM writes to fit, and if a body still overruns, complete sentences
        # up to the hard cap beat a mid-list word cut (live bug 2026-12-27:
        # a 111-char URL left a 167-char budget and the post ended
        # "...play surfaces, Bluetooth").
        url = item.get('url') or ''
        budget = max(120, 280 - len(url) - 2) if url else 280
        room = max(budget, 500 - len(url) - 2 - 7) if url else max(budget, 493)
        text = llm_or_template(
            llm, _SYSTEM,
            f"Information to announce (use only this material):\n{item['text']}"
            f"\nKeep the body under {budget} characters.",
            fallback=clean(item['text'], room),
            max_len=room,
            temperature=0.4,
        )
        post = Post(text=text, source=self.name,
                    dedupe_key=item.get('dedupe') or _key(item['key']))
        if url:
            post.text = append_link(post.text, url)
        img = item.get('image')
        if img:
            data = content.read_bytes(img)
            if data:
                post.media_bytes = data
                post.media_mime = _MIME.get(Path(img).suffix.lower(),
                                            'image/png')
                post.media_desc = clean(item['text'], 400)
            else:
                print(f"⚠️  notices: image '{img}' not resolvable — "
                      "posting without it.")
        return post
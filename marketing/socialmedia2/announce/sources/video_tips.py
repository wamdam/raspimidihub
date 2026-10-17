"""Video Tips source — 'Tipps & Tricks' posts from YouTube video transcripts.

The tip pool is one committed JSON file per video under ``video_tips/``,
created by the offline editor ``python -m announce.extract_video_tips``.
This source (and the dispatch tick) never downloads or generates anything:
it reads the pool files and posts one tip per run.

Selection is deliberately the MACHINE's job, not the LLM's: find_new() picks
uniformly at random over the unposted tips via ``random.SystemRandom``
(kernel entropy) — LLMs are bad at randomness, and the dedupe state must not
depend on model behaviour. render() is fully deterministic: the stored tip
text verbatim plus the timestamp link computed at extraction time, with no
LLM call. The source therefore also works with SOCIAL_LLM_ENABLED=0.

Pool item shape (per tip entry in video_tips/<video_id>.json):
    text      English tip, ≤260 chars (self-contained)
    timestamp seconds into the video where the feature is discussed
    url       video URL + ?t=<timestamp>
    quote     verbatim transcript excerpt (grounding, human review)
    key       sha1(video_id:quote)[:12] — stable dedupe key
"""
import json
import random
from pathlib import Path

from .. import config
from ..post import Post
from ..text import append_link, clean
from .base import Source

_PREFIX = '💡 '


class VideoTipsSource(Source):
    name = 'video_tips'

    def _pool_dir(self) -> Path:
        return Path(config.VIDEO_TIPS_DIR)

    def _load_pool(self) -> list:
        """Every tip across all per-video files, file-name order.

        A file that fails to parse is skipped, not fatal: one corrupt pool
        file must not take the whole source (and hence the tick) down.
        """
        pool = []
        d = self._pool_dir()
        if not d.is_dir():
            return pool
        for f in sorted(d.glob('*.json')):
            try:
                data = json.loads(f.read_text())
            except (OSError, ValueError):
                print(f"   video_tips: skipping unreadable pool file {f.name}")
                continue
            for tip in data.get('tips', []):
                if not (tip.get('key') and tip.get('url') and tip.get('text')):
                    continue
                pool.append({
                    'video_id': data.get('video_id', f.stem),
                    'title': data.get('title', ''),
                    'text': tip['text'],
                    'url': tip['url'],
                    'key': tip['key'],
                })
        return pool

    def find_new(self, state) -> list:
        pool = self._load_pool()
        if not pool:
            return []  # nothing extracted yet — run extract_video_tips first
        unposted = [t for t in pool if not state.is_announced(self.name, t['key'])]
        if not unposted:
            # Cycle exhausted — every tip posted once. Reset and start the
            # rotation over (same cycle pattern as the curated-list sources).
            state.reset(self.name)
            unposted = pool
        # Uniform pick over the machine's pool, with kernel-entropy
        # randomness — the LLM never sees this selection.
        return [random.SystemRandom().choice(unposted)]

    def latest(self) -> list:
        """Deterministic for --force testing (no side effects, no state)."""
        return self._load_pool()[:1]

    def render(self, item, llm) -> Post:
        # Deterministic on purpose: the text was quality-checked when the
        # pool file was written and is human-reviewable in the repo.
        text = clean(item['text'], max_len=300)
        return Post(text=append_link(f"{_PREFIX}{text}", item['url']),
                    source=self.name, dedupe_key=item['key'])

"""Offline 'Tipps & Tricks' extraction: video transcripts -> tip pool files.

This is the EDITOR step of the video-tips pipeline. It is a manual command
(or a daily systemd timer) and is NEVER part of the dispatch tick — the tick
only reads the pool files this command writes.

Pipeline per video:
  1. video list from the same RSS feed the ``youtube`` source uses;
  2. transcript download (``youtube-transcript-api``, no API key), cached
     once per video id under cache/transcripts/ (raw captions are a
     re-downloadable cache, not content — gitignored, never committed);
  3. chunked LLM extraction. The LLM returns, per tip, the tip TEXT and the
     INDEXES of the transcript segments where the feature is discussed — it
     never picks a timestamp itself. This script computes the timestamp and
     the verbatim quote from those indexes, so a tip whose segments can't be
     found is rejected and the LLM has no way to fabricate a timecode;
  4. one committed file per video: ``video_tips/<video_id>.json``.

Usage (from marketing/socialmedia2/, with the venv interpreter):

    .venv/bin/python -m announce.extract_video_tips              # every video without a tips file yet
    .venv/bin/python -m announce.extract_video_tips --video <id> # one video
    .venv/bin/python -m announce.extract_video_tips --force      # regenerate even if a file exists
    .venv/bin/python -m announce.extract_video_tips --list       # show pool status, do nothing
"""
import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config
from .llm import LLMClient
from .sources.youtube import YouTubeSource

# --- Extraction knobs ------------------------------------------------------
_SEGMENTS_PER_CHUNK = 250   # transcript segments handed to the LLM per call
_MAX_SEGMENTS_PER_TIP = 8  # a tip may point at a short span, not the whole video
_MAX_TIP_CHARS = 260        # stored tip text cap (render trims to 300 incl. prefix)
_QUOTE_CHARS = 320          # verbatim quote stored per tip (for review + dedupe)
_LLM_MAX_TOKENS = 4000      # 15 tips of ~80 tokens of JSON each, with headroom
_LLM_TEMPERATURE = 0.3      # consistent, grounded extraction
_SIMILARITY = 0.6           # word-Jaccard threshold: >= means "same tip twice"

_SYSTEM = (
    "You extract practical 'Tipps & Tricks' (tips & tricks) about "
    "RaspiMIDIHub — an open-source Raspberry Pi USB MIDI hub — from "
    "video transcript segments.\n"
    "Output ONLY strict JSON, no markdown fences, no commentary:\n"
    '{"tips": [{"text": "<tip>", "segments": [<int>, ...]}]}\n'
    "Rules for 'text': English (even if the transcript is in another "
    "language); ONE concrete, self-contained, actionable tip "
    "about a RaspiMIDIHub feature or a MIDI practice actually demonstrated "
    "or discussed in these segments; at most 220 characters; no URLs, no "
    "hashtags, no emoji, no references to the video itself (nothing like "
    "'in the video', 'at 5:12', 'watch the tutorial').\n"
    "Rules for 'segments': 1–8 ASCENDING segment indexes taken from the list "
    "below, covering where that tip's feature is discussed. Only use indexes "
    "that exist in the list.\n"
    "Return as many tips as the segments genuinely support — at least 6 and "
    "up to 15 per call: one tip per DISTINCT, concrete feature or practice "
    "demonstrated or discussed. Do not pad: never rephrase the same tip, "
    "never invent features the segments don't cover. Prefer concrete, "
    "testable features over generalities; skip chit-chat and intros. If the "
    "segments contain fewer than 6 usable tips, return fewer — quality over "
    "quantity. If there are none at all, output {\"tips\": []}."
)

_USER = (
    "Video: {title}\n"
    "Transcript segments (indexes {start}–{end}, one line each):\n"
    "{segments}\n"
    "Now extract the tips (strict JSON only)."
)


def _key(video_id: str, quote: str) -> str:
    return hashlib.sha1(f"{video_id}:{quote}".encode()).hexdigest()[:12]


def _mmss(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60:02d}:{s % 60:02d}"


def _fetch_videos() -> list:
    """Video list (id + title + url), newest first — the youtube source's feed."""
    return YouTubeSource()._fetch()


def fetch_transcript(video_id: str, languages: list = None) -> list:
    """Segments [{start, duration, text}], cached under cache/transcripts/.

    Transcripts are immutable per video, so the cache never expires. Returns
    [] when no transcript is available (raises nothing — fresh uploads often
    gain auto-captions hours later, so the caller just retries next run).
    """
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api import YouTubeTranscriptApiException

    langs = languages or config.VIDEO_TIPS_LANGS
    cache_dir = config.TRANSCRIPT_CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / f"{video_id}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text())['segments']
        except (OSError, ValueError, KeyError):
            pass  # corrupt/old cache shape — re-fetch below

    try:
        transcript = YouTubeTranscriptApi().fetch(video_id, languages=langs)
        segments = transcript.to_raw_data()
        language = getattr(transcript, 'language_code', '')
        if segments:
            cache.write_text(json.dumps(
                {'video_id': video_id, 'language': language,
                 'fetched_at': datetime.now().isoformat(timespec='seconds'),
                 'segments': segments},
                ensure_ascii=False))
            print(f"   transcript {video_id}: {len(segments)} segments "
                  f"({language or 'unknown lang'}) cached.")
            return segments
    except YouTubeTranscriptApiException as e:
        print(f"   transcript {video_id}: unavailable "
              f"({e.__class__.__name__}) — will retry on the next run.")
    return []


def _extract_chunk(llm, title: str, segments: list, start: int, end: int) -> list:
    """One LLM call over segments[start:end] -> list of raw tips (unvalidated)."""
    lines = []
    for i in range(start, end):
        seg = segments[i]
        lines.append(f"[{i}] ({_mmss(seg['start'])}) "
                     f"{re.sub(r'\s+', ' ', seg['text']).strip()}")
    user = _USER.format(title=title, start=start, end=end - 1,
                        segments='\n'.join(lines))
    out = llm.generate(_SYSTEM, user, max_tokens=_LLM_MAX_TOKENS,
                       temperature=_LLM_TEMPERATURE)
    if not out:
        return []
    out = re.sub(r'^```(?:json)?\s*|\s*```$', '', out.strip())
    first, last = out.find('{'), out.rfind('}')
    if first < 0 or last <= first:
        return []
    try:
        data = json.loads(out[first:last + 1])
    except ValueError:
        return []
    tips = data.get('tips')
    return tips if isinstance(tips, list) else []


def _validate_tip(raw, video_id: str, video_url: str, segments: list,
                  start: int, end: int, seen: set) -> dict:
    """Validate one raw tip against the transcript; None on any failure.

    The LLM supplies only text + segment indexes. Timestamp, URL and quote
    are computed HERE from the transcript, so the LLM cannot fabricate a
    timecode — it can only point at segments that demonstrably exist.
    """
    if not isinstance(raw, dict):
        return None
    text = str(raw.get('text') or '').strip()
    if not (10 <= len(text) <= _MAX_TIP_CHARS):
        return None
    idxs = raw.get('segments')
    if (not isinstance(idxs, list) or not idxs
            or len(idxs) > _MAX_SEGMENTS_PER_TIP):
        return None
    try:
        idxs = sorted({int(i) for i in idxs})
    except (TypeError, ValueError):
        return None
    if any(i < start or i >= end for i in idxs):
        return None  # index outside this chunk — hallucination, reject

    first_seg = segments[idxs[0]]
    timestamp = int(first_seg['start'])
    quote = re.sub(r'\s+', ' ',
                   ' '.join(segments[i]['text'].strip() for i in idxs)).strip()
    if len(quote) > _QUOTE_CHARS:
        quote = quote[:_QUOTE_CHARS].rsplit(' ', 1)[0] + '…'
    key = _key(video_id, quote)
    if key in seen or key == '':
        return None
    return {
        'text': text,
        'timestamp': timestamp,
        'time': _mmss(timestamp),
        'url': f"{video_url}&t={timestamp}",
        'quote': quote,
        'key': key,
    }


def _wordset(text: str) -> set:
    return {w for w in re.findall(r'[a-z0-9]+', text.lower()) if len(w) > 3}


def _too_similar(words: set, accepted: list) -> bool:
    """Word-Jaccard check against already-accepted tips: the same tip (or a
    near-rephrasing of it) discussed in a later chunk must not become a
    second pool entry — with 100+ tips per video, padding is the main
    quality risk."""
    if not words:
        return False
    for other in accepted:
        if len(words & other) / len(words | other) >= _SIMILARITY:
            return True
    return False


def extract_video(llm: LLMClient, video: dict) -> int:
    """Extract tips for one video and write video_tips/<id>.json.

    Returns the number of tips written (0 = nothing usable / skipped).
    Skips (returning the existing count) when a tips file exists. Tip count
    scales with video length: one LLM call per 250 transcript segments, up
    to 15 tips per chunk. The per-video cap is a hard limit only when
    configured (SOCIAL_VIDEO_TIPS_PER_VIDEO > 0); otherwise a long video can
    yield 100+ tips.
    """
    vid, url = video['id'], video['url']
    cap = config.VIDEO_TIPS_PER_VIDEO
    out_dir = Path(config.VIDEO_TIPS_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{vid}.json"
    if out_file.exists():
        try:
            n = len(json.loads(out_file.read_text()).get('tips', []))
        except (OSError, ValueError):
            n = -1
        if n > 0:
            print(f"   {vid} '{video.get('title', '?')[:48]}': already has "
                  f"{n} tips — skipping.")
            return n

    segments = fetch_transcript(vid)
    if not segments:
        return 0

    tips, seen, accepted_words = [], set(), []
    total = len(segments)
    chunk_starts = list(range(0, total, _SEGMENTS_PER_CHUNK))
    for ci, start in enumerate(chunk_starts):
        end = min(start + _SEGMENTS_PER_CHUNK, total)
        print(f"   {vid}: LLM chunk {ci + 1}/{len(chunk_starts)} "
              f"(segments {start}–{end - 1})…")
        for raw in _extract_chunk(llm, video.get('title', ''), segments,
                                  start, end):
            tip = _validate_tip(raw, vid, url, segments, start, end, seen)
            if tip is None:
                continue
            words = _wordset(tip['text'])
            if _too_similar(words, accepted_words):
                continue  # near-duplicate of an earlier tip — drop it
            seen.add(tip['key'])
            accepted_words.append(words)
            tips.append(tip)
            if 0 < cap <= len(tips):
                break
        if 0 < cap <= len(tips):
            break
        time.sleep(1.0)  # be polite to the LLM server between chunks

    if not tips:
        print(f"   {vid}: no usable tips extracted.")
        return 0

    out_file.write_text(json.dumps({
        'video_id': vid,
        'title': video.get('title', ''),
        'video_url': url,
        'extracted_at': datetime.now().isoformat(timespec='seconds'),
        'tips': tips,
    }, ensure_ascii=False, indent=2))
    print(f"   {vid}: wrote {len(tips)} tips -> {out_file.name}")
    return len(tips)


def list_pool(videos: list) -> None:
    """Per-video status: transcript cached? tips file? how many tips?"""
    cache_dir = config.TRANSCRIPT_CACHE_DIR
    pool_dir = Path(config.VIDEO_TIPS_DIR)
    for v in videos:
        vid = v['id']
        has_tr = (cache_dir / f"{vid}.json").exists()
        f = pool_dir / f"{vid}.json"
        n = '–'
        if f.exists():
            try:
                n = len(json.loads(f.read_text()).get('tips', []))
            except (OSError, ValueError):
                n = '?'
        print(f"  {vid}  transcript={'yes' if has_tr else 'no '}"
              f"  tips={str(n):>3}  {v.get('title', '')[:56]}")


def main() -> int:
    p = argparse.ArgumentParser(
        prog='announce.extract_video_tips',
        description='Offline tip extraction: transcripts -> video_tips/*.json')
    p.add_argument('--video', metavar='ID', help='process only this video id')
    p.add_argument('--force', action='store_true',
                   help='regenerate a video\'s tips file even if it exists')
    p.add_argument('--list', action='store_true',
                   help='show pool status and exit (no LLM, no writes)')
    args = p.parse_args()

    videos = _fetch_videos()
    if not videos:
        print("No videos from the playlist feed — aborting.")
        return 1

    if args.list:
        print(f"Playlist: {len(videos)} videos "
              f"| pool dir: {config.VIDEO_TIPS_DIR}")
        list_pool(videos)
        return 0

    if args.video:
        videos = [v for v in videos if v['id'] == args.video]
        if not videos:
            print(f"Video {args.video} not in the playlist feed.")
            return 1

    llm = LLMClient()
    if not llm.enabled:
        print("⚠️  LLM disabled (SOCIAL_LLM_ENABLED=0) — extraction needs the "
              "LLM. Enable it and retry.")
        return 1

    if args.force:
        # --force deletes the target file(s) first so extract_video rewrites.
        for v in videos:
            f = Path(config.VIDEO_TIPS_DIR) / f"{v['id']}.json"
            if f.exists():
                f.unlink()
                print(f"   {v['id']}: removed existing tips file (--force).")

    total = 0
    for v in videos:
        total += extract_video(llm, v) or 0
    print(f"\ndone: {total} tip(s) written. Review the files under "
          f"{config.VIDEO_TIPS_DIR} and commit them — the posting source "
          f"(video_tips) reads them.")
    return 0


if __name__ == '__main__':
    sys.exit(main())

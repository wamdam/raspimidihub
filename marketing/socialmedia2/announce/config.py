"""Central configuration: .env loading, paths, schedule, source constants.

Everything tunable lives here and is overridable via environment / .env, so the
same code runs unchanged locally (LLM endpoint from .env, content from the
working copy) and on the website server later (LLM endpoint swapped, content
from GitHub raw).
"""
import os
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
ROOT_DIR = PKG_DIR.parent  # marketing/socialmedia2/


def _load_dotenv(path: Path):
    """Minimal .env loader (no external dependency). First definition wins."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# Load .env from the package root first, then the working directory.
_load_dotenv(ROOT_DIR / '.env')
_load_dotenv(Path.cwd() / '.env')


def _env(key, default=None):
    return os.environ.get(key, default)


# --- Manual topics (curated list of manual deep-links) ---------------------
# Prepared pool: one committed JSON file of interesting things from the
# manual, each with a heading anchor (deep link), grounded material and
# optional screenshots. The source (manual_topics) only reads it — same
# prepared-pool pattern as video_tips, but the pool is hand-curated
# instead of transcript-extracted.
MANUAL_TOPICS_FILE = _env(
    'SOCIAL_MANUAL_TOPICS_FILE', str(ROOT_DIR / 'manual_topics' / 'topics.json')
)
# Base of the HTML manual on the web; the major version is derived from
# the Makefile's VERSION at run time (falls back to SOCIAL_MANUAL_MAJOR).
MANUAL_URL_BASE = _env(
    'SOCIAL_MANUAL_URL_BASE', 'https://raspimidihub.com/manual'
)
MANUAL_MAJOR = _env('SOCIAL_MANUAL_MAJOR', '6')

# --- Content sources ------------------------------------------------------
GITHUB_REPO = _env('SOCIAL_GITHUB_REPO', 'wamdam/raspimidihub')
GITHUB_BRANCH = _env('SOCIAL_GITHUB_BRANCH', 'main')
YOUTUBE_PLAYLIST_ID = _env(
    'SOCIAL_YOUTUBE_PLAYLIST_ID', 'PLtvjGBXW1XVlCX-6kVOwsjVSW12kIFKJ7'
)

# --- Video tips ('Tipps & Tricks' extracted from video transcripts) ---------
# Tip pool: one committed JSON file per video under this directory, created
# by the offline editor `python -m announce.extract_video_tips`. The posting
# source (video_tips) only reads these files.
VIDEO_TIPS_DIR = _env('SOCIAL_VIDEO_TIPS_DIR', str(ROOT_DIR / 'video_tips'))
# Transcript languages to try, in order, when downloading a transcript
# (manually created first, then auto-captions).
VIDEO_TIPS_LANGS = [
    l.strip() for l in _env('SOCIAL_VIDEO_TIPS_LANG', 'de,en').split(',')
    if l.strip()
]
# Hard cap on tips per video; 0 = unlimited (tips scale with video length —
# one LLM call per 250 transcript segments, up to 15 tips per chunk, so a
# long video can yield 100+ tips).
VIDEO_TIPS_PER_VIDEO = int(_env('SOCIAL_VIDEO_TIPS_PER_VIDEO', '0'))

# Where CHANGELOG/README/manual/screenshots are read from. Unset auto-detects
# the local repo (walk up for CHANGELOG.txt) and falls back to GitHub raw, so
# the same code works on a server with no checkout. Set to a path to force a
# local copy, or to a raw base URL to force remote.
CONTENT_BASE = _env('SOCIAL_CONTENT_BASE')
GITHUB_RAW = f'https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}'

# --- LLM (OpenAI-compatible; vLLM at llm.poplr.de by default) -------------
LLM_ENABLED = _env('SOCIAL_LLM_ENABLED', '1') not in ('0', 'false', 'no', '')
LLM_BASE_URL = _env('SOCIAL_LLM_BASE_URL', 'https://llm.poplr.de/v1').rstrip('/')
LLM_MODEL = _env('SOCIAL_LLM_MODEL', 'qwen4-35b-a3b')
LLM_API_KEY = _env('SOCIAL_LLM_API_KEY', '')

# --- Publishers -----------------------------------------------------------
MASTODON_INSTANCE = _env('MASTODON_INSTANCE', 'https://mastodon.social')
MASTODON_ACCESS_TOKEN = _env('MASTODON_ACCESS_TOKEN')
# Discord channel webhook (Channel Settings -> Integrations -> Webhooks):
DISCORD_WEBHOOK_URL = _env('DISCORD_WEBHOOK_URL')

# --- State ----------------------------------------------------------------
STATE_DIR = Path(
    _env('SOCIAL_STATE_DIR', str(Path.home() / '.raspimidihub' / 'socialmedia2'))
)
STATE_FILE = STATE_DIR / 'state.json'
# Raw transcript cache (downloaded YouTube captions). A re-downloadable cache,
# not content — kept under the project dir (gitignored) so it works anywhere
# the checkout is writable, never committed. The committed content is the
# extracted tip pool: video_tips/*.json.
TRANSCRIPT_CACHE_DIR = ROOT_DIR / 'cache' / 'transcripts'

# --- Per-source publisher routing -----------------------------------------
# Which publishers each source posts to. A source NOT listed here goes to every
# configured publisher. 'features' (the public feature/improvement ads) is
# Mastodon-only — those would be noise in the Discord community channel.
# 'jokes', 'midi_facts', 'midi_history', 'quick_tips', 'behind_the_code' are
# also Mastodon-only for the same reason.
# 'manual-features' is Mastodon-only — pure feature spotlights.
SOURCE_TARGETS = {
    'features': ['mastodon'],
    'jokes': ['mastodon'],
    'midi_facts': ['mastodon'],
    'creative_uses': ['mastodon'],  # Educational content, Mastodon only
    'midi_history': ['mastodon'],   # Educational content, Mastodon only
    'quick_tips': ['mastodon'],     # Educational content, Mastodon only
    'behind_the_code': ['mastodon'],  # Developer stories, Mastodon only
    'manual-features': ['mastodon'],  # Manual features only, Mastodon only
    'manual_topics': ['mastodon'],    # Curated manual deep-links, Mastodon only
    'video_tips': ['mastodon'],       # Video tips & tricks, Mastodon only
    'discord_invite': ['mastodon'],   # Discord invite is pointless on Discord itself
    # 'youtube' / 'github' omitted -> all configured publishers
}

# --- Per-source hashtag (source marker + discovery) -----------------------
# A short hashtag appended to every post so the originating source ("which
# tool made this") is identifiable at a glance on the timeline — this is the
# only way to tell, after the fact, whether a post came from `features`
# (changelog) or `manual-features` (the manual DB), which otherwise look
# identical. Doubles as a Mastodon discovery tag. Keep these 1:1 with source
# names so they stay debuggable; edit freely. A source not listed gets no tag.
SOURCE_TAGS = {
    'features': '#changelog',        # changelog-clustered "what changed"
    'manual-features': '#feature',   # manual feature spotlight
    'manual_topics': '#manual',      # curated manual deep-link spotlights
    'evergreen': '#feature',
    'github': '#release',
    'youtube': '#video',
    'jokes': '#midijoke',
    'midi_facts': '#midifact',
    'midi_history': '#midihistory',
    'quick_tips': '#miditip',
    'creative_uses': '#midiidea',
    'behind_the_code': '#devlog',
    'video_tips': '#videotip',       # tip extracted from a video (with t= link)
    'discord_invite': '#community',  # periodic invite to the Discord community
}

# --- Schedule (seconds) for the dispatch tick -----------------------------
# Cadence target: 4-5 Mastodon posts per day in total. youtube and
# manual_topics alternate: each one every 48h, phases offset by ~24h so a
# manual post and a youtube post land on different days.
SCHEDULE = {
    'youtube': int(_env('SOCIAL_INTERVAL_YOUTUBE', 172800)),     # 48h — alternates with manual_topics (event-driven: posts only when a new video is found)
    'github': int(_env('SOCIAL_INTERVAL_GITHUB', 43200)),        # 12h (event-driven)
    'features': int(_env('SOCIAL_INTERVAL_FEATURES', 86400)),    # 24h
    'jokes': int(_env('SOCIAL_INTERVAL_JOKES', 172800)),         # 48h
    'midi_facts': int(_env('SOCIAL_INTERVAL_MIDI_FACTS', 43200)),  # 12h (disabled by default)
    'creative_uses': int(_env('SOCIAL_INTERVAL_CREATIVE_USES', 172800)),  # 48h
    'midi_history': int(_env('SOCIAL_INTERVAL_MIDI_HISTORY', 604800)),  # 1 week
    'quick_tips': int(_env('SOCIAL_INTERVAL_QUICK_TIPS', 172800)),  # 48h
    'behind_the_code': int(_env('SOCIAL_INTERVAL_BEHIND_CODE', 172800)),  # 48h
    'manual-features': int(_env('SOCIAL_INTERVAL_MANUAL_FEATURES', 86400)),  # 24h - manual features only
    'manual_topics': int(_env('SOCIAL_INTERVAL_MANUAL_TOPICS', 172800)),  # 48h - one manual deep-link every 2 days, alternating with youtube
    'video_tips': int(_env('SOCIAL_INTERVAL_VIDEO_TIPS', 172800)),  # 48h - video tips & tricks
    'discord_invite': int(_env('SOCIAL_INTERVAL_DISCORD_INVITE', 2592000)),  # 30 days
}

SITE_URL = _env('SOCIAL_SITE_URL', 'https://raspimidihub.com')

# --- Sources to disable (comma-separated names, e.g. 'midi_facts,midi_history')
DISABLED_SOURCES = {
    s.strip()
    for s in _env('SOCIAL_DISABLED_SOURCES', 'midi_facts').split(',')
    if s.strip()
}

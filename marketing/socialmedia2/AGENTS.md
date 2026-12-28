# Social Media Posting Architecture

This document describes the architecture and patterns for the RaspiMIDIHub social media posting system (`announce/`).

## Key Decisions

### Deduplication Pattern

**Hash the SOURCE text, not the LLM output.**

The dedupe key is computed on the raw source material (CHANGELOG entry, fact text, joke text), not on the LLM's rewritten version. This ensures:
- Same source → same hash → no reposting
- LLM can vary the wording without breaking deduplication
- Cycle rotation works correctly

### Features Source: LLM-Driven Topic Consolidation

**Group related changelog entries into topics, not individual posts.**

The features source uses LLM clustering to prevent repetition:
- Parses the **entire** CHANGELOG (all entries), so the pool isn't limited to
  the current dev cycle — the old 50-entry cap made every feature post about
  link-local / MIDI 2.0 / runs-on-any-computer
- Asks the LLM to group entries into coherent topics (e.g., "Link-local IP", "MIDI 2.0", "Network MIDI")
- Each topic contains 3-5 related entries spanning multiple versions
- Tracks **topics** in state, not individual entries
- The topic's dedupe key is a hash of its **member entry hashes**
  (`_topic_id`), NOT the LLM-generated title. Hashing the title regenerated a
  fresh id every run and defeated dedup — the direct cause of the repeated
  link-local posts. Hash the source, not the output.
- Renders ONE consolidated post per topic that tells the complete story

### Topic Tracker: cross-cluster anti-repetition (active)

`topic_tracker.py` is a second line of defense keyed on **stable keywords**
(`link_local`, `midi_2_0`, `wifi`, `cables`, …), each with a minimum gap
(`TOPIC_GAPS`). `run_source` calls `is_topic_recent()` before posting and
`mark_topic()` after — so even if the LLM re-clusters the same subject under a
new entry set (new dedupe key), the subject is still suppressed for its gap
window. A suppressed cluster is marked announced so the source advances to a
different topic instead of re-picking it every tick. Only tracked topics gate;
`extract_topic()` returns `'general'` for everything else and `'general'` is
never gated or marked (that would suppress whole sources like jokes).

> Historical note: `mark_topic()` had **zero call sites** for a long time, so
> the tracker was dead code and `is_topic_recent()` always returned False. It
> is now wired into `run_source`. Keyword matching is whole-word (`\b`) —
> substring matching misfired (`'ap'` inside `'shape'`).

**Why topic consolidation?**

Without consolidation, the same bug fix story gets posted multiple times:
- v5.0.0: "link-local fallback self-assigns"
- v5.0.2: "Network MIDI didn't set up link-local"
- v5.0.3: "direct cable still didn't come up"
- v5.1.0: "removed leftover link-local setting"
- v5.1.2: "link-local kept at all times"
- v5.1.5: "direct cable keeps link-local indefinitely"

With consolidation, this becomes ONE topic:
> "Direct Ethernet cables now work reliably. The link-local IP fallback (169.254.x.x) on eth0 has been stabilized across multiple releases—survives reboots, coexists with DHCP, and is advertised correctly for mirroring."

**LLM clustering prompt:**
- Temperature: 0.2 (deterministic, consistent grouping)
- Output format: JSON object `{topic_title: description}`
- Keyword matching assigns entries to topics
- Fallback: each entry becomes its own topic if LLM fails

**Rendering consolidated topics:**
- The LLM writes ONE post that tells the RESOLVED state, not the journey
- For bug fixes: "Direct cables now work" not "We fixed this 5 times"
- For features: Highlights the final capability, not incremental changes

### Evergreen Features Source: Core Feature Spotlights

**Rotate through documented features, not just changelog entries.**

The evergreen source ensures the channel talks about what the software DOES, not just what changed:
- 12 curated features from the user manual
- Each feature has a screenshot and manual context
- Rotates through all features before cycling
- LLM renders each feature with grounding in the manual

**Evergreen feature list:**
1. Routing Matrix
2. Network MIDI Mirroring
3. Rack View
4. Play Surfaces (Cartesian, Euclidean, Arpeggiator)
5. Tracker
6. Filters & Mappings
7. Plugins (CC LFO, Smoother, Velocity Curve, etc.)
8. Autosave & Backup
9. Spectator Mirroring
10. MIDI Learn
11. Bluetooth MIDI
12. Light/Dark Themes

### Jokes Source: Curated List Pattern

**Use a fixed list of 100 jokes, not LLM generation on-the-fly.**

The jokes source:
- Stores 100 pre-written MIDI-themed jokes in a Python list
- Posts one joke per 9-hour interval
- Hashes the SOURCE joke text for deduplication
- LLM can polish each joke before posting (optional enhancement)
- Cycle restarts after all 100 jokes are posted

**Why not generate on-the-fly?**
- LLM-generated jokes can't be deduplicated (output varies)
- Curated list ensures quality and variety
- Proper state tracking works correctly
- 100 jokes = ~375 days of content at 1 per 9 hours

### Video Tips Source: LLM-Extracted, Machine-Selected

**The LLM is an offline *editor*; the dispatch tick is a pure *mechanical
picker*.** "Tipps & Tricks" posts are mined from the video transcripts of the
RaspiMIDIHub YouTube channel (same playlist the `youtube` source watches).

Two strict separations:

1. **Offline extraction (`python -m announce.extract_video_tips`).**
   Run manually or by the optional daily `video_tips_extract.timer` —
   **never by the dispatch tick.** Per video:
   - transcript download via `youtube-transcript-api` (no API key),
     cached once per video id under `cache/transcripts/` (re-downloadable
     cache, gitignored — NOT committed; transcripts are immutable per video);
   - chunked LLM extraction: one LLM call per 250 transcript segments, each
     asked for up to 15 tips. Tip count therefore **scales with video
     length** — a long video can yield 100+ tips (hard cap only when
     `SOCIAL_VIDEO_TIPS_PER_VIDEO > 0`, default 0 = unlimited);
   - **the LLM never picks a timestamp.** It returns the tip text plus the
     *indexes* of the transcript segments where the feature is discussed;
     the script computes timestamp + URL + verbatim quote from those
     indexes. A tip whose indexes can't be found is rejected — the LLM has
     no way to fabricate a timecode.
2. **Online posting (`sources/video_tips.py`).** Reads one committed JSON
   file per video from `video_tips/`, filters out announced tips (dedupe key
   = `sha1(video_id:quote)[:12]` — hash the source, not the output), and
   picks **one tip uniformly at random via `random.SystemRandom()`** —
   kernel entropy, no LLM in the loop (LLMs are bad at randomness, and
   dedupe state must not depend on model behaviour). `render()` is fully
   deterministic (stored text verbatim + the `?t=` timestamp link, no LLM
   call), so the source also works with `SOCIAL_LLM_ENABLED=0`.

**Tip file shape** (`video_tips/<video_id>.json`, committed — the pool IS
the content, human-reviewable and diffable in git):

```json
{
  "video_id": "…", "title": "…",
  "video_url": "https://www.youtube.com/watch?v=…",
  "extracted_at": "…",
  "tips": [
    {
      "text": "English tip, self-contained, ≤260 chars",
      "timestamp": 412, "time": "06:52",
      "url": "https://www.youtube.com/watch?v=…&t=412",
      "quote": "verbatim transcript excerpt (grounding for review)",
      "key": "sha1(video_id:quote)[:12]"
    }
  ]
}
```

**Quality guard against padding:** with 100+ tips per video the LLM's
main failure mode is rephrasing the same tip across chunks. Beyond the
prompt rules ("one tip per DISTINCT feature, never pad"), the extraction
script drops any tip whose word-Jaccard similarity to an already-accepted
tip is ≥ 0.6 (`_SIMILARITY`).

**Cycle behaviour:** when every tip is announced once, `state.reset`
restarts the rotation (same pattern as the curated-list sources).

**Videos without a transcript** (captions not up yet — auto-captions can
appear hours after upload) are logged and skipped; the next extraction run
retries them. Existing tip files are never touched by later runs
(`--force` regenerates a video's file).

### Fact-Lint: no ungrounded claims (the "mobile app" incident)

**Content must be true, and the pipeline enforces that deterministically.**

The `behind_the_code` pool once shipped a story claiming we "developed a
mobile app because the web interface was bad" — there is no app; the
product is a web app (touch-first web UI, PWA "Add to Home Screen" only).
The pool had been bulk-written as generic dev stories with **no
grounding** — the `year` fields even predated the project's first release
(v1.0.0, 2026-04-05) — and nothing in the pipeline checked facts. The
system has strong *repetition* defence (hash the source, topic tracker,
category gaps) and previously no *accuracy* defence at all.

Now:

- **Every product-history story carries a grounding citation** —
  `"source": "<path from repo root> § <section label>"` — pointing at the
  document (repo `AGENTS.md` design-decision sections, `CHANGELOG.txt`,
  `docs/manual/…`) the story is grounded in. No citation, no story.
- **`announce/content_lint.py`** is a deterministic (no-LLM) fact-lint:
  - `check_text(post.text)` runs in `run_source` for **every source, on
    every candidate post, before publishing** (dispatch tick and manual
    runs alike): known-false claims (e.g. any native mobile/desktop app)
    fail the post — it is logged, not posted, and marked announced so the
    source advances instead of failing the same item every tick. It is
    pure in-memory (no repo access), so it also works on the deployed
    machine.
  - `check_item(source, item)` runs at **commit time** on the pool
    itself: the citation must resolve (file exists, section label
    present) and the story `year` must be post first-release.
- **Commit-time checks (run before committing any pool change):**

  ```bash
  cd marketing/socialmedia2
  ./.venv/bin/python3 -m announce.content_lint      # pools + citations
  ./.venv/bin/python3 tests/test_content_lint.py    # or via pytest
  ```

**Discipline:** when a source tells *narrative* about the product's
development, every story must be true to a document in the repo — the
repo `AGENTS.md` design-decision sections and the CHANGELOG are rich
sources of true material. When a false claim ships, add one small named
rule to `content_lint.py` plus a test — do not grow the lint into a
general content critic.

**Language guard: every post is English (owner rule, 2026-12-28).**
`llm_or_template` appends a language directive to every system prompt at
the single chokepoint all rendering goes through: posts are English
whatever language the source material is in; a short "(originally in …)"
note about the source language is allowed; a verbatim quote from the
source may stay in its original language. On top of that,
`content_lint.check_text` rejects a post that is *substantially*
non-English (≥3 distinct non-English function words from DE/PT/ES/FR **and**
≥10% of words; URLs are excluded from the count so `.com` cannot read as
Portuguese "com") — the 2026-12-28 Portuguese gpupo.com thank-you (an
English post quoting a short foreign passage still passes) is the
regression fixture in `tests/test_language_policy.py`. Video-tip
extraction additionally requires English tips even when the transcript is
in another language.

### Content Branch Guard: announcements reflect `main`, never a feature branch

**Feature branches carry unreleased work; the announcer must never announce
from them.**

The dispatch timer runs from the repo checkout — whatever branch happens to
be checked out. Product content (CHANGELOG, manual, screenshots, Makefile)
used to be read straight from the working tree, so a checkout on a feature
branch leaked unreleased features into posts: `feat-api`'s CHANGELOG carries
an entire "Unreleased — AI control surface" section (intent API, MIDI
capture, chapter 19) that `features` would happily cluster and post as if it
had shipped.

`content.py` now enforces the release boundary at the single chokepoint every
product-content source goes through:

- **Off-ref reads resolve against the git ref.** When the local checkout sits
  on a branch other than `CONTENT_REF` (env `SOCIAL_CONTENT_REF`, default
  `main`), every local `read_text`/`read_bytes`/`_list_dir` resolves against
  that ref via `git show` / `git ls-tree`. The mode is visible in every
  dispatch header: `content: local-git:main @ … (branch: feat-api, ref ok —
  working tree ignored)`.
- **Fail-closed.** A path missing from the ref (or a missing ref) yields
  `None`/`[]` plus a one-time warning — never a silent fallback to the
  working tree. Announcing nothing beats announcing unreleased work.
- **On-ref reads use the working tree.** On `main` itself the working tree is
  read directly, so draft/uncommitted edits show up — local preview on main
  keeps working.
- **Escape hatch:** `SOCIAL_CONTENT_REF=<branch>` points the announcer at
  in-flight work — preview only; never leave it set on the dispatcher machine.
- **Scope:** product content only. The bot's own queues (`notices.json`,
  `manual_topics/topics.json`, `video_tips/`, jokes) are read from the
  working tree by their sources — curated, committed content, identical
  across branches. `content_lint.check_item` keeps reading the working tree
  at commit time (it validates citations against the tree the commit lands
  on). The remote path (server without a checkout) was already branch-pinned
  via `GITHUB_RAW`/`GITHUB_BRANCH`.
- **Regression guard:** `tests/test_content_branch.py` builds a throwaway
  repo (released `main` + unreleased `feat` branch, `feat` checked out) and
  asserts the announcer serves main's content; against the pre-fix code the
  reproduction fails with the leak signature, not an import error.

### Web Mentions Source: DuckDuckGo Search → LLM Verdict → Thank-You Post

**Find what third parties write about us; announce only the praise.**

`web_mentions.py` searches DuckDuckGo ~4×/day (6h interval) for the configured
queries, and posts a thank-you (`#mentions`) to Mastodon and Discord (#general,
via the `DISCORD_WEBHOOK_GENERAL` per-source webhook) only when a NEW page is
found that is genuinely about RaspiMIDIHub AND speaks favourably about it.

**The pipeline, and why each stage exists:**

1. **Search via curl, POSTed — never python-requests, never GET.**
   DDG's bot detection fingerprints the TLS stack: python-requests and
   urllib answer with the anomaly challenge (HTTP 202, "select all squares
   containing a duck") from server IPs even with perfect browser headers,
   while curl passes (verified 2026-12-27: curl 200 and requests 202 in the
   same minute). `_post_form` shells out to curl, falling back to requests
   when curl is missing. Additionally, a burst of requests flags the IP for
   a cooldown window even for curl — **never probe DDG in a loop while
   testing**; that is what flags the IP.
2. **Challenge cooldown.** A challenged search sets
   `search_cooldown_until` in state (default 45 min); ticks inside the window
   skip searching instead of retrying into the flag and prolonging it.
3. **Own-domain exclusion at parse time.** `raspimidihub.com`, YouTube,
   Mastodon and our GitHub org are dropped before anything else sees them
   (configurable). Lookalike domains (`raspimidihub.com.evil.net`) are NOT
   excluded — host matching is exact-or-subdomain, and path entries
   (`github.com/wamdam`) match a path prefix.
4. **Freshness, two levels.** Search-level: DDG's `df=d|w|m|y` param (verified
   real — `df=d` narrowed 10 results to 1; approximate, DDG dates by crawl
   time). Page-level: `article:published_time` / `<time datetime>` extraction
   rejected against `SOCIAL_WEB_MENTIONS_MAX_AGE_DAYS` (default off).
5. **LLM verdict per candidate page.** Fetch the page (7-day cache), extract
   readable text, ask the LLM for
   `{relevant, sentiment: positive|mixed|negative, quote, summary}` at
   temperature 0.2. The quote is the grounding — nothing is posted from a
   title alone. Keyword-score heuristic when the LLM is off/unavailable
   (conservative: needs the product name + a positive marker + no negative
   markers; heuristic verdicts never engage).
6. **Engagement posts for critical/mixed mentions** (owner-approved
   auto-post, 2026-12-27). `relevant + mixed/negative`, LLM-judged only,
   renders a constructive post: acknowledge, invite the community's
   experience, invite a GitHub issue — two links (discussion + tracker) plus
   the tag, budgeted against Mastodon's 500 hard cap with the body target
   stated in the prompt (same pattern as notices). Guardrails in the render
   prompt: never repeat the complaint as verified fact, never name the
   author, never claim a fix/version/workaround the repo does not document.
   Cap `SOCIAL_WEB_MENTIONS_MAX_ENGAGEMENT` (default 1; 0 disables the path).
   Positive mentions keep the thank-you post (`MAX_POSTS`); over-cap items
   stay unjudged-remembered (not `seen`) so a postable mention is never lost.
7. **Two state lists.** `announced` = posted (dedupe key = sha1 of the
   canonical URL — hash the SOURCE, never the LLM wording). `seen` =
   judged-not-postable, so rejected URLs are never re-analysed (no wasted
   LLM calls). URLs whose page fetch FAILED are not remembered — they retry
   next tick.
8. **`latest()` is cache-only.** The smart scheduler probes `latest()` for
   every due source; a live search there would multiply DDG traffic. A cold
   cache returns `[]` — the due `find_new()` does the live search anyway.
   Use a plain dry run (not `--force`) to test live.

**Politeness budget:** 2 queries × ~4 searches/day + ≤5 page fetches per tick,
all cached (search 2h, pages 7d). Tune `SOCIAL_WEB_MENTIONS_QUERIES` and the
interval before adding more.

### Notices Source: User-Provided Information (Committed Pool)

**The project owner hands over information to announce; the pool file is the
contract.** `notices/notices.json` is a committed, human-reviewable pool of
things to announce — press coverage, community news, events, anything. The
source posts its unannounced items; it never generates content itself (the
same prepared-pool pattern as `manual_topics` / `video_tips`).

**Hand-off workflow (either route, same result):**

1. The owner tells an agent in chat what to announce (raw facts, links, an
   optional image) — or edits `notices/notices.json` directly.
2. The agent adds the item below and commits it. The pool file is the only
   thing that changes; the source, schedule, and routing already exist.
3. The next due tick (6h) announces it — ≤2 items per run, file order =
   priority.

**Item format:**

```json
{
  "key": "stable-slug-choose-once",
  "added": "2026-12-27",
  "text": "raw information the post must be based on — facts only",
  "url": "optional link appended to the post",
  "image": "optional repo-relative image path, attached to the post"
}
```

**Rules:**

- `key` is a stable slug chosen **once** — the dedupe key is `sha1(key)[:12]`
  (hash the SOURCE, not the text: rewording an unposted item keeps its
  identity; re-slugging a posted item would announce it twice).
- **One-shot:** the cycle is never reset — an item is announced once, and
  only while it remains in the file (removing an item cancels it).
- **The pool is a queue, not an archive:** once an item has been posted,
  remove it from `notices/notices.json` (the managing agent does this when
  handling the next notice). Reason: the shared `State.mark()` prunes each
  source's `announced` list to the last 500 keys — an announced item left
  in the file whose key ages out of that window could be resurrected. With
  queue hygiene the file only ever holds pending items, so pruning can
  never re-announce anything. History lives in git and in `state.json`.
- The LLM writes **only from `text`** — the system prompt forbids inventing
  facts, quotes, or details beyond the material. With the LLM off, the
  fallback posts the trimmed `text` verbatim.
- **Attribution guard:** community members who share or discuss the
  project's content (videos, articles, releases) are never presented as
  its creators — enforced in the render system prompt, so it holds for
  every item, not just the one that triggered it.
- The link budget is reserved up front (body + URL ≈ ≤280, body floor 120),
  so even a long user-provided URL stays under Mastodon's 500 hard cap.
- Malformed entries (missing `key` or `text`) are skipped with a warning; a
  missing or broken pool file never crashes the tick.
- Targets: Mastodon + Discord `#general` (`DISCORD_WEBHOOK_GENERAL`, same
  routing as `web_mentions`), tag `#notice`, scheduler category `community`.

## Target Audience

**Hardware enthusiasts, not DAW/software users.**

The RaspiMIDIHub audience consists of:
- Musicians who build and tinker with their own gear
- Hardware synth owners and enthusiasts
- People who value physical MIDI connections (5-pin DIN, TRS, USB)
- Electronics hobbyists working with Raspberry Pi, GPIO, opto-isolators
- Users of THRU boxes, patch bays, and hardware routing
- People who appreciate the tactile nature of hardware music gear

**What resonates:**
- Physical cables, connectors, and adapters
- Hardware routing and signal flow
- Raspberry Pi and electronics tinkering
- Classic MIDI concepts (16 channels, baud rate, cable length limits)
- The joy of connecting physical gear together

**What to avoid:**
- DAW references (Pro Tools, Logic, Ableton, etc.)
- Software plugins, VSTs, virtual instruments
- Computer-centric music production workflows
- Purely digital/synthetic content

This audience values the hands-on, physical aspect of music technology.

## Overview

The system autonomously posts to Mastodon and Discord using a modular, source-based architecture. Each source knows how to find content, render it with an LLM, and post to configured publishers.

## Architecture

```
announce/
├── config.py           # .env loading, schedules, publisher routing
├── content.py          # Content resolution — product content sourced from the
│                       #   CONTENT_REF git branch (main), never a feature-branch
│                       #   working tree (see § Content Branch Guard)
├── content_lint.py     # Deterministic fact-lint (tick: post text; commit: pools + citations)
├── state.py            # JSON store: announced keys, last-run timestamps
├── llm.py              # LLMClient - OpenAI-compatible API wrapper
├── mastodon_client.py  # Mastodon publisher + fetch
├── mastodon_analyzer.py # Post engagement analyzer
├── discord_client.py   # Discord publisher
├── post.py             # Post dataclass (text, media, dedupe_key)
├── text.py             # Markdown strip, length trim, llm_or_template
├── dispatch.py         # The "tick" - runs due sources
├── scheduler.py        # Smart scheduling with categories
├── topic_tracker.py    # Topic-level anti-repetition
├── extract_video_tips.py # OFFLINE editor: transcripts -> video_tips/*.json
├── __main__.py         # CLI for manual testing
└── sources/
    ├── base.py         # Source contract (find_new, latest, render)
    ├── features.py     # LLM-clustered CHANGELOG topics
    ├── evergreen.py    # Core feature spotlights from manual
    ├── youtube.py      # YouTube playlist updates
    ├── github.py       # GitHub release announcements
    ├── jokes.py        # MIDI-themed jokes (Mastodon only)
    ├── midi_facts.py   # "Did you know?" MIDI facts (Mastodon only)
    ├── midi_history.py # MIDI history facts (Mastodon only)
    ├── quick_tips.py   # Practical MIDI tips (Mastodon only)
    ├── creative_uses.py # Creative application ideas (Mastodon only)
    ├── behind_the_code.py # Development stories (Mastodon only)
    ├── video_tips.py   # Video tips & tricks: SystemRandom pick from pool
    ├── manual_topics.py # Curated manual deep-links: SystemRandom pick from topics.json
    ├── web_mentions.py # Third-party articles/blogs/reviews via DuckDuckGo search
    ├── notices.py      # User-provided information from the committed pool
    └── discord_invite.py # 30-day community invite (fixed post, Mastodon)
```

Tip pool files (content, committed): `video_tips/<video_id>.json`, one per
video, created by `extract_video_tips.py`. Raw transcript cache (gitignored,
never committed): `cache/transcripts/<video_id>.json`. User-provided
announcements (content, committed): `notices/notices.json` — see § "Notices
Source".

## Core Abstractions

### 1. Source Contract

Every source implements:

```./.venv/bin/python3
class Source(ABC):
    name: str = ''  # Unique identifier, used in state and routing

    def find_new(self, state, llm=None) -> list:
        """Return items to announce now (may mutate/seed state). [] if nothing.
        
        Note: features.py requires llm for topic clustering.
        """

    def latest(self) -> list:
        """Return the most recent item(s) ignoring state (for --force testing)."""

    def render(self, item, llm) -> Post:
        """Turn one item into a publishable Post."""
```

**Key patterns:**
- `find_new()` handles deduplication and state seeding
- `latest()` enables `--force` testing without state changes
- `render()` transforms raw content into a `Post` with LLM assistance
- **features.py**: `find_new(state, llm)` clusters topics before returning

### 2. Post Value Object

```./.venv/bin/python3
@dataclass
class Post:
    text: str              # The post content (≤280 chars for Mastodon)
    source: str            # Source name (e.g., 'jokes', 'features')
    dedupe_key: str        # SHA1 hash for deduplication
    media_bytes: Optional[bytes] = None  # Optional image attachment
    media_mime: Optional[str] = None
    media_desc: Optional[str] = None     # Alt text for accessibility
```

### 3. State Management

State is stored in `~/.raspimidihub/socialmedia2/state.json`:

```json
{
  "jokes": {
    "announced": ["hash1", "hash2"],
    "last_run": 1234567890.0
  },
  "features": {
    "announced": ["topic_hash_1", "topic_hash_2"],
    "last_run": 1234567900.0
  },
  "evergreen": {
    "announced": ["feature_hash_1"],
    "last_run": 1234567910.0
  }
}
```

**State methods:**
- `is_announced(source, key)` - Check if item was posted
- `mark(source, key)` - Mark item as announced
- `mark_delivered(source, key, publisher)` - Track per-publisher delivery
- `reset(source)` - Reset state (cycle exhausted)
- `due(source, interval)` - Check if source is due to run

**Note:** For `features`, the key is a topic hash, not an individual entry hash.

### 4. Scheduling

Scheduling is a **stateless tick** - no long-running process:

```./.venv/bin/python3
# config.py
SCHEDULE = {
    'jokes': 32400,        # 9 hours
    'midi_facts': 43200,   # 12 hours
    'features': 14400,     # 4 hours
    'evergreen': 14400,    # 4 hours (product category)
    'youtube': 3600,       # 1 hour
    'github': 3600,        # 1 hour
}
```

The `dispatch.py` tick:
1. Runs every ~10 minutes via systemd timer
2. Checks each source's `last_run` against its interval
3. Runs due sources, updates `last_run`
4. Survives crashes and machine downtime (Persistent=true)

### 5. Publisher Routing

```./.venv/bin/python3
# config.py
SOURCE_TARGETS = {
    'features': ['mastodon'],
    'evergreen': ['mastodon'],
    'jokes': ['mastodon'],
    'midi_facts': ['mastodon'],
    # 'youtube' / 'github' omitted -> all publishers
}
```

- Sources **not listed** post to **all configured publishers**
- Sources **listed** post only to specified publishers
- Add a new publisher class to `build_publishers()` in `__main__.py`
- **Per-source Discord channels:** `DISCORD_SOURCE_WEBHOOKS` (config.py) maps a
  source to its own channel webhook — e.g. `web_mentions` and `notices` →
  `DISCORD_WEBHOOK_GENERAL` (#general), while youtube/github keep the default
  `DISCORD_WEBHOOK_URL`.
  A mapped source whose webhook is **unset skips Discord** (logged, returns
  False) — it never falls back to the default channel. Safe because delivery
  is tracked per publisher: the other platform posts once, and the skipped
  side catches up on a later tick once the webhook is configured.
- **Webhook URLs are secrets.** `.env` (where they live) is gitignored —
  never commit it, never echo a full webhook value into chat or a commit
  message, and edit it with tools that don't print the value back. After
  configuring one, verify it never entered history:
  `git log --all -S'<token>'` must come back empty.

### 6. Smart Scheduling

The scheduler uses content categories and time-of-day weights:

```./.venv/bin/python3
# scheduler.py
CATEGORIES = {
    'educational': ['midi_facts', 'creative_uses', 'midi_history', 'quick_tips'],
    'product': ['features', 'evergreen', 'github'],
    'entertainment': ['jokes', 'behind_the_code'],
    'community': ['youtube'],
}
```

**Time-based weights:**
- Morning (8-11): Educational focus
- Afternoon (12-17): Product focus
- Evening (18-22): Entertainment focus
- Night (23-7): Minimal, mostly entertainment

**Anti-repetition:**
- Minimum gap between same-category posts (3-6 hours)
- Topic tracking prevents similar content within categories

## Creating a New Source

### Step 1: Create the source file

```./.venv/bin/python3
# announce/sources/my_source.py
from ..post import Post
from ..text import append_link, llm_or_template
from .base import Source

_SYSTEM = "Your system prompt for the LLM..."

class MySource(Source):
    name = 'my_source'

    def find_new(self, state, llm=None) -> list:
        # 1. Fetch/collect candidate items
        # 2. Filter out already announced (state.is_announced)
        # 3. Return up to N items (usually 1)
        # 4. If none left, state.reset(self.name) and start over
        #
        # Note: If using LLM for clustering/selection, accept llm parameter
        pass

    def latest(self) -> list:
        # Return the most recent item(s) for --force testing
        pass

    def render(self, item, llm) -> Post:
        # Transform one item into a Post using the LLM
        text = llm_or_template(llm, _SYSTEM, user_prompt, fallback, max_len=280)
        return Post(
            text=append_link(text, "https://raspimidihub.com"),
            source=self.name,
            dedupe_key=hashlib.sha1(item['text'].encode()).hexdigest()[:12]
        )
```

### Step 2: Register the source

```./.venv/bin/python3
# announce/__main__.py
from .sources.my_source import MySource

SOURCES = {s.name: s for s in (
    YouTubeSource(), GithubSource(), FeaturesSource(), EvergreenSource(),
    JokesSource(), MidiFactsSource(), MySource()
)}
```

### Step 3: Add to schedule

```./.venv/bin/python3
# announce/config.py
SCHEDULE = {
    # ... existing ...
    'my_source': int(_env('SOCIAL_INTERVAL_MY_SOURCE', 86400)),  # 24h
}
```

### Step 4: Configure routing (optional)

```./.venv/bin/python3
# announce/config.py
SOURCE_TARGETS = {
    # ... existing ...
    'my_source': ['mastodon'],  # or omit for all publishers
}
```

### Step 5: Test

```bash
# Dry-run (preview)
./.venv/bin/python3 -m announce my_source

# Publish
./.venv/bin/python3 -m announce my_source --post

# Force render latest (no state change)
./.venv/bin/python3 -m announce my_source --force

# Run dispatch tick
./.venv/bin/python3 -m announce.dispatch
```

## LLM Integration

### System Prompts

Keep system prompts concise and specific:

```./.venv/bin/python3
_SYSTEM = (
    "You write engaging 'Did you know?' facts about MIDI for musicians and "
    "tech enthusiasts. One or two short sentences, conversational tone. "
    "No emoji, no source attribution, no URLs, no hashtags. "
    "Stay under 280 characters."
)
```

### Fallback Strategy

Always provide a fallback for when the LLM is unavailable:

```./.venv/bin/python3
text = llm_or_template(
    llm, _SYSTEM, user,
    fallback="Default text if LLM unavailable",
    max_len=280,
    temperature=0.6
)
```

### Temperature Settings

- **0.0-0.3**: Deterministic, consistent (topic clustering, facts, specs)
- **0.5-0.7**: Balanced creativity (feature descriptions, renderings)
- **0.7-0.9**: High creativity (jokes, creative content)

### LLM-Driven Topic Clustering (features.py)

```./.venv/bin/python3
# Cluster system prompt
_CLUSTER_SYSTEM = (
    "You are a technical content curator. Your job is to GROUP changelog entries "
    "into coherent announcement topics.\n\n"
    "CRITICAL: Multiple entries about the SAME topic must be grouped together.\n"
    "Examples:\n"
    "- All entries about 'link-local IP' or '169.254' = ONE topic\n"
    "- All entries about 'Network MIDI' = ONE topic\n"
    "- All entries about 'MIDI 2.0' = ONE topic\n\n"
    "Output format: A JSON object where keys are topic titles and values are "
    "brief descriptions."
)

# Usage
def _cluster_topics(self, llm) -> list:
    entries = self._candidates()[:50]  # Limit to recent entries
    # Format entries by version
    # Call llm.generate(_CLUSTER_SYSTEM, _CLUSTER_USER, temperature=0.2)
    # Parse JSON, match entries to topics by keyword
    # Return list of {id, title, description, entries}
```

## Caching

For web scraping, cache content to avoid rate limits:

```./.venv/bin/python3
_CACHE_DIR = Path(config.STATE_DIR) / 'my_source_cache'
_CACHE_DURATION = 24 * 3600  # 24 hours

def _cached_fetch(url: str, cache_key: str, duration: int = _CACHE_DURATION):
    # Check cache first
    # Fetch if expired or missing
    # Store with timestamp
    pass
```

## Deduplication

Use SHA1 hashing for deduplication keys:

```./.venv/bin/python3
def _key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]
```

- Hash the **raw source text**, not the LLM output
- For `features`: hash the **topic title**, not individual entries
- This prevents reposting the same fact even if rewritten differently
- Reset state when cycle is exhausted (rotate through all items)

## Best Practices

### Do

- **Keep sources focused**: One type of content per source
- **Use state properly**: Deduplicate, track last_run, reset on cycle exhaustion
- **Provide fallbacks**: Always have a template fallback for LLM failures
- **Cache external content**: Avoid rate limits and speed up execution
- **Score and rank**: If multiple candidates, pick the best one
- **Test with --force**: Verify rendering without state changes
- **Handle errors gracefully**: One source failing shouldn't break the tick
- **Use LLM for clustering**: Group related entries to prevent repetition
- **Tell the resolved state**: For bug fixes, describe the solution, not the journey

### Don't

- **Don't hardcode URLs in posts**: Use `append_link()` with config.SITE_URL
- **Don't skip deduplication**: Always check `state.is_announced()`
- **Don't make sources time-sensitive**: Use state intervals, not wall-clock time
- **Don't forget to register**: Add source to `SOURCES` dict in `__main__.py`
- **Don't ignore errors**: Log failures but keep the tick running
- **Don't post incremental fixes**: Consolidate related bug fixes into one story
- **Don't rely on keyword extraction**: Use LLM for topic detection

## Adding a New Publisher

1. Create `announce/my_publisher.py`:

```./.venv/bin/python3
class MyPublisher:
    name = 'my_publisher'

    def __init__(self):
        # Load credentials from config

    def configured(self) -> bool:
        # Return True if properly configured

    def post(self, post) -> bool:
        # Post to the platform
        # Return True on success, False on failure
```

2. Add to `build_publishers()` in `__main__.py`:

```./.venv/bin/python3
def build_publishers() -> list:
    return [p for p in (MastodonPoster(), DiscordPoster(), MyPublisher()) if p.configured()]
```

3. Optionally add routing in `SOURCE_TARGETS`

## Environment Variables

```bash
# LLM Configuration
SOCIAL_LLM_ENABLED=1              # Enable LLM (0 = use templates only)
SOCIAL_LLM_BASE_URL=https://llm.poplr.de/v1
SOCIAL_LLM_MODEL=qwen4-35b-a3b
SOCIAL_LLM_API_KEY=

# Publisher Configuration
MASTODON_INSTANCE=https://mastodon.social
MASTODON_ACCESS_TOKEN=your_token
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
DISCORD_WEBHOOK_GENERAL=                     # optional: #general webhook for web_mentions + notices (see Publisher Routing)

# Content Sources
SOCIAL_GITHUB_REPO=wamdam/raspimidihub
SOCIAL_GITHUB_BRANCH=main
SOCIAL_YOUTUBE_PLAYLIST_ID=PL...
SOCIAL_CONTENT_REF=main                   # git ref PRODUCT content is read from when the
                                          # checkout is on another branch (fail-closed);
                                          # see § Content Branch Guard. Preview-only escape
                                          # hatch — never set on the dispatcher machine.

# Video tips (extract_video_tips / video_tips source)
SOCIAL_VIDEO_TIPS_DIR=                      # default: <socialmedia2>/video_tips
SOCIAL_VIDEO_TIPS_LANG=de,en                # transcript languages, in order
SOCIAL_VIDEO_TIPS_PER_VIDEO=0               # 0 = unlimited (scales with length)

# Manual topics (manual_topics source — curated manual deep-links)
SOCIAL_MANUAL_TOPICS_FILE=                  # default: <socialmedia2>/manual_topics/topics.json
SOCIAL_MANUAL_URL_BASE=https://raspimidihub.com/manual
SOCIAL_MANUAL_MAJOR=6                       # fallback only; normally derived from the Makefile's VERSION
SOCIAL_INTERVAL_MANUAL_TOPICS=172800        # 48h — one manual deep-link every 2 days (alternates with youtube)

# Web mentions (web_mentions source — DuckDuckGo search for third-party praise)
SOCIAL_INTERVAL_WEB_MENTIONS=21600          # 6h — ~4 searches/day, posts only on a NEW positive mention
SOCIAL_WEB_MENTIONS_QUERIES=raspimidihub,raspimidihub midi hub   # comma-separated
SOCIAL_WEB_MENTIONS_FRESHNESS=m             # search-level date filter: d/w/m/y ('' = off)
SOCIAL_WEB_MENTIONS_MAX_AGE_DAYS=0          # page-level date filter (0 = off)
SOCIAL_WEB_MENTIONS_EXCLUDE_DOMAINS=raspimidihub.com,youtube.com,youtu.be,mastodon.social,github.com/wamdam
SOCIAL_WEB_MENTIONS_MAX_NEW=5               # analyse at most N new URLs per tick
SOCIAL_WEB_MENTIONS_MAX_POSTS=2             # post at most N mentions per tick
SOCIAL_WEB_MENTIONS_MAX_ENGAGEMENT=1        # critical/mixed mentions → engagement post per tick (0 disables)
SOCIAL_WEB_MENTIONS_CHALLENGE_COOLDOWN_MINUTES=45   # back-off after a DDG bot challenge

# Notices (notices source — user-provided information from the committed pool)
SOCIAL_NOTICES_FILE=                       # default: <socialmedia2>/notices/notices.json
SOCIAL_INTERVAL_NOTICES=21600              # 6h — checks the pool, posts pending notices
SOCIAL_NOTICES_MAX_PER_RUN=2               # post at most N pending notices per tick

# Discord invite (discord_invite source)
SOCIAL_INTERVAL_DISCORD_INVITE=2592000      # 30 days

# Scheduling (optional overrides)
SOCIAL_INTERVAL_YOUTUBE=172800          # 48h — alternates with manual_topics
SOCIAL_INTERVAL_GITHUB=43200            # 12h (event-driven)
SOCIAL_INTERVAL_FEATURES=86400          # 24h
SOCIAL_INTERVAL_EVERGREEN=14400         # (evergreen is not scheduled)
SOCIAL_INTERVAL_JOKES=172800            # 48h
SOCIAL_INTERVAL_MIDI_FACTS=43200        # 12h (disabled by default)

# State and Cache
SOCIAL_STATE_DIR=~/.raspimidihub/socialmedia2
```

## Deployment

### Systemd Timer

```ini
# /etc/systemd/system/socialmedia2.timer
[Unit]
Description=RaspiMIDIHub Social Media Dispatcher

[Timer]
OnBootSec=5min
OnUnitActiveSec=10min
Persistent=true

[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/socialmedia2.service
[Unit]
Description=RaspiMIDIHub Social Media Service

[Service]
Type=oneshot
User=<user>
WorkingDirectory=<install_dir>/marketing/socialmedia2
Environment=PATH=<install_dir>/marketing/socialmedia2/.venv/bin
ExecStart=<install_dir>/marketing/socialmedia2/.venv/bin/./.venv/bin/python3 -m announce.dispatch
```

### Git Workflow: social media work commits to `main`

Social-media changes (sources, pools, docs) are committed to `main` — the
release branch, and the boundary the announcer reads product content from
(§ Content Branch Guard). Feature branches rebase onto `main` afterwards
(`git checkout <feature> && git rebase main`). The dispatcher timer runs
from whatever branch is checked out; the branch guard keeps announcements
on `main` regardless, but committing social work straight to `main` keeps
the pool queues (notices, manual topics, video tips) consistent across
branches.

### Manual Testing

```bash
# Preview a source
./.venv/bin/python3 -m announce jokes

# Publish a source
./.venv/bin/python3 -m announce jokes --post

# Force render (no state change)
./.venv/bin/python3 -m announce features --force
./.venv/bin/python3 -m announce evergreen --force

# Run full dispatch tick
./.venv/bin/python3 -m announce.dispatch

# Fetch last N Mastodon posts
./.venv/bin/python3 -m announce --fetch-mastodon 50

# Fetch and analyze engagement patterns
./.venv/bin/python3 -m announce --fetch-mastodon 50 --analyze

# Test smart scheduler
./.venv/bin/python3 -m announce --test

# Video tips: offline extraction (editor step, never part of the tick)
./.venv/bin/python3 -m announce.extract_video_tips --list   # pool status
./.venv/bin/python3 -m announce.extract_video_tips          # new videos only
./.venv/bin/python3 -m announce.extract_video_tips --video <id> --force
```

## Current Sources

| Source | Schedule | Target | Content |
|--------|----------|--------|---------|
| jokes | 48h | Mastodon | MIDI-themed jokes (curated list of 100) |
| midi_facts | 12h (disabled) | Mastodon | "Did you know?" facts from Wikipedia/midi.guide |
| features | 24h | Mastodon | LLM-clustered CHANGELOG topics (prevents repetition) |
| evergreen | (unscheduled) | Mastodon | Core feature spotlights from manual |
| youtube | 48h | Mastodon + Discord | New YouTube uploads (event-driven); alternates with `manual_topics` (~24h phase offset) |
| github | 12h | Mastodon + Discord | GitHub releases (event-driven) |
| midi_history | 1 week | Mastodon | MIDI history facts |
| quick_tips | 48h | Mastodon | Practical MIDI tips |
| creative_uses | 48h | Mastodon | Creative application ideas |
| behind_the_code | 48h | Mastodon | Development stories — grounded in documented decisions (repo AGENTS.md / CHANGELOG); every story carries a source citation verified by `content_lint` |
| manual-features | 24h | Mastodon | Feature spotlights from the 87-feature manual database (`#feature`) |
| video_tips | 48h | Mastodon | Video tips & tricks (SystemRandom pick, `?t=` link, pool from `video_tips/*.json`) |
| manual_topics | 48h | Mastodon | Curated manual deep-links (`#manual`): SystemRandom pick from `manual_topics/topics.json`, LLM writes from prepared material, deep link `raspimidihub.com/manual/<major>/#<anchor>`, manual screenshot attached when available; cycle resets like the curated lists. Alternates with `youtube` — one manual deep-link every 2 days |
| web_mentions | 6h | Mastodon + Discord (`#general`) | Third-party articles/blogs/reviews about RaspiMIDIHub found via DuckDuckGo search (`#mentions`): LLM judges each candidate page for relevance + sentiment, posts genuine positive mentions with a quote + article link; **critical/mixed mentions get a constructive engagement post** (acknowledge + invite experience + issue-tracker link, `MAX_ENGAGEMENT` default 1). Event-driven — searches ~4×/day. Discord side uses `DISCORD_WEBHOOK_GENERAL` (the #general channel webhook) |
| notices | 6h | Mastodon + Discord (`#general`) | User-provided information (`#notice`): committed pool `notices/notices.json` — the owner hands over facts (via an agent in chat, or by editing the file); the source posts unannounced items (≤2/run, file order = priority), LLM writes strictly from the item's `text`. One-shot items, no cycle reset. See § "Notices Source" for the item format + workflow |
| discord_invite | 30 days | Mastodon | Fixed invite to the Discord community (`#community`); cycle resets like the curated lists |

**Overall cadence target: 4–5 Mastodon posts per day.** The intervals above
were tuned against the measured posting rate (~6–8/day before the 2026-11
rebalance); the smart scheduler additionally caps output at one source per
category per tick and enforces the per-category minimum gaps.

## Troubleshooting

### Source not posting

1. Check `state.json` - is the item already announced?
2. Run with `--force` to test rendering
3. Check logs for fetch/render errors
4. Verify source is registered in `SOURCES` dict
5. For `features`: ensure LLM is available for clustering

### Product posts look stale / miss new features while on a feature branch

By design. Product content is sourced from `main` only (`§ Content Branch
Guard`), so a checkout on `feat-api` &c. makes `features`/`evergreen`/
`manual_topics`/`manual-features` read main's CHANGELOG/manual — the
dispatch header shows `local-git:main @ … (working tree ignored)`. To
preview in-flight work: check out `main`, or set `SOCIAL_CONTENT_REF` to the
feature branch for the run (preview only). A `content: WARNING — cannot read
…` line means a path is missing from the ref (fail-closed) — check the ref
name, not the working tree.

### LLM not responding

1. Check `SOCIAL_LLM_ENABLED` and `SOCIAL_LLM_BASE_URL`
2. Test connectivity: `curl <LLM_URL>`
3. Verify fallback text is reasonable
4. Check LLM server logs for 500 errors

### Topic clustering failing

1. Check LLM response format (should be JSON object)
2. Verify entries are limited to 50 (larger payloads fail)
3. Fallback: each entry becomes its own topic
4. Check temperature setting (should be 0.2 for consistency)

### Rate limiting

1. Increase cache duration
2. Add User-Agent headers
3. Check source-specific rate limits

### State corruption

1. Delete `state.json` (will re-seed on next run)
2. Or reset specific source: `state.reset(source_name)`
3. For `features`: old entry-based state won't match new topic-based keys

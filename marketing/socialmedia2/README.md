# RaspiMIDIHub social announcer

A small framework that autonomously announces RaspiMIDIHub news to Mastodon:

- **YouTube** — new uploads from the playlist (via the public RSS feed, no API key).
- **GitHub** — new releases of `wamdam/raspimidihub` (public REST API, no auth).
- **Features** — rotating spotlights of recent features & improvements from the
  `CHANGELOG`, with a matching screenshot.
- **Video tips** — "Tipps & Tricks" mined from the video *transcripts* of the
  same playlist: an offline editor (`python -m announce.extract_video_tips`)
  turns each transcript into a committed `video_tips/<video_id>.json` file of
  tips, each with a `?t=` link to the moment the feature is discussed. The
  posting source then picks one tip per run with machine randomness
  (`random.SystemRandom`) — the LLM only wrote the tips, it never selects.
- **Manual topics** — one curated interesting thing from the *user manual*
  every 2 days (alternating with the YouTube poster), deep-linked into the
  HTML manual (`raspimidihub.com/manual/<major>/#<anchor>`). The prepared pool is the
  committed `manual_topics/topics.json` list (same pattern as video tips,
  but hand-curated instead of transcript-extracted); each topic carries
  grounded material for the LLM to write from, the heading anchor for the
  deep link (major version derived from the Makefile's VERSION at run
  time), and optional screenshots from the manual that are attached to the
  post. Machine picks the next topic (`random.SystemRandom`); the cycle
  resets when the pool is exhausted. Mastodon only, `#manual`.
- **Discord invite** — a fixed invitation to the RaspiMIDIHub Discord
  community, re-posted every 30 days (Mastodon only, `#community`).

Every post is written by a local LLM for quality, with a deterministic template
fallback if the LLM is unreachable. Posts go to the **publishers** each source is routed to —
**Mastodon** and/or a **Discord** channel webhook — with per-target delivery
tracking so a partial failure retries only the target that missed (no
double-posting). Discord auto-embeds YouTube/GitHub links; feature posts upload
their screenshot.

**Routing** (config `SOURCE_TARGETS`): YouTube and GitHub releases go to *all*
configured publishers (Mastodon + Discord); the `features` spotlights are the
public ads and go to **Mastodon only** — they'd be noise in the Discord
community channel. A source not listed in `SOURCE_TARGETS` posts everywhere.

This is a **workstation/server-side marketing tool** — it is *not* part of the
Pi appliance image and does not ship to the device. It supersedes the older
`../socialmedia/` generator.

## Architecture

```
announce/
  config.py          env/.env loading, paths, schedule, source constants
  llm.py             LLMClient — OpenAI-compatible (vLLM on `spark` by default)
  mastodon_client.py \
  discord_client.py  publishers — post(Post); each has .name/.configured()/.post()
  state.py           JSON store: announced keys, seed flag, last-run per source
  content.py         read CHANGELOG/README/manual/screenshots: local repo or GitHub raw
  text.py            markdown strip / length trim / llm-or-template
  post.py            Post dataclass (text, media, dedupe_key)
  sources/
    base.py          Source contract: find_new() / latest() / render()
    youtube.py  github.py  features.py  video_tips.py  manual_topics.py  …
  extract_video_tips.py  offline editor: transcripts -> video_tips/*.json
  __main__.py        CLI — run one source by hand
  dispatch.py        the "tick" — run whichever sources are due
video_tips/          committed tip pool: one JSON file per video
manual_topics/       committed curated topic pool (topics.json) for manual deep-links
cache/               gitignored raw-transcript cache (re-downloadable)
systemd/             dispatch timer + optional daily tip-extraction timer
```

Three abstractions carry the design:

1. **`Source`** — `find_new(state)` detects un-announced items (and *seeds* state
   on first run so old items aren't backfired); `render(item, llm)` builds the
   post with a per-source prompt; `latest()` powers `--force` for testing.
2. **`LLMClient`** — the single place that talks to the model.
3. **State** — per-source `announced` keys + `last_run`, so scheduling is
   crash-safe and survives the machine being off.

**Scheduling is a stateless tick.** One systemd timer fires `dispatch.py` every
~10 min; it runs each source whose interval (config `SCHEDULE`: youtube 1h,
github 1h, features 4h, midi_history 1 week) has elapsed since its `last_run`. Adding a source later
is one module + one schedule entry — no new unit files.

## Install

```bash
python3 -m venv marketing/socialmedia2/.venv
marketing/socialmedia2/.venv/bin/pip install -r marketing/socialmedia2/requirements.txt
cp marketing/socialmedia2/.env.example marketing/socialmedia2/.env
# edit .env: Mastodon token and/or Discord webhook URL; LLM endpoint if not `spark`
```

## Usage

Run from the `marketing/socialmedia2/` directory (so the `announce` package
resolves), using the venv interpreter:

```bash
cd marketing/socialmedia2
.venv/bin/python -m announce youtube              # preview (dry-run)
.venv/bin/python -m announce youtube --post       # publish
.venv/bin/python -m announce features --force      # render latest, no state change
.venv/bin/python -m announce all --post            # every source once
.venv/bin/python -m announce.dispatch              # run whatever's due (what the timer calls)

# Video tips: offline extraction (run by hand, or the optional
# systemd/video_tips_extract.timer daily). Never part of the dispatch tick.
.venv/bin/python -m announce.extract_video_tips --list        # pool status
.venv/bin/python -m announce.extract_video_tips               # videos without a tips file yet
.venv/bin/python -m announce.extract_video_tips --video <id>  # (re)do one video
```

## Running the loops

On hosts without systemd timers, two plain loop scripts (start from this
directory, e.g. in `tmux` or under `nohup`):

```bash
./run.sh            # dispatch tick every 30 min (what actually posts)
./run_extract.sh    # tip extraction once per day (idempotent: skips videos
                    # that already have a tips file, retries videos whose
                    # captions aren't up yet; fast no-op when nothing is new)
```

Both are stateless loops over the same state store, so they survive restarts;
after a new video lands, the next `run_extract.sh` pass fills its tips file
and the next `run.sh` tick can already post from it.

Dry-run never publishes and never marks items announced. On the **first** run a
source *seeds* its baseline (records what already exists, announces nothing), so
only items that appear afterwards get posted.

## Scheduling (systemd)

The committed `.service` ships with placeholders (no machine-specific paths in
git). Fill them in for this host, then install — e.g.:

```bash
USER_NAME=$(whoami)
INSTALL_DIR=$(pwd)/marketing/socialmedia2     # absolute path to this dir
sed -e "s|<USER>|$USER_NAME|" -e "s|<INSTALL_DIR>|$INSTALL_DIR|" \
    marketing/socialmedia2/systemd/socialmedia2.service \
    | sudo tee /etc/systemd/system/socialmedia2.service >/dev/null
sudo cp marketing/socialmedia2/systemd/socialmedia2.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now socialmedia2.timer
systemctl list-timers socialmedia2.timer
```

(The installed copy under `/etc/systemd/system/` is local-only and never
committed.)

## Deploying to the website server

The content layer reads from GitHub raw when there's no local checkout, so the
server stays current with every `git push` — no redeploy to update its
knowledge. Two things to set in the server's `.env`:

- **`SOCIAL_LLM_BASE_URL` + `SOCIAL_LLM_API_KEY`** — the default
  `https://llm.poplr.de/v1` (model `qwen4-35b-a3b`) is a public HTTPS endpoint,
  reachable from the server; just copy the API key into the server's `.env`.
  Point it at another OpenAI-compatible endpoint if needed, or set
  `SOCIAL_LLM_ENABLED=0` to fall back to templates.
- **`MASTODON_ACCESS_TOKEN`** — the posting account.

`SOCIAL_CONTENT_BASE` can stay unset (auto GitHub raw) or be pinned explicitly.

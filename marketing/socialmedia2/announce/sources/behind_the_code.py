"""Behind the Code source — developer stories and technical deep-dives.

Posts about the development process, technical challenges, and design decisions
behind RaspiMIDIHub. Humanizes the project and educates users about the tech.

**Grounding discipline:** every story must be true to a document in the
repo and carries ``"source": "<path from repo root> § <section label>"``
pointing at it. The repo's AGENTS.md design-decision sections and the
CHANGELOG are the primary sources of true material. The citation is
verified by ``announce.content_lint`` at commit time — no citation, no
story. (This pool was once bulk-written as ungrounded filler; one story
claimed a mobile app that does not exist. That is why this discipline
exists.)
"""
import hashlib

from .. import config
from ..post import Post
from ..text import append_link, llm_or_template
from .base import Source

_SYSTEM = (
    "You write engaging behind-the-scenes stories about software development. "
    "Conversational, human tone. Share the 'why' behind technical decisions. "
    "One or two short sentences. No hashtags, no URLs, no emoji. "
    "Stay under 280 characters. "
    "The story must stay strictly true to the given text: do not add facts, "
    "features, or products that are not mentioned."
)

# Curated behind-the-code stories — every one grounded in a document in
# the repo (see the module docstring). `source` is the grounding
# citation: "<path from repo root> § <section label>"; content_lint
# verifies the path exists and the label appears in it.
_BEHIND_CODE = [
    {
        "id": 1,
        "text": "The hub is built for hard power cuts: the Pi gets switched off at the wall with no clean shutdown. So the root filesystem stays read-only, config writes are atomic, and yanking the power loses unsaved edits and nothing else.",
        "topic": "reliability",
        "year": 2026,
        "source": "AGENTS.md § Hard power cuts are normal",
    },
    {
        "id": 2,
        "text": "Autosave writes into two slots in a ping-pong. A power cut mid-write can corrupt only the slot being written; the other still holds the previous good state, and gzip's CRC is the validity check. That is the whole power-cut guarantee.",
        "topic": "persistence",
        "year": 2026,
        "source": "AGENTS.md § Ping-pong (two slots), not one file",
    },
    {
        "id": 3,
        "text": "The Pi has no battery-backed clock, so we never store absolute dates for user-facing 'when' info. It's stored as uptime plus boot id and shown relatively — items from before the last reboot just say so.",
        "topic": "reliability",
        "year": 2026,
        "source": "AGENTS.md § No RTC",
    },
    {
        "id": 4,
        "text": "Encoding a full config took ~750 ms on the Pi — enough to audibly jitter a live part, because json.dumps holds the GIL. So autosave forks a child process with its own GIL on the housekeeping cores; the MIDI loop never executes the encode at all.",
        "topic": "performance",
        "year": 2026,
        "source": "AGENTS.md § fork-on-save, not an on-loop encode cache",
    },
    {
        "id": 5,
        "text": "The kernel silently drops queued MIDI events when its per-client FIFO fills (200 events by default) — then wipes the whole pending queue. That was the root cause of the stuck/missing-note class; we now run every client at the kernel ceiling and count every overflow episode.",
        "topic": "timing",
        "year": 2026,
        "source": "CHANGELOG.txt § Version 6.0.0",
    },
    {
        "id": 6,
        "text": "MIDI 1.0 behaviour is byte-identical, always. Every hi-res path is golden-tested against the legacy path over the full 7-bit domain, so enabling MIDI 2.0 can never change what a MIDI 1.0 device hears.",
        "topic": "midi2",
        "year": 2026,
        "source": "AGENTS.md § MIDI 1.0 behaviour is byte-identical, always",
    },
    {
        "id": 7,
        "text": "MIDI 2.0 support is probed at runtime, never a flag. On stock Raspberry Pi kernels — which ship it off — the hub runs the untouched legacy code paths, verified on real hardware. Graceful degradation is structural, not a switch.",
        "topic": "midi2",
        "year": 2026,
        "source": "AGENTS.md § Graceful degradation is structural, not a flag",
    },
    {
        "id": 8,
        "text": "We don't convert between MIDI 1.0 and 2.0 in userspace — the kernel does it per receiving client. Spec-compliant, and verified: velocity 100 goes in, 0xC924 comes out.",
        "topic": "midi2",
        "year": 2026,
        "source": "AGENTS.md § the KERNEL does all 1.0↔2.0 conversion",
    },
    {
        "id": 9,
        "text": "One constant was wrong for the project's whole life: an ALSA length variable had the TIME_STAMP_REAL bit set (0x01 instead of 1<<2), and it silently broke all SysEx transmit until MIDI-CI debugging caught it. Lesson: verify against the kernel uapi headers, not plausible-looking names.",
        "topic": "debugging",
        "year": 2026,
        "source": "AGENTS.md § SND_SEQ_EVENT_LENGTH_VARIABLE",
    },
    {
        "id": 10,
        "text": "Two test Pis can't form a MIDI 2.0 link, so we built a full virtual one: UMP endpoint, function blocks, a hi-res CC sweep, even a MIDI-CI responder. Every MIDI 2.0 UX check runs against it.",
        "topic": "testing",
        "year": 2026,
        "source": "AGENTS.md § Testing without MIDI 2.0 hardware",
    },
    {
        "id": 11,
        "text": "New devices arrive disconnected. Nothing injects MIDI until you route it — one tap connects a pair. Explicit routing by default is the hub's first design goal.",
        "topic": "routing",
        "year": 2026,
        "source": "docs/manual/01-introduction.md § Explicit routing by default",
    },
    {
        "id": 12,
        "text": "Unfiltered, unmapped connections are wired straight into the ALSA kernel sequencer — no userspace hop. Latency on the direct path is effectively zero, which is why the hub feels like a THRU box, not software.",
        "topic": "latency",
        "year": 2026,
        "source": "docs/manual/01-introduction.md § Sub-millisecond routing on direct connections",
    },
    {
        "id": 13,
        "text": "MIDI-CI is point-to-point by design: a dedicated client subscribed to one device at a time. Routing CI SysEx through the fan-out graph would corrupt the conversation, and MUIDs are random per power cycle — so identity keys on stable device ids instead.",
        "topic": "midi2",
        "year": 2026,
        "source": "AGENTS.md § MIDI-CI is point-to-point by design",
    },
    {
        "id": 14,
        "text": "The hub serves its own live API reference: every route with a summary, parameters derived from the handler source, and the file:line to read. It's generated from the running build, so it always matches the firmware you're actually talking to.",
        "topic": "api",
        "year": 2026,
        "source": "AGENTS.md § Talking to a running hub",
    },
    {
        "id": 15,
        "text": "Social posts deep-link into the manual, and heading anchors are pandoc slugs we treat as stable: reword a heading and every posted link breaks. If a title must change, we pin the old slug instead.",
        "topic": "docs",
        "year": 2026,
        "source": "AGENTS.md § Deep links (HTML manual)",
    },
    {
        "id": 16,
        "text": "There is no app to download — the hub is a touch-first web UI, mobile-first, that runs from any phone. Wheels, faders, and toggles replace dropdowns; the PWA install button just adds a home-screen icon.",
        "topic": "ui",
        "year": 2026,
        "source": "docs/manual/01-introduction.md § Mobile-first UI",
    },
    {
        "id": 17,
        "text": "Stock Raspberry Pi kernels ship every MIDI 2.0 config off, so we asked upstream to turn them on. The answer: a PR adding the USB-audio-MIDI v2 option to all Pi defconfigs. Once it lands in apt, the UMP module rebuild becomes unnecessary.",
        "topic": "midi2",
        "year": 2026,
        "source": "AGENTS.md § raspberrypi/linux#7474",
    },
    {
        "id": 18,
        "text": "Two writers could each open their own read-only-to-read-write remount window in parallel — and a second writer remounting read-only mid-write would corrupt the first. So one cross-process lock guards the window, and it blocks the writer, never the MIDI loop.",
        "topic": "reliability",
        "year": 2026,
        "source": "AGENTS.md § One cross-process flock guards",
    },
    {
        "id": 19,
        "text": "Every manual Save drops a rolling backup — last 50, gzipped, each with a coarse diff summary: counts of what changed, not which knob. Restore is a matter of minutes, not hours.",
        "topic": "safety",
        "year": 2026,
        "source": "AGENTS.md § backups/backup-NNNNN.json.gz",
    },
    {
        "id": 20,
        "text": "Every browser connected to the hub sees every change in real time over SSE. Point a second phone at the hub and it mirrors the whole session live — the same sync layer that drives the UI.",
        "topic": "sync",
        "year": 2026,
        "source": "CHANGELOG.txt § Version 1.0.0",
    },
    {
        "id": 21,
        "text": "Connect to the hub's WiFi and the phone's captive portal pops the UI automatically — we answer the probes of Android, iOS, macOS, and Windows. First-time setup without typing an IP.",
        "topic": "connectivity",
        "year": 2026,
        "source": "CHANGELOG.txt § Captive portal",
    },
    {
        "id": 22,
        "text": "The loop that carries MIDI, SSE, and REST runs pinned to an isolated CPU core, so housekeeping hiccups can't jitter the audio path. Treat the Pi like a guitar pedal: yank the power, plug it back in next week, it boots to the same state.",
        "topic": "performance",
        "year": 2026,
        "source": "docs/manual/01-introduction.md § isolated CPU core for the MIDI path",
    },
    {
        "id": 23,
        "text": "The plugin API stays 7-bit integers even under MIDI 2.0 — every built-in plugin and third-party code included. Hi-res is opt-in per parameter, and whole numbers serialise as ints, so no config migration.",
        "topic": "plugins",
        "year": 2026,
        "source": "AGENTS.md § The plugin API stays",
    },
    {
        "id": 24,
        "text": "Open source under the GPL, with a documented plugin API in Python. You can read exactly what the hub does to your MIDI — and extend it.",
        "topic": "philosophy",
        "year": 2026,
        "source": "docs/manual/01-introduction.md § Open, inspectable, extensible",
    },
    {
        "id": 25,
        "text": "A bare Ethernet cable that won't come up without a network — the link-local IP fallback (169.254.x.x) was stabilised across five releases until the direct cable just works.",
        "topic": "connectivity",
        "year": 2026,
        "source": "CHANGELOG.txt § a server-less direct cable keeps its link-local indefinitely",
    },
]


def _key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


class BehindTheCodeSource(Source):
    name = 'behind_the_code'

    def find_new(self, state) -> list:
        """Find the oldest unposted story."""
        unposted = [
            story for story in _BEHIND_CODE
            if not state.is_announced(self.name, _key(story['text']))
        ]

        if not unposted:
            state.reset(self.name)
            unposted = _BEHIND_CODE

        # Return oldest by ID
        unposted.sort(key=lambda x: x['id'])
        return [unposted[0]]

    def latest(self) -> list:
        """Return the first story for --force testing."""
        return [_BEHIND_CODE[0]]

    def pool_items(self) -> list:
        """Full pool for commit-time fact linting (content_lint)."""
        return list(_BEHIND_CODE)

    def render(self, item, llm) -> Post:
        """Transform the story into an engaging post."""
        user = (
            f"Write a behind-the-scenes story about software development (topic: {item['topic']}):\n"
            f"{item['text']}\n\n"
            "Make it conversational and human. One or two sentences. "
            "No hashtags, no URLs, no emoji. "
            "Keep every factual claim exactly as given — do not invent "
            "features, products, or history."
        )
        text = llm_or_template(
            llm, _SYSTEM, user,
            fallback=item['text'],
            max_len=280,
            temperature=0.7
        )
        return Post(
            text=append_link(text, "https://raspimidihub.com"),
            source=self.name,
            dedupe_key=_key(item['text'])
        )

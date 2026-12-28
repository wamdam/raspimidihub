"""Deterministic fact-lint for postable content.

The pipeline has strong *repetition* defence (hash-the-source dedupe,
topic tracker, category gaps) but no *accuracy* defence: nothing between
the content pool and the publish call checks that a post is true. The
behind_the_code pool once claimed RaspiMIDIHub ships a mobile app —
there is no app; the product is a touch-first web UI (PWA "Add to Home
Screen" only), and the pool's own ``year`` fields predated the
project's first release (v1.0.0, 2026-04-05).

This module is the accuracy defence. It is deliberately rule-based and
deterministic (no LLM): a fact-checker that can hallucinate is not a
fact-checker.

Two layers:

1. :func:`check_text` — pure in-memory checks on a rendered post's text.
   Runs in ``run_source`` for every source, on every candidate post,
   before publishing (dispatch tick and dry-runs alike). No filesystem
   access, no dependencies — it must stay that way, the tick runs on a
   machine that does not carry the repo.

2. :func:`check_item` — structural checks on curated pool items
   themselves: product-history stories must carry a grounding citation
   (``"<path from repo root> § <section label>"``) pointing at the
   document the story is grounded in, and that citation must resolve
   (file exists, section label present). Runs at commit time:
   ``python -m announce.content_lint`` (needs a repo checkout, hence
   never on the tick).

When a false claim ships, add one small named check here plus a test.
Do not grow this into a general content critic — the curation
discipline (grounded pools, citations) is the primary defence; the lint
is the backstop against regressions.
"""
from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

# announce/ -> socialmedia2/ -> marketing/ -> repo root
REPO_ROOT = Path(__file__).resolve().parents[3]

# The project's first release is v1.0.0, 2026-04-05 (CHANGELOG).
# Product-history content must not pre-date the product.
PROJECT_FIRST_YEAR = 2026

# Pools that tell *product-history narrative* (development stories):
# their items must carry a grounding citation (see :func:`check_item`)
# and their ``year`` field must be post first-release. The other sources
# are already grounded in the manual, the CHANGELOG, or verbatim video
# transcripts; extend this set if a new source invents narratives.
PRODUCT_HISTORY_SOURCES = frozenset({'behind_the_code'})

# Phrases that — in a post about this product — claim RaspiMIDIHub is or
# ships a native mobile/desktop app. The product is a web app: the manual
# says "a touch-first web UI from any phone; no desktop app", and the
# closest thing to an "app" is the PWA "Install App" button, which is the
# OS "Add to Home Screen" flow. The trailing lookahead keeps the accurate
# PWA wording ("an app-like experience") from matching.
_APP_CLAIM_PATTERNS = (
    r"\b(?:mobile|desktop|native)\s+app",
    r"\b(?:ios|android)\s+app",
    r"\bapp\s+store\b",
    r"\b(?:google\s+)?play\s+store\b",
    r"\b(?:our|the|its|an)\s+app\b(?![\w-])",
)


# Language guard (owner rule, 2026-12-28): every post is English. Function
# words from the languages that actually leaked (DE/PT/ES/FR) plus a few
# unmistakable content words — none is a valid English word in our domain.
# URLs are excluded (every post links one, and ".com" would read as the
# Portuguese "com"). A verbatim quote from a foreign source is legitimate
# grounding and stays low-density; a post that is SUBSTANTIALLY non-English
# leaked the source language (the 2026-12-28 Portuguese gpupo.com thank-you).
_NON_ENGLISH_MARKERS = frozenset((
    'und', 'nicht', 'ist', 'sind', 'für', 'mit', 'auf', 'sich', 'auch',
    'wird', 'aber', 'sehr', 'den', 'der', 'das', 'ein', 'eine', 'über',
    'nach', 'bei', 'vom', 'zur', 'noch', 'schon', 'nur',                # DE
    'que', 'não', 'uma', 'muito', 'também', 'você', 'para', 'com',
    'dos', 'das', 'pelo', 'esse', 'tudo', 'demais', 'de', 'os',        # PT
    'una', 'muy', 'con', 'los', 'las',                                 # ES
    'une', 'des', 'les', 'vous', 'être',                               # FR
))
_NON_ENGLISH_DENSITY_MIN = 0.10
_NON_ENGLISH_DISTINCT_MIN = 3


def _non_english_density(text: str):
    """(fraction of words that are non-English markers, the distinct set)."""
    text = re.sub(r'https?://\S+', ' ', text)
    toks = [t.casefold() for t in re.findall(r'[A-Za-zÀ-ÿ]+', text)]
    if not toks:
        return 0.0, frozenset()
    hits = [t for t in toks if t in _NON_ENGLISH_MARKERS]
    return len(hits) / len(toks), frozenset(hits)


def check_text(text: str) -> list:
    """Check a rendered post's text against known product facts.

    Returns a list of human-readable violations; empty means pass.
    Called on every candidate post in ``run_source`` before publish.
    """
    violations = []
    low = text.casefold()
    for pattern in _APP_CLAIM_PATTERNS:
        m = re.search(pattern, low)
        if m:
            violations.append(
                f"claims a native app ({m.group(0)!r}) — RaspiMIDIHub is a "
                "web app: touch-first web UI, PWA 'Add to Home Screen' only")
            break
    frac, marks = _non_english_density(text)
    if (len(marks) >= _NON_ENGLISH_DISTINCT_MIN
            and frac >= _NON_ENGLISH_DENSITY_MIN):
        violations.append(
            f'post is not English ({frac:.0%} of words are non-English '
            f'function words, e.g. {sorted(marks)[:5]}) — every post must '
            'be English; keep verbatim source quotes short')
    return violations


def check_item(source_name: str, item: dict) -> list:
    """Check one curated pool item (commit time, repo available).

    For product-history sources: the ``year`` field must be
    post first-release, and the grounding citation must resolve to a
    real file that actually contains the cited section label.
    """
    if source_name not in PRODUCT_HISTORY_SOURCES:
        return []
    violations = []
    year = item.get('year')
    if year is not None:
        now = datetime.now().year
        if not (PROJECT_FIRST_YEAR <= year <= now):
            violations.append(
                f"year {year} — the project's first release is v1.0.0 "
                f"({PROJECT_FIRST_YEAR}); a story cannot pre-date the product")
    citation = str(item.get('source', '')).strip()
    if not citation or '§' not in citation:
        violations.append(
            "missing grounding citation — expected "
            "'<path from repo root> § <section label>'")
        return violations
    path, _, label = (part.strip() for part in citation.partition('§'))
    target = REPO_ROOT / path
    if not target.is_file():
        violations.append(f"citation path {path!r} not found in the repo")
        return violations
    content = target.read_text(encoding='utf-8', errors='replace').casefold()
    if label.casefold() not in content:
        violations.append(f"citation label {label!r} not found in {path}")
    return violations


def lint_pools(sources: dict) -> int:
    """Lint every source pool that exposes :meth:`Source.pool_items`.

    Returns the number of violations (0 = clean).
    """
    bad = 0
    for name, src in sources.items():
        pool = src.pool_items()
        if not pool:
            continue
        for item in pool:
            ref = item.get('id', '?')
            for violation in check_item(name, item):
                print(f"⛔ {name} #{ref}: {violation}")
                bad += 1
            text = str(item.get('text', ''))
            if text:
                for violation in check_text(text):
                    print(f"⛔ {name} #{ref}: {violation}")
                    bad += 1
    return bad


def main() -> int:
    from .__main__ import SOURCES
    bad = lint_pools(SOURCES)
    if bad:
        print(f"\ncontent lint: {bad} violation(s) — fix before committing.")
        return 1
    print("content lint: all pools clean.")
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Commit-time fact-lint tests (announce/content_lint.py).

Run from marketing/socialmedia2/ with the project venv:

    ./.venv/bin/python3 tests/test_content_lint.py    # plain, no deps
    ./.venv/bin/python3 -m pytest tests/ -q           # if pytest is available

The pool test is the regression guard for the "mobile app" incident:
the behind_the_code pool once claimed RaspiMIDIHub ships a mobile app —
the product is a web app (touch-first web UI, PWA install only). Every
product-history story must stay true to the manual and carry a citation
to the document it is grounded in; the citation must resolve.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from announce import content_lint
from announce.__main__ import SOURCES


def test_app_claim_is_caught():
    """The original offending story must be rejected."""
    bad = ("We almost skipped the mobile app, but the web interface wasn't "
           "working well on phones. The app solved so many usability issues.")
    assert content_lint.check_text(bad), "app claim not caught"


def test_web_ui_wording_passes():
    """Accurate product wording (incl. the PWA 'app-like experience') passes."""
    good = ("There is no app to download — the hub is a touch-first web UI, "
            "mobile-first. The PWA install button is just the OS Add to Home "
            "Screen flow, giving an app-like experience without browser chrome.")
    assert content_lint.check_text(good) == []


def test_all_registered_pools_are_clean():
    for name, src in SOURCES.items():
        pool = src.pool_items()
        if not pool:
            continue
        for item in pool:
            violations = content_lint.check_item(name, item)
            assert violations == [], f"{name} #{item.get('id')}: {violations}"
            text = str(item.get('text', ''))
            if text:
                assert content_lint.check_text(text) == [], \
                    f"{name} #{item.get('id')}: {content_lint.check_text(text)}"


def test_citation_must_resolve():
    good = {'id': 1, 'text': 'x', 'year': 2026,
            'source': 'AGENTS.md § Hard power cuts are normal'}
    assert content_lint.check_item('behind_the_code', good) == []
    assert content_lint.check_item('behind_the_code', {**good,
        'source': 'AGENTS.md § No such heading exists xyz'})
    assert content_lint.check_item('behind_the_code', {**good,
        'source': 'missing-file.md § x'})
    assert content_lint.check_item('behind_the_code', {**good, 'source': ''})
    assert content_lint.check_item('behind_the_code', {**good, 'source': 'AGENTS.md'})


def test_year_cannot_predate_project():
    citation = 'AGENTS.md § Hard power cuts are normal'
    assert content_lint.check_item('behind_the_code',
                                    {'id': 1, 'text': 'x', 'year': 2023,
                                     'source': citation})
    assert content_lint.check_item('behind_the_code',
                                    {'id': 1, 'text': 'x', 'year': 2026,
                                     'source': citation}) == []


def test_other_sources_are_not_citation_gated():
    """Only product-history sources need citations / post-2026 years
    (e.g. a MIDI joke set in 1983 is fine)."""
    assert content_lint.check_item('jokes', {'id': 1, 'text': 'x'}) == []


if __name__ == '__main__':
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                failed += 1
                print(f"FAIL {name}: {e}")
    sys.exit(1 if failed else 0)

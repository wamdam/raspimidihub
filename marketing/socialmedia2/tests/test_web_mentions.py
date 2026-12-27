"""Offline unit tests for the web_mentions source (no network, no LLM).

Run from marketing/socialmedia2/ with the project venv:

    ./.venv/bin/python3 tests/test_web_mentions.py    # plain, no deps
    ./.venv/bin/python3 -m pytest tests/ -q           # if pytest is available

Covers the parts that must not rot: DDG result parsing (incl. uddg redirect
hrefs), URL canonicalisation, own-domain exclusion, the df= freshness mapping,
the lenient LLM-verdict JSON parser, and the keyword fallback.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from announce.sources import web_mentions as wm


# --- a fixture mimicking the real DDG html endpoint markup ------------------

DDG_FIXTURE = """
<html><body><div class="results">
<div class="result web-result"><div class="result__body">
<h2 class="result__title"><a rel="nofollow" class="result__a"
href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.gpupo.com%2Fen%2Fgear%2Fraspberry-pi-3b-usb-midi-hub-synthesizers%2F&amp;rut=abc">
I turned a Raspberry Pi 3B+ into a USB <b>MIDI</b> hub</a></h2>
<a class="result__snippet" href="#">On December 12 I set up a Raspberry Pi
with <b>RaspiMIDIHub</b> — it works great!</a>
</div></div>
<div class="result web-result"><div class="result__body">
<a class="result__a" href="https://raspimidihub.com/manual/6/">Manual</a>
<a class="result__snippet" href="#">Our own docs.</a>
</div></div>
<div class="result web-result"><div class="result__body">
<a class="result__a" href="https://www.youtube.com/watch?v=xyz">Our channel</a>
<a class="result__snippet" href="#">Our video.</a>
</div></div>
<div class="result web-result"><div class="result__body">
<a class="result__a" href="https://example.com/blog/raspimidihub-review/?utm_source=news&amp;id=7">
A review</a>
<a class="result__snippet" href="#">Snippet text.</a>
</div></div>
</div></body></html>
"""


def test_parse_results_decodes_and_filters():
    results = wm.parse_results(DDG_FIXTURE)
    urls = [r['url'] for r in results]
    # own domains (site, youtube) are dropped at parse time
    assert not any('raspimidihub.com' in u for u in urls)
    assert not any('youtube.com' in u for u in urls)
    # uddg redirect decoded, www. stripped, trailing slash removed
    assert 'https://gpupo.com/en/gear/raspberry-pi-3b-usb-midi-hub-synthesizers' \
        in urls
    # utm_ params dropped, meaningful params kept, no trailing slash before ?
    assert 'https://example.com/blog/raspimidihub-review?id=7' in urls
    gpupo = next(r for r in results if 'gpupo.com' in r['url'])
    assert 'MIDI' in gpupo['title'] and '<b>' not in gpupo['title']
    assert 'RaspiMIDIHub' in gpupo['snippet']
    # dedupe key is stable and derived from the canonical url
    assert gpupo['key'] == wm._key(gpupo['url'])


def test_canonical_url():
    assert wm.canonical_url('HTTP://WWW.Example.com/Path/') == \
        'http://example.com/Path'
    assert wm.canonical_url('https://example.com/a?utm_medium=x&page=2') == \
        'https://example.com/a?page=2'
    assert wm.canonical_url('https://example.com') == 'https://example.com/'


def test_decode_ddg_href():
    assert wm.decode_ddg_href(
        '//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&rut=1') == \
        'https://example.com/a'
    assert wm.decode_ddg_href('https://example.com/b') == 'https://example.com/b'


def test_is_own_domain():
    assert wm._is_own_domain('https://raspimidihub.com/manual/')
    assert wm._is_own_domain('https://www.raspimidihub.com/')
    assert wm._is_own_domain('https://foo.raspimidihub.com/')
    assert wm._is_own_domain('https://youtube.com/watch?v=1')
    assert wm._is_own_domain('https://mastodon.social/@raspimidihub')
    assert wm._is_own_domain('https://github.com/wamdam/raspimidihub')
    # lookalike domains are NOT ours
    assert not wm._is_own_domain('https://raspimidihub.com.evil.net/')
    assert not wm._is_own_domain('https://github.com/other/raspimidihub')
    assert not wm._is_own_domain('https://gpupo.com/en/gear/x')


def test_df_param_mapping():
    from announce import config
    orig = config.WEB_MENTIONS_FRESHNESS
    try:
        for val, want in (('d', 'd'), ('w', 'w'), ('m', 'm'), ('y', 'y'),
                          ('', ''), ('bogus', ''), (None, '')):
            config.WEB_MENTIONS_FRESHNESS = val
            assert wm._df_param() == want
    finally:
        config.WEB_MENTIONS_FRESHNESS = orig


def test_parse_verdict_lenient():
    v = wm._parse_verdict('```json\n{"relevant": true, "positive": true, '
                          '"quote": "works great", "summary": "loves it"}\n```')
    assert v == {'relevant': True, 'positive': True,
                 'quote': 'works great', 'summary': 'loves it'}
    assert wm._parse_verdict('no json here') is None
    assert wm._parse_verdict(None) is None
    v2 = wm._parse_verdict('{"relevant": 1, "positive": 0}')
    assert v2['relevant'] is True and v2['positive'] is False


def test_heuristic_verdict():
    good = ("I set up RaspiMIDIHub on a Pi 3B+ and it works great. "
            "Excellent little hub, I recommend it to anyone with DIN gear.")
    v = wm.heuristic_verdict(good, 'My build')
    assert v['relevant'] and v['positive']
    assert v['quote']  # a sentence from the text

    bad = "RaspiMIDIHub is terrible and full of bugs. Avoid it."
    assert not wm.heuristic_verdict(bad, 'x')['positive']

    other = "Some other product is great."
    v = wm.heuristic_verdict(other, 'x')
    assert not v['relevant'] and not v['positive']

    neutral = "RaspiMIDIHub is a MIDI hub for Raspberry Pi."
    assert not wm.heuristic_verdict(neutral, 'x')['positive']


def test_html_to_text_and_date():
    html = ('<style>p{}</style><script>x=1</script>'
            '<meta property="article:published_time" content="2026-12-12">'
            '<p>Hello &amp; welcome</p>')
    assert wm.html_to_text(html) == 'Hello & welcome'
    assert wm.extract_published(html) == '2026-12-12'


def _run_all():
    fns = [v for k, v in sorted(globals().items())
           if k.startswith('test_') and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"✓ {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"✗ {fn.__name__}: {e}")
    print(f"{len(fns) - failed}/{len(fns)} passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(_run_all())
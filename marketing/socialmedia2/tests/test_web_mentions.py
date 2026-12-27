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
    v = wm._parse_verdict('```json\n{"relevant": true, "sentiment": "positive", '
                          '"quote": "works great", "summary": "loves it"}\n```')
    assert v == {'relevant': True, 'sentiment': 'positive',
                 'quote': 'works great', 'summary': 'loves it'}
    assert wm._parse_verdict('no json here') is None
    assert wm._parse_verdict(None) is None
    # legacy binary replies still parse: positive flag -> sentiment
    v2 = wm._parse_verdict('{"relevant": 1, "positive": 1}')
    assert v2['relevant'] is True and v2['sentiment'] == 'positive'
    v3 = wm._parse_verdict('{"relevant": 1, "positive": 0}')
    assert v3['sentiment'] == 'mixed'
    v4 = wm._parse_verdict('{"relevant": 1, "sentiment": "NEGATIVE"}')
    assert v4['sentiment'] == 'negative'


def test_heuristic_verdict():
    good = ("I set up RaspiMIDIHub on a Pi 3B+ and it works great. "
            "Excellent little hub, I recommend it to anyone with DIN gear.")
    v = wm.heuristic_verdict(good, 'My build')
    assert v['relevant'] and v['sentiment'] == 'positive'
    assert v['quote']  # a sentence from the text

    bad = "RaspiMIDIHub is terrible and full of bugs. Avoid it."
    assert wm.heuristic_verdict(bad, 'x')['sentiment'] == 'negative'

    other = "Some other product is great."
    v = wm.heuristic_verdict(other, 'x')
    assert not v['relevant']

    neutral = "RaspiMIDIHub is a MIDI hub for Raspberry Pi."
    assert wm.heuristic_verdict(neutral, 'x')['sentiment'] == 'mixed'


class _StubLLM:
    """LLM stub returning one fixed verdict payload for every call."""

    def __init__(self, payload):
        self.payload = payload

    def generate(self, system, user, **kwargs):
        return self.payload


class _StubState:
    def __init__(self):
        self.data = {}

    def src(self, name):
        return self.data.setdefault(name, {})


def _cand(url):
    return {'url': url, 'title': 'RaspiMIDIHub problems?', 'key': wm._key(url),
            'snippet': ''}


_NEG_VERDICT = ('{"relevant": true, "sentiment": "negative", '
                '"quote": "notes get dropped", "summary": "reports dropped '
                'notes"}')


def test_engagement_routing_and_cap():
    """Critical/mixed mentions route to the engagement path, capped."""
    src = wm.WebMentionsSource()
    orig_search, orig_fetch = wm.search_all, wm._fetch_page
    try:
        wm.search_all = lambda: [_cand('https://a.example/x'),
                                 _cand('https://b.example/y')]
        wm._fetch_page = lambda url: (
            '<html>raspimidihub drops notes sometimes</html>', None)
        out = src.find_new(_StubState(), _StubLLM(_NEG_VERDICT))
        assert len(out) == 1, out  # MAX_ENGAGEMENT = 1
        post = src.render(out[0], _StubLLM(
            'We hear you — some users report the same. Tell us your '
            'experience and open an issue so we can look into it. 🛠'))
        body = post.text.split('\n\nhttps://')[0]
        assert body.endswith(('.', '!', '?', '🛠')), body[-40:]
        assert 'https://a.example/x' in post.text      # discussion link
        assert 'https://github.com/wamdam/raspimidihub/issues' in post.text
        assert len(post.text) + len('#mentions') <= 500, len(post.text)
    finally:
        wm.search_all, wm._fetch_page = orig_search, orig_fetch


def test_heuristic_never_engages():
    """Keyword-only verdicts are too blunt to answer criticism: no posts,
    the mention is remembered as seen."""
    src = wm.WebMentionsSource()
    orig_search, orig_fetch = wm.search_all, wm._fetch_page
    try:
        wm.search_all = lambda: [_cand('https://c.example/z')]
        wm._fetch_page = lambda url: (
            '<html>raspimidihub is broken and terrible</html>', None)
        st = _StubState()
        out = src.find_new(st, None)
        assert out == []
        assert st.data['web_mentions']['seen'], 'judged mention not remembered'
    finally:
        wm.search_all, wm._fetch_page = orig_search, orig_fetch


def test_positive_path_unchanged():
    """Positive mentions still post the thank-you, not an engagement post."""
    src = wm.WebMentionsSource()
    orig_search, orig_fetch = wm.search_all, wm._fetch_page
    try:
        wm.search_all = lambda: [_cand('https://d.example/w')]
        wm._fetch_page = lambda url: ('<html>raspimidihub works great</html>',
                                      None)
        out = src.find_new(_StubState(), _StubLLM(
            '{"relevant": true, "sentiment": "positive", '
            '"quote": "works great", "summary": "loves it"}'))
        assert len(out) == 1
        post = src.render(out[0], _StubLLM('Thanks for the kind words!'))
        assert post.text.startswith('💬 ')
        assert 'github.com/wamdam/raspimidihub/issues' not in post.text
    finally:
        wm.search_all, wm._fetch_page = orig_search, orig_fetch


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
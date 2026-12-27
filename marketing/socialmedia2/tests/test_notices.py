"""Offline tests for the notices source (user-provided information pool).

Covers: pool loading (missing/malformed/graceful skips), find_new filtering
(announced, in-batch dupes, per-run cap, file order), dedupe-key stability
(hash the slug, not the text), and rendering (LLM-off fallback, url
append, image attach + unresolvable-image graceful skip).

Plain script runner (no pytest needed); also pytest-compatible.
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from announce import config  # noqa: E402
from announce.sources.notices import (  # noqa: E402
    NoticesSource, _key, _load_pool,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
TEST_SHOT = 'docs/screenshots/01-routing.png'  # a real, committed screenshot


class _StubState:
    def __init__(self, announced=()):
        self.announced = set(announced)

    def is_announced(self, source, key):
        return key in self.announced


class _NoLlm:
    """Mimics a disabled LLMClient: generate() returns None."""

    def generate(self, *args, **kwargs):
        return None


def _pool_file(tmpdir, items):
    p = Path(tmpdir) / 'notices.json'
    p.write_text(json.dumps({'notices': items}))
    return p


ITEM = {'key': 'press-gpupo', 'added': '2026-12-27',
        'text': 'Gilmar Pupo documented a Raspberry Pi 3B+ USB MIDI hub '
                'build with RaspiMIDIHub and called it reliable.'}


def test_load_pool_missing_and_malformed():
    original = config.NOTICES_FILE
    try:
        with tempfile.TemporaryDirectory() as tmp:
            config.NOTICES_FILE = str(Path(tmp) / 'nope.json')
            assert _load_pool() == []
            bad = Path(tmp) / 'bad.json'
            bad.write_text('{not json')
            config.NOTICES_FILE = str(bad)
            assert _load_pool() == []  # malformed -> [] with a warning
    finally:
        config.NOTICES_FILE = original


def test_load_pool_skips_malformed_entries():
    original = config.NOTICES_FILE
    try:
        with tempfile.TemporaryDirectory() as tmp:
            p = _pool_file(tmp, [ITEM, {'key': 'no-text'}, 'junk',
                                 {'text': 'no-key'}])
            config.NOTICES_FILE = str(p)
            pool = _load_pool()
            assert pool == [ITEM]  # only the well-formed entry survives
    finally:
        config.NOTICES_FILE = original


def test_find_new_filters_and_caps():
    original_file, original_max = config.NOTICES_FILE, config.NOTICES_MAX_PER_RUN
    try:
        with tempfile.TemporaryDirectory() as tmp:
            items = [dict(ITEM, key=f'n{i}') for i in range(5)]
            config.NOTICES_FILE = str(_pool_file(tmp, items))
            config.NOTICES_MAX_PER_RUN = 2
            src = NoticesSource()
            # All five pending -> cap of 2, file order preserved.
            out = src.find_new(_StubState())
            assert [i['key'] for i in out] == ['n0', 'n1']
            # Announced ones are filtered out.
            out = src.find_new(_StubState(announced={_key('n0'), _key('n1')}))
            assert [i['key'] for i in out] == ['n2', 'n3']
    finally:
        config.NOTICES_FILE, config.NOTICES_MAX_PER_RUN = original_file, original_max


def test_find_new_dedupes_identical_slugs_in_batch():
    original = config.NOTICES_FILE
    try:
        with tempfile.TemporaryDirectory() as tmp:
            config.NOTICES_FILE = str(
                _pool_file(tmp, [ITEM, dict(ITEM, text='reworded')]))
            out = NoticesSource().find_new(_StubState())
            assert len(out) == 1  # same slug -> one item, not two
    finally:
        config.NOTICES_FILE = original


def test_dedupe_key_is_stable_and_text_independent():
    a = dict(ITEM, text='first wording')
    b = dict(ITEM, text='completely different wording')
    assert _key(a['key']) == _key(b['key'])
    assert _key('x') != _key('y')
    assert len(_key('x')) == 12


def test_render_llm_off_fallback_and_url():
    item = dict(ITEM, url='https://gpupo.com/en/gear/example')
    post = NoticesSource().render(item, _NoLlm())
    assert 'Gilmar Pupo' in post.text          # grounded in the material
    assert post.text.rstrip().endswith('https://gpupo.com/en/gear/example')
    assert post.dedupe_key == _key(ITEM['key'])
    assert post.source == 'notices'
    assert post.media_bytes is None


def test_render_attaches_resolvable_image():
    if not (REPO_ROOT / TEST_SHOT).exists():
        print('  (skip: test screenshot not present)')
        return
    item = dict(ITEM, image=TEST_SHOT)
    post = NoticesSource().render(item, _NoLlm())
    assert post.media_bytes and len(post.media_bytes) > 0
    assert post.media_mime == 'image/png'
    assert post.media_desc


def test_render_unresolvable_image_is_graceful():
    item = dict(ITEM, image='docs/screenshots/does-not-exist-xyz.png')
    post = NoticesSource().render(item, _NoLlm())
    assert post.media_bytes is None  # posted without the image, no crash


def test_latest_returns_pool_head_with_keys():
    original = config.NOTICES_FILE
    try:
        with tempfile.TemporaryDirectory() as tmp:
            config.NOTICES_FILE = str(
                _pool_file(tmp, [dict(ITEM, key='a'), dict(ITEM, key='b')]))
            out = NoticesSource().latest()
            assert [i['key'] for i in out] == ['a', 'b']
            assert all(i['dedupe'] == _key(i['key']) for i in out)
    finally:
        config.NOTICES_FILE = original


def _run_all():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith('test_') and callable(v)]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"✓ {t.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"✗ {t.__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(_run_all())
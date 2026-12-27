"""Offline tests for the content-layer branch guard.

Product content (CHANGELOG/manual/screenshots) must be sourced from the
``CONTENT_REF`` branch (default ``main``), never from a feature-branch
working tree — the dispatch timer runs from whatever is checked out, and
feature branches carry unreleased work.

The reproduction test builds a throwaway repo whose ``main`` holds released
content and whose ``feat`` branch adds an unreleased CHANGELOG section, a
manual chapter and a different image blob, leaves ``feat`` checked out, and
asserts the announcer still reads main's content. Against the pre-fix code
(it read the working tree unconditionally) the reproduction fails with the
bug's signature — ``LEAK: ...`` — and passes against the fix.

Plain script runner (no pytest needed); also pytest-compatible.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from announce import config, content  # noqa: E402

_GIT_ENV = {
    **os.environ,
    'GIT_AUTHOR_NAME': 'test', 'GIT_AUTHOR_EMAIL': 'test@localhost',
    'GIT_COMMITTER_NAME': 'test', 'GIT_COMMITTER_EMAIL': 'test@localhost',
}


def _git(root, *args):
    subprocess.run(('git', '-C', str(root), *args), check=True,
                   capture_output=True, env=_GIT_ENV)


def _make_repo_with_feature_branch():
    """Repo whose ``main`` holds released content and whose ``feat`` branch
    adds unreleased work — with ``feat`` left checked out (the dangerous
    state the guard exists for)."""
    root = Path(tempfile.mkdtemp(prefix='rmhc-'))
    _git(root, 'init', '-b', 'main')
    (root / 'CHANGELOG.txt').write_text('RELEASED CHANGELOG v6.0.2')
    (root / 'Makefile').write_text('VERSION = 6.0.2')
    (root / 'docs' / 'manual').mkdir(parents=True)
    (root / 'docs' / 'manual' / 'a.md').write_text('chapter a')
    (root / 'docs' / 'manual' / 'b.md').write_text('chapter b')
    (root / 'docs' / 'screenshots').mkdir(parents=True)
    (root / 'docs' / 'screenshots' / 'shot.png').write_bytes(b'PNG-main')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-m', 'main')
    _git(root, 'checkout', '-b', 'feat')
    (root / 'CHANGELOG.txt').write_text('UNRELEASED feat-api work')
    (root / 'docs' / 'manual' / 'c.md').write_text('unreleased chapter c')
    (root / 'docs' / 'screenshots' / 'shot.png').write_bytes(b'PNG-feature')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-m', 'feat')
    return root


def _bind(root, on_ref):
    """Point content.py at ``root`` as if the checkout resolved to ``on_ref``
    (the state refresh_local_state() would compute for it).

    ``getattr`` for the old value so this also runs against pre-fix code
    (which has no ``_ON_REF``) — the reproduction must then fail with the
    leak signature, not an AttributeError.
    """
    old_root = content._LOCAL_ROOT
    old_on = getattr(content, '_ON_REF', None)
    content._LOCAL_ROOT = root
    content._ON_REF = on_ref
    return old_root, old_on


def test_off_branch_reads_main_not_worktree():
    """THE REPRODUCTION: off the ref, product content comes from main."""
    root = _make_repo_with_feature_branch()
    old = _bind(root, on_ref=False)  # checkout sits on `feat`
    try:
        assert content._ON_REF is False
        # Pre-fix code returns the working tree here (the leak signature).
        assert content.read_text('CHANGELOG.txt') == 'RELEASED CHANGELOG v6.0.2', \
            'LEAK: product content came from the feature-branch working tree'
        assert content.read_bytes('docs/screenshots/shot.png') == b'PNG-main'
        assert content.read_text('Makefile') == 'VERSION = 6.0.2'
        # feat-only files stay invisible: fail-closed, no worktree fallback.
        assert content.read_text('docs/manual/c.md') is None
        assert content.read_bytes('docs/manual/c.md') is None
        assert content.list_manual_files() == [
            'docs/manual/a.md', 'docs/manual/b.md']
        assert content.list_screenshots() == ['docs/screenshots/shot.png']
    finally:
        content._LOCAL_ROOT, content._ON_REF = old
        shutil.rmtree(root, ignore_errors=True)


def test_on_branch_reads_worktree_including_drafts():
    """On the ref, the working tree wins — uncommitted draft edits visible
    (that is what makes local preview on main work)."""
    root = _make_repo_with_feature_branch()
    _git(root, 'checkout', 'main')
    old = _bind(root, on_ref=True)
    try:
        assert content.read_text('CHANGELOG.txt') == 'RELEASED CHANGELOG v6.0.2'
        (root / 'CHANGELOG.txt').write_text('DRAFT uncommitted edit')
        assert content.read_text('CHANGELOG.txt') == 'DRAFT uncommitted edit', \
            'on-ref reads must see uncommitted draft edits'
        assert content.list_manual_files() == [
            'docs/manual/a.md', 'docs/manual/b.md']
    finally:
        content._LOCAL_ROOT, content._ON_REF = old
        shutil.rmtree(root, ignore_errors=True)


def test_refresh_local_state_computes_mode():
    """The mode resolution itself: off-ref -> git mode, on-ref -> worktree
    mode, missing ref -> fail-closed."""
    root = _make_repo_with_feature_branch()
    old_root, old_ref = content._LOCAL_ROOT, config.CONTENT_REF
    try:
        content._LOCAL_ROOT = root
        content.refresh_local_state()
        assert content._BRANCH == 'feat'
        assert content._REF_OK is True
        assert content._ON_REF is False
        assert 'local-git:' in content.source_label()

        _git(root, 'checkout', 'main')
        content.refresh_local_state()
        assert content._BRANCH == 'main'
        assert content._ON_REF is True
        assert content.source_label() == f'local:{root}'

        config.CONTENT_REF = 'no-such-ref'
        content.refresh_local_state()
        assert content._REF_OK is False
        assert content._ON_REF is False
        assert content.read_text('CHANGELOG.txt') is None, \
            'a missing ref must fail closed, not fall back to the worktree'
    finally:
        content._LOCAL_ROOT, config.CONTENT_REF = old_root, old_ref
        content.refresh_local_state()
        shutil.rmtree(root, ignore_errors=True)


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
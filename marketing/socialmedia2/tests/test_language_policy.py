"""Language policy: every post is English (owner rule, 2026-12-28).

Two guards, both tested here:

1. ``llm_or_template`` appends an English directive to every system prompt —
   the single chokepoint all source rendering goes through. Reproduction of
   the 2026-12-28 leak: a Portuguese gpupo.com article made the LLM render
   the thank-you post in Portuguese because no prompt said otherwise.
2. ``content_lint.check_text`` rejects a post that is substantially
   non-English (the leak's actual text is the fixture), while an English
   post carrying a short verbatim non-English quote still passes (quotes
   from foreign sources are legitimate grounding).
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from announce import content_lint, text


class _CapturingLLM:
    def __init__(self):
        self.systems = []

    def generate(self, system, user, **kwargs):
        self.systems.append(system)
        return 'ok'


def test_llm_or_template_appends_english_directive():
    llm = _CapturingLLM()
    text.llm_or_template(llm, 'You write jokes.', 'user', fallback='fb')
    assert llm.systems, 'llm.generate was not called'
    assert 'English' in llm.systems[0], (
        f'system prompt carries no English directive: {llm.systems[0]!r}')


# The actual post that shipped in Portuguese on 2026-12-28 (web_mentions
# thank-you for the PT-BR version of a gpupo.com build write-up).
_PT_POST = ('💬 Que demais ler esse relato! Alguém montou um hub MIDI com um '
            'Pi 3B+ e documentou cada passo — incluindo a troca de '
            'componentes durante os testes — e tudo funcionou de primeira. '
            'Dá uma olhada no artigo, vale muito a pena! 🎹')


def test_lint_rejects_non_english_post():
    v = content_lint.check_text(_PT_POST)
    assert v, 'a fully non-English post passed check_text (2026-12-28 leak)'
    assert any('nglish' in x for x in v), v
    de = ('💬 Vielen Dank für den tollen Bericht über den MIDI-Hub — sehr '
          'schön! https://example.org/de/x')
    assert content_lint.check_text(de), 'a German post passed check_text'


def test_lint_allows_english_post_with_short_foreign_quote():
    post = ('💬 A lovely build write-up — "tudo funcionou de primeira" — '
            'with a full routing-matrix walkthrough. '
            'https://gpupo.com/equipamento-musical/raspberry-pi-3b-hub'
            '#mentions')
    assert content_lint.check_text(post) == [], content_lint.check_text(post)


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
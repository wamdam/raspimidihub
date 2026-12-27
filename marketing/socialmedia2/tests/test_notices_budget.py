"""Regression tests: notices posts must not end mid-list.

Bug (seen live 2026-12-27): the link budget reserved `280 - len(url) - 2`
for the body, but the render prompt never told the LLM that budget and
`clean()` then word-cut an overrunning body at the budget. With a long
user URL (111 chars → budget 167) and a body whose first sentence end
falls past the budget, the posted post ended mid-enumeration
("...play surfaces, Bluetooth") with no sentence terminator.

Desired behaviour:
- the render prompt states the exact body budget, so the LLM writes to fit;
- if the body still overruns, complete sentences are kept up to Mastodon's
  real 500-char hard cap (body + link + tag), not word-cut at the 280 target.

Plain script runner (no pytest needed); also pytest-compatible.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from announce.sources.notices import NoticesSource, _key  # noqa: E402

# A long user-provided URL, as in the live Loopy Pro notice (111 chars).
LONG_URL = ('https://forum.loopypro.com/discussion/68643/'
            'opensource-midi-hub-for-raspberry-pi-arp-euclidean-tracker-and-more')
assert len(LONG_URL) == 111, len(LONG_URL)

# One em-dash clause, sentence terminator only at the very end (~196 chars,
# past the 167-char budget the long URL leaves).
OVERRUN_BODY = ('Our YouTube tutorials are getting a warm welcome in the Loopy '
                'Pro community — a full walkthrough of the routing matrix, '
                'filters, plugins, play surfaces, Bluetooth MIDI and '
                'spectator-mirror streaming.')


class _OverrunLlm:
    """LLM that overruns the reserved budget and records the prompt."""

    def __init__(self, body):
        self.body = body
        self.last_user = ''

    def generate(self, system, user, **kwargs):
        self.last_user = user
        return self.body


def _render(llm):
    src = NoticesSource()
    item = {'key': 'k', 'text': 'raw facts', 'url': LONG_URL,
            'dedupe': _key('k')}
    return src.render(item, llm)


def test_body_keeps_complete_sentence_not_mid_list():
    post = _render(_OverrunLlm(OVERRUN_BODY))
    body = post.text.rsplit('\n\n', 1)[0]
    # Bug signature: dangling word cut, no sentence terminator.
    assert body.endswith(('.', '!', '?')), (
        f'body cut mid-list, no terminator: ...{body[-45:]!r}')
    assert body == OVERRUN_BODY, body


def test_post_stays_under_mastodon_hard_cap():
    post = _render(_OverrunLlm(OVERRUN_BODY))
    assert len(post.text) + len('#notice') <= 500, len(post.text)


def test_prompt_states_the_body_budget():
    llm = _OverrunLlm(OVERRUN_BODY)
    _render(llm)
    budget = max(120, 280 - len(LONG_URL) - 2)
    assert str(budget) in llm.last_user, llm.last_user[-120:]


def _run_all():
    for fn in (test_body_keeps_complete_sentence_not_mid_list,
               test_post_stays_under_mastodon_hard_cap,
               test_prompt_states_the_body_budget):
        fn()
        print(f'ok  {fn.__name__}')
    print('test_notices_budget: all passed')


if __name__ == '__main__':
    _run_all()
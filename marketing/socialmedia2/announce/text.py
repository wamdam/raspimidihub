"""Shared text helpers: markdown stripping, length trimming, LLM-or-template."""
import re

MASTODON_LIMIT = 500

# Owner rule (2026-12-28): every post is English, whatever language the
# source material is in. Appended to every system prompt at the single
# chokepoint all source rendering goes through — a Portuguese gpupo.com
# article once made the LLM render the thank-you post in Portuguese.
_LANGUAGE_RULE = (
    " Always write the post in English, whatever language the source "
    "material is in. If the source was in another language you may add a "
    "short note about it (e.g. \"(originally in Portuguese)\"); a verbatim "
    "quote from the source may stay in its original language."
)


def clean(text: str, max_len: int = 400) -> str:
    """Strip markdown, collapse whitespace, trim to a sentence/word boundary."""
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)  # bold
    text = re.sub(r'\*(.+?)\*', r'\1', text)      # italic
    text = re.sub(r'`(.+?)`', r'\1', text)        # code
    text = ' '.join(text.split())
    if len(text) <= max_len:
        return text
    cut = text[:max_len]
    for punct in ('. ', '! ', '? '):
        idx = cut.rfind(punct)
        if idx > 60:
            return cut[:idx + 1]
    return cut.rsplit(' ', 1)[0]


def append_link(text: str, url: str) -> str:
    return f"{text}\n\n{url}"


def llm_or_template(llm, system: str, user: str, *, fallback: str,
                    max_len: int = 400, temperature: float = 0.7) -> str:
    """Generate via the LLM; fall back to a deterministic template on failure."""
    out = llm.generate(system + _LANGUAGE_RULE, user, temperature=temperature)
    return clean(out if out else fallback, max_len)

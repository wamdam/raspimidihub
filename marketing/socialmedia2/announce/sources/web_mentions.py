"""Web-mentions source — third-party articles/blogs/reviews about RaspiMIDIHub.

Searches DuckDuckGo for the configured queries, drops everything from our own
domains (site/docs, YouTube channel, Mastodon, our GitHub), fetches the
remaining candidate pages, and asks the LLM whether each page is a GENUINE,
POSITIVE third-party write-up about RaspiMIDIHub. Positives become a short
thank-you with a quote and its link; critical/mixed mentions (LLM-judged
only) become a constructive engagement post: acknowledge, invite the
community's experience, point at the GitHub issue tracker.

DuckDuckGo notes (learned the hard way, 2026-12):
- DDG's bot detection **fingerprints the TLS stack**: python-requests and
  urllib answer with the anomaly challenge (HTTP 202, "select all squares
  containing a duck") from server IPs even with perfect browser headers,
  while **curl passes** (verified: curl 200 + requests 202 in the same
  minute). Searches therefore go through curl (_post_form), with a requests
  fallback when curl is missing.
- A burst of requests additionally flags the IP for a cooldown window (even
  for curl) — hence the challenge back-off in find_new. Never probe DDG in
  a loop while testing; that is what flags the IP.
- The HTML endpoint is POSTed (the GET form is challenged more readily).
- ``df=d|w|m|y`` is a real server-side date filter (verified: df=d narrowed
  the same query from 10 results to 1).
- Result URLs are sometimes wrapped in a ``//duckduckgo.com/l/?uddg=…``
  redirect — decode it before canonicalising.

Pipeline per tick (source interval ≈ 6h → ~4 searches/day):
  1. search (cached 2h per query) → canonicalise, dedupe, drop own domains
  2. drop URLs already announced or already judged ('seen' state list)
  3. fetch up to MAX_NEW candidate pages (cached 7d), extract readable text
  4. LLM verdict {relevant, sentiment: positive|mixed|negative, quote,
     summary}; keyword heuristic when the LLM is off/unavailable
  5. return up to MAX_POSTS positive items AND up to MAX_ENGAGEMENT
     engagement items (mixed/negative, LLM-judged only); render() writes
     the thank-you or the engagement post

State: the dedupe key is the sha1 of the canonical URL (hash the SOURCE —
the article URL — never the LLM's wording). Judged-and-rejected URLs go into
a per-source ``seen`` list so they are never re-analysed; URLs whose page
fetch failed are NOT marked seen and retry next tick.
"""
import hashlib
import html as html_mod
import json
import re
import shutil
import subprocess
import time
import urllib.parse
from pathlib import Path

import requests

from .. import config
from ..post import Post
from ..text import append_link, clean, llm_or_template
from .base import Source

_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
_HEADERS = {
    'User-Agent': _UA,
    'Accept': ('text/html,application/xhtml+xml,application/xml;q=0.9,'
               '*/*;q=0.8'),
    'Accept-Language': 'en-US,en;q=0.9',
}

_SEARCH_URL = 'https://html.duckduckgo.com/html/'
_LITE_URL = 'https://lite.duckduckgo.com/lite/'
_RETRIES = 3
_RETRY_DELAY = 10.0  # seconds; scaled by attempt (10/20/30s)

# Caches live under STATE_DIR (re-downloadable, never committed).
_CACHE_DIR = Path(config.STATE_DIR) / 'web_mentions_cache'
_PAGE_CACHE_DIR = Path(config.STATE_DIR) / 'web_mentions_pages'
_SEARCH_CACHE_SECONDS = 2 * 3600
_PAGE_CACHE_SECONDS = 7 * 24 * 3600

# Pages we never post: obvious binaries, and anything the LLM rejects.
_SKIP_EXT = ('.pdf', '.zip', '.gz', '.mp4', '.mp3', '.jpg', '.png', '.exe',
             '.deb', '.iso', '.img')

_CLASSIFY_SYSTEM = (
    "You are a careful editor screening web pages for RaspiMIDIHub, an "
    "open-source Raspberry Pi USB MIDI hub (web UI, 5-pin DIN/TRS/USB MIDI, "
    "for hardware synthesists). You are shown one page. Decide:\n"
    "1. relevant — is this page genuinely ABOUT RaspiMIDIHub itself? Not a "
    "different product that happens to share a name, not a generic MIDI-hub "
    "listicle that merely mentions it in passing, not our own website/docs/"
    "YouTube/Mastodon/GitHub.\n"
    "2. sentiment — one of \"positive\" (praise, recommendation, a build "
    "write-up that worked well), \"mixed\" (some praise and some "
    "criticism), or \"negative\" (criticism or reported problems).\n"
    "Answer with ONLY a JSON object, no other text:\n"
    '{"relevant": true, "sentiment": "positive", '
    '"quote": "one short verbatim quote (max 200 chars) showing the '
    'author\'s opinion", '
    '"summary": "one sentence: what the author says about RaspiMIDIHub"}'
)

_RENDER_SYSTEM = (
    "You write short, warm Mastodon posts for RaspiMIDIHub, an open-source "
    "Raspberry Pi USB MIDI hub. Someone wrote a third-party article about it "
    "and you want to thank them and point others to it. 1-2 sentences, "
    "friendly and concrete, at most one emoji, NO hashtags, under 350 "
    "characters. Do not include any URL."
)

_ENGAGE_SYSTEM = (
    "You write short, constructive Mastodon posts for RaspiMIDIHub, an "
    "open-source Raspberry Pi USB MIDI hub. Someone published critical or "
    "mixed feedback about it. Acknowledge it warmly, invite the community's "
    "own experience, and invite people to open an issue at the project's "
    "GitHub tracker so the problem can be worked on (the links are appended "
    "for you — do not include URLs yourself). 1-2 sentences, non-defensive, "
    "at most one emoji, no hashtags. Do not repeat the complaint as verified "
    "fact ('some users report…' is fine); never name the author; never claim "
    "a fix, version or workaround the repo does not document."
)
_ISSUE_URL = 'https://github.com/wamdam/raspimidihub/issues'

# Heuristic fallback markers (only used when the LLM is off or unreachable).
_POSITIVE_MARKERS = (
    'great', 'love', 'loved', 'awesome', 'excellent', 'recommend', 'nice',
    'cool', 'impressive', 'perfect', 'best', 'happy', 'solved', 'works '
    'great', 'fantastic', 'brilliant', 'genius', 'useful', 'handy', 'smooth',
    'solid', 'reliable', 'exactly what', 'thank', 'beautiful', 'clever',
)
_NEGATIVE_MARKERS = (
    'terrible', 'awful', 'hate', 'worst', 'broken', 'useless', 'disappoint',
    'refund', 'crash', 'bug', 'fail', 'problem', 'issue', 'annoying', 'waste',
    'avoid', "don't buy", 'never again', 'flaky', 'unreliable', 'letdown',
)


def _key(url: str) -> str:
    """Dedupe key: sha1 of the canonical URL (hash the source, not output)."""
    return hashlib.sha1(url.encode()).hexdigest()[:12]


class SearchChallenge(RuntimeError):
    """DDG answered with its bot challenge (HTTP 202 / anomaly page). The IP
    is temporarily flagged — back off instead of retrying into the flag."""


def canonical_url(url: str) -> str:
    """Normalise a result URL: lowercase host, no www., no trailing slash,
    drop utm_* tracking params. Keeps meaningful query params."""
    p = urllib.parse.urlsplit(url.strip())
    scheme = (p.scheme or 'https').lower()
    host = p.netloc.lower()
    if host.startswith('www.'):
        host = host[4:]
    path = p.path.rstrip('/') or '/'
    qs = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
          if not k.lower().startswith('utm_')]
    query = urllib.parse.urlencode(qs)
    return urllib.parse.urlunsplit((scheme, host, path, query, ''))


def decode_ddg_href(href: str) -> str:
    """DuckDuckGo result hrefs are sometimes //duckduckgo.com/l/?uddg=<url>
    redirects — unwrap them. Direct URLs pass through unchanged."""
    href = href.strip()
    if href.startswith('//'):
        href = 'https:' + href
    p = urllib.parse.urlsplit(href)
    if p.netloc.endswith('duckduckgo.com') and p.path.startswith('/l/'):
        qs = urllib.parse.parse_qs(p.query)
        if qs.get('uddg'):
            return qs['uddg'][0]
    return href


def _is_own_domain(url: str) -> bool:
    """True for our own domains/paths (site, YouTube, Mastodon, GitHub org).
    Entries with a path (e.g. github.com/wamdam) match a path prefix too."""
    p = urllib.parse.urlsplit(url)
    host = p.netloc.lower()
    if host.startswith('www.'):
        host = host[4:]
    for d in config.WEB_MENTIONS_EXCLUDE_DOMAINS:
        d = d.lower()
        if '/' in d:
            dom, _, prefix = d.partition('/')
            if host == dom and p.path.startswith('/' + prefix.strip('/')):
                return True
        elif host == d or host.endswith('.' + d):
            return True
    return False


def _df_param() -> str:
    """Map SOCIAL_WEB_MENTIONS_FRESHNESS to DDG's df= values."""
    f = (config.WEB_MENTIONS_FRESHNESS or '').lower()
    return f if f in ('d', 'w', 'm', 'y') else ''


def _post_form(url: str, data: dict, timeout: int = 25):
    """POST a urlencoded form → (status_code, body).

    Uses **curl** when available: DDG's bot detection fingerprints the TLS
    stack — python-requests/urllib answer with the anomaly challenge
    (HTTP 202) from server IPs even with perfect browser headers, while curl
    passes (verified 2026-12-27: curl 200 and requests 202 in the same
    minute). Falls back to requests when curl is missing."""
    curl = shutil.which('curl')
    if curl is None:
        r = requests.post(url, data=data, headers=_HEADERS, timeout=timeout)
        return r.status_code, r.text or ''
    cmd = [curl, '-sS', '--max-time', str(timeout), '-A', _UA,
           '-H', 'Accept: text/html,application/xhtml+xml,application/'
                'xml;q=0.9,*/*;q=0.8',
           '-H', 'Accept-Language: en-US,en;q=0.9',
           '-w', '\\n%{http_code}']
    for k, v in data.items():
        cmd += ['--data-urlencode', f'{k}={v}']
    cmd.append(url)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=timeout + 10)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f'curl timed out after {timeout}s') from None
    body, _, code = p.stdout.rpartition('\n')
    try:
        status = int(code.strip())
    except ValueError:
        status = 0
    if status == 0 and not body:
        raise RuntimeError(f'curl failed: {p.stderr.strip()[:200]}')
    return status, body


def _fetch_search_html(query: str, df: str) -> str:
    """POST the DDG HTML endpoint (via curl — see _post_form). GET gets
    anomaly-challenged from server IPs. Retries transient blips and falls
    back to the lite endpoint. Raises SearchChallenge when DDG answers with
    its bot challenge (the IP is flagged — back off, don't hammer)."""
    last_err = None
    challenged = False
    for url, form in ((_SEARCH_URL, {'q': query, 'df': df}),
                      (_LITE_URL, {'q': query, 'df': df})):
        for attempt in range(1, _RETRIES + 1):
            try:
                status, body = _post_form(url, form)
                if status == 200 and 'anomaly' not in body[:3000]:
                    return body
                if status == 202 or 'anomaly' in body[:3000]:
                    challenged = True
                    last_err = f'HTTP {status} (anomaly challenge)'
                else:
                    last_err = f'HTTP {status}'
            except (requests.RequestException, RuntimeError) as e:
                last_err = f'{e.__class__.__name__}: {e}'
            if attempt < _RETRIES:
                time.sleep(_RETRY_DELAY * attempt)
    exc = SearchChallenge if challenged else RuntimeError
    raise exc(f'DuckDuckGo search failed for {query!r}: {last_err}')


_RESULT_BLOCK_RE = re.compile(
    r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
    r'.*?class="result__snippet"[^>]*>(.*?)</a>', re.S)
_LITE_ROW_RE = re.compile(
    r'class=[\'"]result-link[\'"][^>]*href=[\'"]([^\'"]+)[\'"][^>]*>(.*?)</a>'
    r'|href=[\'"]([^\'"]+)[\'"][^>]*class=[\'"]result-link[\'"][^>]*>(.*?)</a>',
    re.S)
_LITE_SNIPPET_RE = re.compile(r'class=[\'"]result-snippet[\'"]\s*>(.*?)</td>', re.S)


def _strip_tags(frag: str) -> str:
    text = html_mod.unescape(re.sub(r'<[^>]+>', '', frag))
    return ' '.join(text.split())


def parse_results(html: str) -> list:
    """Parse DDG html/lite results into [{url, title, snippet, key}].
    Own domains and non-http(s) URLs are dropped here (single place)."""
    out, seen = [], set()
    if 'result__a' in html:  # full HTML endpoint
        for m in _RESULT_BLOCK_RE.finditer(html):
            # hrefs carry HTML entities (&amp; between query params)
            href, title, snippet = (html_mod.unescape(m.group(1)),
                                    m.group(2), m.group(3))
            url = decode_ddg_href(href)
            if not url.startswith(('http://', 'https://')):
                continue
            url = canonical_url(url)
            if _is_own_domain(url) or url in seen:
                continue
            seen.add(url)
            out.append({'url': url, 'title': _strip_tags(title),
                        'snippet': _strip_tags(snippet), 'key': _key(url)})
    else:  # lite endpoint fallback
        snippets = [_strip_tags(s) for s in _LITE_SNIPPET_RE.findall(html)]
        rows = list(_LITE_ROW_RE.finditer(html))
        for i, m in enumerate(rows):
            href = html_mod.unescape(m.group(1) or m.group(3) or '')
            title = m.group(2) or m.group(4)
            url = decode_ddg_href(href)
            if not url.startswith(('http://', 'https://')):
                continue
            url = canonical_url(url)
            if _is_own_domain(url) or url in seen:
                continue
            seen.add(url)
            out.append({'url': url, 'title': _strip_tags(title),
                        'snippet': snippets[i] if i < len(snippets) else '',
                        'key': _key(url)})
    return out


def _search(query: str, df: str) -> list:
    """Cached per (query, freshness); 2h TTL keeps the tick polite."""
    ck = hashlib.sha1(f'{query}|{df}'.encode()).hexdigest()[:16]
    cfile = _CACHE_DIR / f'{ck}.json'
    if cfile.exists():
        try:
            d = json.loads(cfile.read_text())
            if time.time() - d.get('fetched', 0) < _SEARCH_CACHE_SECONDS:
                return d.get('results', [])
        except (OSError, ValueError):
            pass
    html = _fetch_search_html(query, df)
    results = parse_results(html)
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cfile.write_text(json.dumps({'fetched': time.time(),
                                     'results': results}))
    except OSError:
        pass  # cache is best-effort
    return results


def search_all() -> list:
    """Run every configured query, merge + dedupe by canonical URL."""
    df = _df_param()
    out, keys = [], set()
    for q in config.WEB_MENTIONS_QUERIES:
        try:
            results = _search(q, df)
        except RuntimeError as e:
            print(f"⚠️  web_mentions: {e}")
            if not out:
                raise  # nothing at all worked — let the tick retry this source
            continue
        for r in results:
            if r['key'] not in keys:
                keys.add(r['key'])
                out.append(r)
    return out


def html_to_text(html: str) -> str:
    """Crude readable-text extraction: drop script/style, strip tags,
    unescape entities, collapse whitespace."""
    html = re.sub(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>', ' ', html)
    text = html_mod.unescape(re.sub(r'<[^>]+>', ' ', html))
    return ' '.join(text.split())


_DATE_RES = (
    re.compile(r'property=["\']article:published_time["\'][^>]*'
               r'content=["\']([^"\']+)["\']', re.I),
    re.compile(r'content=["\']([^"\']+)["\'][^>]*'
               r'property=["\']article:published_time["\']', re.I),
    re.compile(r'<time[^>]+datetime=["\']([^"\']+)["\']', re.I),
)


def extract_published(html: str):
    """Best-effort publication date (ISO string) or None."""
    for rx in _DATE_RES:
        m = rx.search(html)
        if m:
            return m.group(1)[:10]
    return None


def _fetch_page(url: str):
    """Fetch a candidate page → (html, None) on success, (None, reason) on
    failure. Cached 7 days under STATE_DIR. `reason is None` with html None
    means 'definitively not postable' (binary/404)."""
    pc = _PAGE_CACHE_DIR / f'{hashlib.sha1(url.encode()).hexdigest()[:16]}.json'
    if pc.exists():
        try:
            d = json.loads(pc.read_text())
            if time.time() - d.get('fetched', 0) < _PAGE_CACHE_SECONDS:
                if d.get('error'):
                    return None, d['error']
                return d.get('html', ''), None
        except (OSError, ValueError):
            pass
    try:
        r = requests.get(url, headers=_HEADERS, timeout=(10, 25))
    except requests.RequestException as e:
        return None, f'{e.__class__.__name__}: {e}'
    ctype = (r.headers.get('Content-Type') or '').lower()
    if r.status_code != 200:
        html, err = '', f'HTTP {r.status_code}'
    elif 'html' not in ctype and 'text' not in ctype and not ctype:
        html, err = '', f'content-type {ctype or "?"} not html'
    else:
        html = (r.text or '')[:1_000_000]
        err = None
    try:
        _PAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        pc.write_text(json.dumps({'fetched': time.time(), 'html': html,
                                  'error': err}))
    except OSError:
        pass
    return (html, None) if err is None else (None, err)


def _parse_verdict(raw: str):
    """Lenient JSON-object extraction from an LLM reply."""
    if not raw:
        return None
    txt = raw.strip()
    txt = re.sub(r'^```[a-z]*\s*', '', txt)
    txt = re.sub(r'\s*```$', '', txt)
    i, j = txt.find('{'), txt.rfind('}')
    if i < 0 or j <= i:
        return None
    try:
        d = json.loads(txt[i:j + 1])
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    sent = str(d.get('sentiment') or '').lower()
    if sent not in ('positive', 'mixed', 'negative'):
        sent = 'positive' if d.get('positive') else 'mixed'  # legacy replies
    return {
        'relevant': bool(d.get('relevant')),
        'sentiment': sent,
        'quote': str(d.get('quote') or '')[:200],
        'summary': str(d.get('summary') or '')[:300],
    }


def heuristic_verdict(text: str, title: str):
    """Keyword-score fallback when the LLM is off/unreachable. Deliberately
    conservative: needs the product name, at least one positive marker and
    no negative markers."""
    low = text.lower()
    if 'raspimidihub' not in low:
        return {'relevant': False, 'sentiment': 'mixed', 'quote': '',
                'summary': ''}
    pos = [m for m in _POSITIVE_MARKERS if m in low]
    neg = [m for m in _NEGATIVE_MARKERS if m in low]
    if neg:
        return {'relevant': True, 'sentiment': 'negative', 'quote': '',
                'summary': ''}
    if not pos:
        return {'relevant': True, 'sentiment': 'mixed', 'quote': '',
                'summary': ''}
    sentences = re.split(r'(?<=[.!?])\s+', text)
    quote = next((s.strip() for s in sentences
                  if any(m in s.lower() for m in pos)), title)
    return {'relevant': True, 'sentiment': 'positive', 'quote': quote[:200],
            'summary': title[:200]}


class WebMentionsSource(Source):
    name = 'web_mentions'
    needs_llm = True  # find_new classifies pages; run_source passes the llm

    # -- helpers ------------------------------------------------------------

    def _page_too_old(self, published) -> bool:
        max_age = config.WEB_MENTIONS_MAX_AGE_DAYS
        if not published or max_age <= 0:
            return False
        try:
            from datetime import date, datetime
            d = datetime.fromisoformat(published).date()
            return (date.today() - d).days > max_age
        except ValueError:
            return False

    def _analyse(self, item: dict, llm):
        """Fetch + judge one candidate.

        Returns (verdict, retryable). verdict None + retryable False means
        'judged not postable' (remember it); retryable True means 'fetch
        failed, try again next tick' (do NOT remember). The verdict carries
        'sentiment' and 'via_llm' — routing (find_new / render) uses both."""
        url = item['url']
        if any(url.lower().endswith(ext) for ext in _SKIP_EXT):
            return None, False
        html, err = _fetch_page(url)
        if html is None:
            # 4xx (except 429) and non-html content are definitive rejections
            # (remember them); network errors and 5xx are retryable (don't).
            definitive = (
                (err or '').startswith('content-type')
                or ((err or '').startswith('HTTP 4')
                    and not (err or '').startswith('HTTP 429')))
            return None, not definitive
        published = extract_published(html)
        if self._page_too_old(published):
            return None, False
        text = html_to_text(html)[:6000]
        if llm is not None and config.LLM_ENABLED:
            user = (f"Title: {item['title']}\nURL: {url}\n"
                    f"Search snippet: {item.get('snippet', '')}\n\n"
                    f"Page text (excerpt):\n{text[:5000]}\n\n"
                    "Answer with the JSON object only.")
            verdict = _parse_verdict(
                llm.generate(_CLASSIFY_SYSTEM, user, temperature=0.2))
            if verdict is not None:
                verdict['via_llm'] = True
                return verdict, False
            # LLM unreachable → fall through to the heuristic
        v = heuristic_verdict(text, item['title'])
        v['via_llm'] = False
        return (v, False) if v['relevant'] else (None, False)

    # -- Source contract ----------------------------------------------------

    def find_new(self, state, llm=None) -> list:
        s = state.src(self.name)
        # Don't search into a fresh bot-flag: after a challenge, stay quiet
        # for the cooldown window (the dispatch tick would otherwise retry
        # every 10 minutes and could prolong the flag).
        cooldown_until = s.get('search_cooldown_until', 0)
        if time.time() < cooldown_until:
            print(f"↷ web_mentions: search cooling down after a DDG challenge "
                  f"({int(cooldown_until - time.time())}s left) — skipping.")
            return []
        try:
            results = search_all()
        except SearchChallenge as e:
            s['search_cooldown_until'] = (
                time.time() + config.WEB_MENTIONS_CHALLENGE_COOLDOWN_MINUTES * 60)
            print(f"⚠️  web_mentions: {e} — cooling down for "
                  f"{config.WEB_MENTIONS_CHALLENGE_COOLDOWN_MINUTES} min.")
            return []
        seen = list(s.get('seen', []))
        seen_set = set(seen) | set(s.get('announced', []))
        out, engaged = [], []
        judged = 0
        for r in results:
            if r['key'] in seen_set:
                continue
            if judged >= config.WEB_MENTIONS_MAX_NEW:
                break  # rest stay unjudged for the next tick
            verdict, retryable = self._analyse(r, llm)
            judged += 1
            if retryable:
                continue  # fetch failed — not remembered, retries next tick
            if verdict is None or not verdict['relevant']:
                seen.append(r['key'])  # judged not postable — remember it
                continue
            if verdict['sentiment'] == 'positive':
                if len(out) < config.WEB_MENTIONS_MAX_POSTS:
                    out.append(dict(r, verdict=verdict))
                # beyond the cap: judged but held for a later tick, NOT
                # remembered as seen (a postable mention must not be lost)
            elif (verdict.get('via_llm')
                  and verdict['sentiment'] in ('mixed', 'negative')):
                # Critical/mixed feedback: engagement post (auto-post route
                # approved by the owner, 2026-12-27). Heuristic-only verdicts
                # never engage — keywords are too blunt to answer criticism.
                if len(engaged) < config.WEB_MENTIONS_MAX_ENGAGEMENT:
                    engaged.append(dict(r, verdict=verdict))
            else:
                seen.append(r['key'])  # relevant but not postable
                continue
            if (len(out) >= config.WEB_MENTIONS_MAX_POSTS
                    and len(engaged) >= config.WEB_MENTIONS_MAX_ENGAGEMENT):
                break
        s['seen'] = seen[-500:]
        return out + engaged

    def latest(self) -> list:
        """For --force / scheduler topic checks: current results, no state.

        CACHE-ONLY on purpose: the smart scheduler probes latest() on every
        10-minute tick; a live search here would multiply DDG traffic ~24x.
        Returns [] when the cache is cold — the due source's find_new() does
        the live search (and populates the cache) anyway. Use --post runs or
        the CLI for a forced live search."""
        df = _df_param()
        out = []
        for q in config.WEB_MENTIONS_QUERIES:
            ck = hashlib.sha1(f'{q}|{df}'.encode()).hexdigest()[:16]
            cfile = _CACHE_DIR / f'{ck}.json'
            try:
                d = json.loads(cfile.read_text())
            except (OSError, ValueError):
                continue
            for r in d.get('results', []):
                if r not in out:
                    out.append(r)
        return out[:3]

    def render(self, item, llm) -> Post:
        verdict = item.get('verdict')
        if verdict is None:
            # --force path: judge on the spot.
            verdict, _ = self._analyse(item, llm)
            if verdict is None:
                raise ValueError(
                    f"web_mentions: {item['url']} judged not postable "
                    "(not a genuine positive third-party mention)")
        if verdict is not None and verdict.get('via_llm') and \
                verdict['sentiment'] in ('mixed', 'negative'):
            return self._render_engage(item, verdict, llm)
        user = (f"Article title: {item['title']}\n"
                f"Quote from the article: {verdict.get('quote', '')}\n"
                f"Summary: {verdict.get('summary', '')}\n\n"
                "Write only the post text.")
        quote = clean(verdict.get('quote') or item['title'], 180)
        fallback = (f"Someone wrote about RaspiMIDIHub: “{quote}” "
                    "— thanks for the kind words!")
        text = llm_or_template(llm, _RENDER_SYSTEM, user,
                               fallback=fallback, max_len=350)
        return Post(text=append_link(f"💬 {text}", item['url']),
                    source=self.name, dedupe_key=item['key'])

    def _render_engage(self, item, verdict, llm) -> Post:
        """Critical/mixed mention → engagement post: acknowledge, invite
        experience, point at the issue tracker. Two links (discussion +
        tracker) plus the tag must fit Mastodon's 500 hard cap; the prompt
        states a body target and overruns keep complete sentences (same
        budget pattern as the notices source)."""
        url = item['url']
        room = max(120, 500 - len(url) - len(_ISSUE_URL) - 4 - 8)
        budget = min(room, 240)
        user = (f"Article title: {item['title']}\n"
                f"Quote from the article: {verdict.get('quote', '')}\n"
                f"Summary: {verdict.get('summary', '')}\n"
                f"Keep the body under {budget} characters.\n\n"
                "Write only the post text.")
        quote = clean(verdict.get('quote') or item['title'], 140)
        fallback = (f"Feedback about RaspiMIDIHub is welcome — “{quote}” — "
                    "tell us your experience, or open an issue so we can "
                    "look into it.")
        text = llm_or_template(llm, _ENGAGE_SYSTEM, user,
                               fallback=fallback, max_len=room,
                               temperature=0.4)
        text = append_link(append_link(text, url), _ISSUE_URL)
        return Post(text=text, source=self.name, dedupe_key=item['key'])
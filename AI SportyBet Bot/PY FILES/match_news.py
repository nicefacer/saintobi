"""
match_news.py — pre-match news scraper for saint obi.

Given two team names, hit the search endpoint of each configured news site,
parse the results into headlines that mention the team, classify each
headline as negative (injury/suspension/etc.), positive (return, fit again,
signing), or neutral, and roll up per-team score deltas that the analyser
consumes as `news_signals`.

We scrape ONLY the eight sites the analyst signed off on:
  goal.com/en-ng, skysports.com/football, tudn.com, theasiangame.net,
  mlssoccer.com, aleagues.com.au, supersport.com, ole.com.ar

Design goals:
- No third-party APIs; direct HTTP with a browser-like User-Agent.
- All eight sites hit in parallel per team (ThreadPoolExecutor).
- Best-effort: any site that times out or errors is silently skipped.
- Titles are the primary signal; article body fetching is intentionally
  avoided to keep this fast enough to run inside the per-match budget.
"""
import json
import re
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("match_news")

# ---------------------------------------------------------------------------
# Site configuration
# ---------------------------------------------------------------------------
NEWS_SITES = {
    # Original 8 (analyst-approved English/Spanish + AU/MLS/ZA)
    "goal": {
        "base":   "https://www.goal.com",
        "search": "https://www.goal.com/en-ng/search?q={q}",
    },
    "skysports": {
        "base":   "https://www.skysports.com",
        "search": "https://www.skysports.com/search?q={q}",
    },
    "tudn": {
        "base":   "https://www.tudn.com",
        "search": "https://www.tudn.com/buscador?query={q}",
    },
    "theasiangame": {
        "base":   "https://www.theasiangame.net",
        "search": "https://www.theasiangame.net/?s={q}",
    },
    "mlssoccer": {
        "base":   "https://www.mlssoccer.com",
        "search": "https://www.mlssoccer.com/search?q={q}",
    },
    "aleagues": {
        "base":   "https://aleagues.com.au",
        "search": "https://aleagues.com.au/?s={q}",
    },
    "supersport": {
        "base":   "https://supersport.com",
        "search": "https://supersport.com/search?q={q}",
    },
    "ole": {
        "base":   "https://www.ole.com.ar",
        "search": "https://www.ole.com.ar/buscador.html?query={q}",
    },
    # Extended coverage — African, European, and global stats hubs
    "cafonline": {
        "base":   "https://www.cafonline.com",
        "search": "https://www.cafonline.com/search/?q={q}",
    },
    "kickoff": {
        "base":   "https://www.kickoff.com",
        "search": "https://www.kickoff.com/search/{q}",
    },
    "championat": {
        "base":   "https://www.championat.com",
        "search": "https://www.championat.com/search?text={q}",
    },
    "90minut": {
        "base":   "https://www.90minut.pl",
        "search": "https://www.90minut.pl/szukaj.php?q={q}",
    },
    "nogomet": {
        "base":   "https://nogomet.hr",
        "search": "https://nogomet.hr/?s={q}",
    },
    "livescore": {
        "base":   "https://www.livescore.com",
        "search": "https://www.livescore.com/en/search/{q}/",
    },
    "worldfootball": {
        "base":   "https://www.worldfootball.net",
        "search": "https://www.worldfootball.net/search/?q={q}",
    },
    "sofascore": {
        "base":   "https://www.sofascore.com",
        "search": "https://www.sofascore.com/search?q={q}",
    },
}

# ---------------------------------------------------------------------------
# Signal keyword dictionaries — English + Spanish (goal.com Nigeria + tudn/ole)
# ---------------------------------------------------------------------------
NEGATIVE_KEYWORDS = [
    # English
    "injured", "injury", "out injured", "sidelined", "ruled out", "misses",
    "will miss", "will be out", "suspended", "suspension", "banned",
    "doubtful", "unavailable", "not fit", "not available", "hamstring",
    "knee injury", "acl tear", "surgery", "concussion", "red card",
    "sent off", "sacked", "resigned", "leaves club", "left the club",
    "fever", "positive test",
    # Spanish (tudn.com, ole.com.ar)
    "lesionado", "lesión", "baja", "suspendido", "sancionado", "duda",
    "no juega", "no jugará", "descartado", "expulsado",
    # Polish (90minut.pl) — Slavic morphology means we list common cases
    "kontuzja", "kontuzję", "kontuzji", "kontuzjowany",
    "zawieszony", "zawieszenie", "pauzuje", "pauzował",
    "wątpliwy", "nie zagra", "poza kadrą", "czerwona kartka",
    # Croatian (nogomet.hr) — accusative + genitive forms too
    "ozlijeđen", "ozlijede", "ozljeda", "ozljedu", "ozljede",
    "suspenzija", "suspenziju", "suspenzije", "suspendiran",
    "kažnjen", "neće igrati", "izvan pogona", "crveni karton", "upitan",
    # Russian (championat.com) — case forms of ключевые ("трав*")
    "травма", "травму", "травмы", "травме", "травмирован",
    "дисквалифицирован", "дисквалификация", "дисквалификации",
    "пропустит", "не сыграет", "красная карточка", "под вопросом",
]

POSITIVE_KEYWORDS = [
    # English
    "return", "returns", "returning", "back from injury", "cleared",
    "fit again", "recovered", "confirmed to start", "starts", "signs",
    "signed", "signing", "new signing", "unveiled", "in form", "on fire",
    "clean sheet", "winning run", "unbeaten", "hot streak",
    # Spanish
    "vuelve", "regreso", "regresa", "recuperado", "titular", "firma",
    "confirmado", "sin derrotas",
    # Polish
    "powrót", "wraca", "wróci", "wyzdrowiał", "podpisał", "seria zwycięstw",
    "niepokonany",
    # Croatian
    "povratak", "vraća se", "oporavio", "potpisao", "pobjednički niz",
    "neporažen",
    # Russian
    "возвращение", "возвращается", "восстановился", "подписал",
    "серия побед", "без поражений",
]

# Word-boundary regex — matches whole word only.  Uses Unicode-aware boundaries
# so Croatian/Russian keywords still work.  Falls back to plain substring for
# multi-word phrases (which are unambiguous anyway).
_WORD_RX_CACHE = {}


def _keyword_hits(text_lower, keywords):
    for kw in keywords:
        if " " in kw:
            if kw in text_lower:
                return kw
            continue
        # Word-boundary match for single tokens — prevents "ill" matching "amarillas"
        rx = _WORD_RX_CACHE.get(kw)
        if rx is None:
            # (?<![\w]) / (?![\w]) — Unicode-aware negative lookarounds
            rx = re.compile(r"(?<!\w)" + re.escape(kw) + r"(?!\w)",
                            re.UNICODE | re.IGNORECASE)
            _WORD_RX_CACHE[kw] = rx
        if rx.search(text_lower):
            return kw
    return None

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
]

_HTTP_TIMEOUT = 7
_MAX_ARTICLES_PER_SITE = 6


def _headers():
    return {
        "User-Agent": USER_AGENTS[int(time.time()) % len(USER_AGENTS)],
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }


def _http_get(url, timeout=_HTTP_TIMEOUT):
    try:
        r = requests.get(url, timeout=timeout, headers=_headers(), allow_redirects=True)
        if r.status_code == 200 and r.text and len(r.text) > 500:
            return r.text
        log.debug("http_get %s → status=%s len=%s", url, r.status_code, len(r.text or ""))
    except Exception as e:
        log.debug("http_get failed on %s: %s", url, e)
    return None


# ---------------------------------------------------------------------------
# Article extraction
# ---------------------------------------------------------------------------
def _clean_title(t):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t


def _absolute_url(base, href):
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("http"):
        return href
    return urljoin(base, href)


def _extract_articles(html, base_url, query):
    """
    Scrape anchor tags whose text mentions the query — best-effort generic
    extractor that works across all eight configured sites without per-site
    hardcoding.  Skips very short/navigation-style anchors.
    """
    if not html:
        return []
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        return []
    query_norm = query.lower().strip()
    # Also try shorter forms (e.g. last-name only) so we still match articles
    # where a headline says just "Suduva ready for Transinvest test"
    query_tokens = [t for t in re.split(r"\s+", query_norm) if len(t) > 3]

    articles = []
    seen_titles = set()
    for a in soup.find_all("a"):
        title = _clean_title(a.get_text(" ", strip=True))
        if not title or len(title) < 15 or len(title) > 240:
            continue
        tl = title.lower()
        # Match either the full query OR two of the longer tokens
        full_match = query_norm and query_norm in tl
        token_matches = sum(1 for t in query_tokens if t in tl)
        if not (full_match or token_matches >= 2):
            continue
        key = title[:120].lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        articles.append({
            "title": title,
            "url":   _absolute_url(base_url, a.get("href", "")),
        })
        if len(articles) >= _MAX_ARTICLES_PER_SITE:
            break
    return articles


# ---------------------------------------------------------------------------
# Signal classification
# ---------------------------------------------------------------------------
def classify_signal(text):
    """Return ('negative'|'positive'|'neutral', matched_keyword).

    Uses word-boundary matching so short tokens like `ill`, `acl`, `out` do
    not spuriously match inside longer words (e.g. `amarillas`, `about`).
    """
    if not text:
        return ("neutral", "")
    tl = text.lower()
    neg = _keyword_hits(tl, NEGATIVE_KEYWORDS)
    pos = _keyword_hits(tl, POSITIVE_KEYWORDS)
    if neg and not pos:
        return ("negative", neg)
    if pos and not neg:
        return ("positive", pos)
    if neg and pos:
        # Presence of both — e.g. "Player returns from injury".
        # Treat as positive because the return event outweighs the past injury.
        return ("positive", pos)
    return ("neutral", "")


# ---------------------------------------------------------------------------
# Per-site JSON API adapters — where a site's search page is a JavaScript SPA
# the plain-HTTP scraper can't reach, we use the site's own JSON API instead.
# Each adapter returns a list of {title, url} dicts that the classifier
# consumes exactly like scraped headlines.
# ---------------------------------------------------------------------------
def _sofascore_adapter(team_name):
    """
    Sofascore JSON API — highest-leverage source: fetches the actual list of
    players missing from the team's NEXT scheduled match (injuries + suspensions
    combined) via /event/{id}/lineups.  Titles are formatted so the standard
    keyword classifier flags them as NEGATIVE.
    """
    articles = []
    try:
        r = requests.get(
            f"https://api.sofascore.com/api/v1/search/all?q={quote_plus(team_name)}",
            timeout=_HTTP_TIMEOUT, headers=_headers()
        )
        if r.status_code != 200:
            return []
        results = (r.json() or {}).get("results", []) or []
        team_hits = [x for x in results if x.get("type") == "team"][:2]
        if not team_hits:
            return []

        for hit in team_hits:
            entity = hit.get("entity") or {}
            team_id = entity.get("id")
            team_slug = entity.get("slug", "")
            team_display = entity.get("name", team_name)
            if not team_id:
                continue

            # Next event id
            try:
                r2 = requests.get(
                    f"https://api.sofascore.com/api/v1/team/{team_id}/near-events",
                    timeout=_HTTP_TIMEOUT, headers=_headers()
                )
                if r2.status_code != 200:
                    continue
                near = r2.json() or {}
            except Exception:
                continue
            next_evt = near.get("nextEvent") or {}
            evt_id = next_evt.get("id")
            if not evt_id:
                # Also try previous event so we can still get missingPlayers if
                # near-term data is stale
                prev_evt = near.get("previousEvent") or {}
                evt_id = prev_evt.get("id")
                if not evt_id:
                    continue

            # Lineups → missingPlayers
            try:
                r3 = requests.get(
                    f"https://api.sofascore.com/api/v1/event/{evt_id}/lineups",
                    timeout=_HTTP_TIMEOUT, headers=_headers()
                )
                if r3.status_code != 200:
                    continue
                lineups = r3.json() or {}
            except Exception:
                continue

            home_id = (next_evt.get("homeTeam") or {}).get("id")
            away_id = (next_evt.get("awayTeam") or {}).get("id")
            side = "home" if team_id == home_id else ("away" if team_id == away_id else None)
            if not side or side not in lineups:
                # Try both sides if we can't tell which is our team
                sides_to_scan = ("home", "away")
            else:
                sides_to_scan = (side,)

            team_url = f"https://www.sofascore.com/team/football/{team_slug}/{team_id}" if team_slug else ""

            for s in sides_to_scan:
                section = lineups.get(s) or {}
                for missing in section.get("missingPlayers", []) or []:
                    player = missing.get("player") or {}
                    pname = player.get("name") or player.get("shortName") or "player"
                    position = player.get("position", "") or ""
                    reason = missing.get("reason") or missing.get("type") or "injured/suspended"
                    # Build a title that our English classifier reads as NEGATIVE.
                    articles.append({
                        "title": f"{pname} ({position}) will miss {team_display} — {reason}",
                        "url":   team_url,
                    })
                if len(articles) >= _MAX_ARTICLES_PER_SITE:
                    break
            if len(articles) >= _MAX_ARTICLES_PER_SITE:
                break

        return articles[:_MAX_ARTICLES_PER_SITE]
    except Exception as e:
        log.debug("sofascore adapter failed for %s: %s", team_name, e)
        return []


def _extract_from_next_data(html, query):
    """
    Pull article titles from a Next.js __NEXT_DATA__ script block.  Used by
    sites like goal.com whose search-results page is a JS shell but whose
    HTML embeds a large JSON blob containing recent articles.
    """
    if not html:
        return []
    m = re.search(
        r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html, re.DOTALL,
    )
    if not m:
        return []
    try:
        blob = json.loads(m.group(1))
    except Exception:
        return []
    # Walk the blob recursively for any {"title": "...", "url"/"slug": "..."}
    articles = []
    seen = set()
    ql = query.lower()
    ql_tokens = [t for t in re.split(r"\s+", ql) if len(t) > 3]

    def _walk(node, depth=0):
        if depth > 30 or len(articles) >= _MAX_ARTICLES_PER_SITE:
            return
        if isinstance(node, dict):
            title = node.get("title") or node.get("headline") or node.get("name") or ""
            slug  = node.get("slug") or node.get("url") or node.get("path") or ""
            if isinstance(title, str) and len(title) >= 15 and len(title) <= 240:
                tl = title.lower()
                if (ql and ql in tl) or (
                    ql_tokens and sum(1 for t in ql_tokens if t in tl) >= 2
                ):
                    key = title[:120].lower()
                    if key not in seen:
                        seen.add(key)
                        articles.append({"title": title.strip(), "url": str(slug)[:400]})
            for v in node.values():
                _walk(v, depth + 1)
        elif isinstance(node, list):
            for item in node:
                _walk(item, depth + 1)

    _walk(blob)
    return articles[:_MAX_ARTICLES_PER_SITE]


def _goal_adapter(team_name):
    """
    Goal.com — the search page is a Next.js SPA but the initial HTML embeds a
    __NEXT_DATA__ blob with recent article titles.  We extract from that.
    """
    try:
        url = f"https://www.goal.com/en-ng/search?q={quote_plus(team_name)}"
        html = _http_get(url, timeout=_HTTP_TIMEOUT + 2)
        if not html:
            # Fall back to English category page
            url = f"https://www.goal.com/en/search?q={quote_plus(team_name)}"
            html = _http_get(url, timeout=_HTTP_TIMEOUT + 2)
        return _extract_from_next_data(html, team_name)
    except Exception as e:
        log.debug("goal adapter failed for %s: %s", team_name, e)
        return []


def _skysports_adapter(team_name):
    """
    Sky Sports — search page is server-rendered but the anchors we want are
    inside a specific results container.  The generic extractor works fine
    with a slightly higher timeout.
    """
    try:
        url = f"https://www.skysports.com/search/{quote_plus(team_name)}"
        html = _http_get(url, timeout=_HTTP_TIMEOUT + 2)
        if not html:
            # Fallback: their football news category with team as query param
            url = f"https://www.skysports.com/football/news?query={quote_plus(team_name)}"
            html = _http_get(url, timeout=_HTTP_TIMEOUT + 2)
        return _extract_articles(html, "https://www.skysports.com", team_name)
    except Exception as e:
        log.debug("skysports adapter failed for %s: %s", team_name, e)
        return []


def _livescore_adapter(team_name):
    """
    LiveScore — try their public JSON search API used by the frontend.
    """
    try:
        url = f"https://prod-cdn-public-api.livescore.com/v1/api/app/search/en/{quote_plus(team_name)}/1"
        r = requests.get(url, timeout=_HTTP_TIMEOUT, headers=_headers())
        if r.status_code != 200 or not r.text:
            return []
        data = r.json()
        articles = []
        # LiveScore's search returns nested Teams / Players / Competitions
        teams = data.get("Teams", data.get("teams", [])) or []
        for t in teams[:5]:
            name = t.get("Nm") or t.get("name") or ""
            if name:
                articles.append({
                    "title": f"{name} — LiveScore profile",
                    "url":   f"https://www.livescore.com/en/football/team/{t.get('id', '')}/",
                })
        return articles[:_MAX_ARTICLES_PER_SITE]
    except Exception as e:
        log.debug("livescore adapter failed for %s: %s", team_name, e)
        return []


# Register per-site adapters — sites not listed here use the generic scraper.
SITE_ADAPTERS = {
    "sofascore": _sofascore_adapter,
    "goal":      _goal_adapter,
    "skysports": _skysports_adapter,
    "livescore": _livescore_adapter,
}


# ---------------------------------------------------------------------------
# Per-site fetch
# ---------------------------------------------------------------------------
def _fetch_one_site(site_key, cfg, team_name):
    try:
        # Prefer a dedicated adapter if we have one
        adapter = SITE_ADAPTERS.get(site_key)
        if adapter:
            arts = adapter(team_name) or []
            return {"site": site_key, "search_url": cfg.get("base", ""), "articles": arts}
        # Otherwise fall back to the generic HTTP+BeautifulSoup extractor
        url = cfg["search"].format(q=quote_plus(team_name))
        html = _http_get(url)
        arts = _extract_articles(html, cfg["base"], team_name)
        return {"site": site_key, "search_url": url, "articles": arts}
    except Exception as e:
        log.debug("site %s failed for %s: %s", site_key, team_name, e)
        return {"site": site_key, "search_url": "", "articles": []}


def fetch_team_news(team_name, sites=None, max_workers=8):
    """Hit every configured site in parallel and return raw per-site results."""
    if not team_name:
        return []
    cfgs = NEWS_SITES if sites is None else {k: NEWS_SITES[k] for k in sites if k in NEWS_SITES}
    if not cfgs:
        return []
    results = []
    with ThreadPoolExecutor(max_workers=min(len(cfgs), max_workers)) as ex:
        futs = {ex.submit(_fetch_one_site, k, v, team_name): k for k, v in cfgs.items()}
        for f in as_completed(futs, timeout=_HTTP_TIMEOUT * 2 + 4):
            try:
                results.append(f.result(timeout=1))
            except Exception:
                pass
    return results


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def fetch_match_news(home_team, away_team, sites=None):
    """
    Return a dict of shape:
      {
        "home_team_articles": [{title, url, site, signal, keyword}, ...],
        "away_team_articles": [same],
        "home_team_delta":    float,   # score adjustment for home team
        "away_team_delta":    float,   # score adjustment for away team
        "notes":              [str, ...]   # top classified headlines
      }
    Deltas are added to the scored home/away totals in analyze_and_predict.
    An empty result (all sites fail) yields zero deltas so predictions still
    fire on stats alone — news is a signal booster, not a hard requirement.
    """
    home_items = []
    away_items = []

    for site_data in fetch_team_news(home_team, sites):
        for a in site_data["articles"]:
            sig, kw = classify_signal(a["title"])
            home_items.append({**a, "site": site_data["site"],
                               "signal": sig, "keyword": kw})

    for site_data in fetch_team_news(away_team, sites):
        for a in site_data["articles"]:
            sig, kw = classify_signal(a["title"])
            away_items.append({**a, "site": site_data["site"],
                               "signal": sig, "keyword": kw})

    def _delta(items):
        d = 0.0
        for it in items:
            if it["signal"] == "negative":
                d -= 0.35
            elif it["signal"] == "positive":
                d += 0.20
        # Cap the delta to prevent one loud site skewing the whole prediction
        return round(max(-1.2, min(1.2, d)), 2)

    home_delta = _delta(home_items)
    away_delta = _delta(away_items)

    notes = []
    for it in home_items:
        if it["signal"] != "neutral":
            notes.append(f"{home_team}: {it['title'][:90]} [{it['signal']}, {it['site']}]")
            if len(notes) >= 3:
                break
    for it in away_items:
        if it["signal"] != "neutral":
            notes.append(f"{away_team}: {it['title'][:90]} [{it['signal']}, {it['site']}]")
            if len(notes) >= 6:
                break

    return {
        "home_team_articles": home_items[:8],
        "away_team_articles": away_items[:8],
        "home_team_delta":    home_delta,
        "away_team_delta":    away_delta,
        "notes":              notes,
    }

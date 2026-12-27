"""People's names and short bios, from Wikidata and Wikipedia.

Wikidata (CC0) has one entry per person, with their names in many languages and
links to their Wikipedia articles. Wikipedia's summary API gives an article's
opening paragraph. Both are open APIs; Wikimedia asks for a User-Agent that says
who is asking (SHELFMARK_CONTACT is included when set).

Nothing here touches the database: see people.py for linking and caching.
"""

from __future__ import annotations

import os
import re
from urllib.parse import quote

import httpx

API = "https://www.wikidata.org/w/api.php"
SUMMARY = "https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}"
TIMEOUT = 10.0
# Bio languages, in tab order. The first one is the language for searching.
LANGUAGES = tuple(x.strip() for x in os.environ.get("SHELFMARK_BIO_LANGUAGES", "en,pt").split(",") if x.strip())
HUMAN = "Q5"


class WikiError(Exception):
    """Wikidata or Wikipedia could not be asked."""


def parse_id(text: str | None) -> str | None:
    """A Wikidata ID from what was typed or pasted: 'Q6691', 'q6691', or an address such as
    'https://www.wikidata.org/wiki/Q6691'. None if there is no ID in it."""
    match = re.search(r"\b[Qq](\d+)\b", text or "")
    return f"Q{match.group(1)}" if match else None


def client() -> httpx.Client:
    """A client that identifies itself as Wikimedia requires: name, version, contact, library.

    Wikimedia blocks automated requests without contact details (403, "Please respect our
    robot policy"), so without SHELFMARK_CONTACT nothing is sent and WikiError says why.
    """
    from shelfmark.core.lookup import _user_agent
    if not os.environ.get("SHELFMARK_CONTACT", "").strip():
        raise WikiError(NO_CONTACT)
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                        headers={"User-Agent": f"{_user_agent()} httpx/{httpx.__version__}"})


NO_CONTACT = ("Wikidata and Wikipedia need an email address. To add yours, run scripts/install.sh "
              "again on the server and answer n when it asks to keep your settings. "
              "Your books are not touched, and your other settings are offered again")


def _get(http: httpx.Client, url: str, params: dict | None = None) -> dict:
    try:
        response = http.get(url, params=params)
    except httpx.HTTPError as exc:
        raise WikiError(f"could not reach {httpx.URL(url).host}") from exc
    if response.status_code == 404:
        return {}
    if response.status_code == 403:
        raise WikiError(f"{httpx.URL(url).host} refused the request (403). Check the email address you gave ShelfMark")
    if response.status_code != 200:
        raise WikiError(f"{httpx.URL(url).host} answered {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise WikiError(f"{httpx.URL(url).host} sent something unreadable") from exc


def search(http: httpx.Client, name: str, limit: int = 7, language: str | None = None) -> list[dict]:
    """Entries whose name matches: [{'id': 'Q6691', 'label': 'Homer', 'description': 'ancient Greek poet'}].
    `language` is the language of the name (default: the first bio language)."""
    data = _get(http, API, {"action": "wbsearchentities", "search": name, "language": language or LANGUAGES[0],
                            "uselang": LANGUAGES[0], "type": "item", "limit": limit, "format": "json"})
    return [{"id": r["id"], "label": r.get("label") or r.get("match", {}).get("text") or r["id"],
             "description": r.get("description", "")} for r in data.get("search", []) if r.get("id")]


def _time(claims: dict, prop: str) -> dict | None:
    """A date claim (birth P569, death P570) as {'time': '+1922-11-16T00:00:00Z', 'precision': 11}."""
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("time"):
            return {"time": value["time"], "precision": value.get("precision", 11)}
    return None


def _ids(claims: dict, prop: str) -> list[str]:
    """The item IDs a property points to, e.g. P629 (edition or translation of) -> ['Q35160']."""
    out = []
    for claim in claims.get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("id"):
            out.append(value["id"])
    return out


def year_label(date: dict | None) -> str | None:
    """'+1922-…' -> '1922'; '-0800-…' -> '800 BC'; century precision -> '8th century BC'."""
    if not date:
        return None
    match = re.match(r"([+-])0*(\d+)", date["time"])
    if not match:
        return None
    sign, year = match.group(1), int(match.group(2))
    era = " BC" if sign == "-" else ""
    if date.get("precision", 11) <= 7:                     # century or vaguer
        century = (year - 1) // 100 + 1 if year else 1
        suffix = "th" if 10 <= century % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(century % 10, "th")
        return f"{century}{suffix} century{era}"
    return f"{year}{era}"


def entity(http: httpx.Client, qid: str) -> dict:
    """What we keep about one entry: names, description, dates, whether a person, article titles."""
    data = _get(http, API, {"action": "wbgetentities", "ids": qid, "format": "json",
                            "props": "labels|aliases|descriptions|claims|sitelinks"})
    raw = (data.get("entities") or {}).get(qid)
    if not raw or "missing" in raw:
        raise WikiError(f"no Wikidata entry {qid}")
    claims = raw.get("claims", {})
    names = [v["value"] for v in raw.get("labels", {}).values()]
    names += [a["value"] for values in raw.get("aliases", {}).values() for a in values]
    return {
        "id": qid,
        "labels": {lang: v["value"] for lang, v in raw.get("labels", {}).items() if lang in LANGUAGES},
        "descriptions": {lang: v["value"] for lang, v in raw.get("descriptions", {}).items() if lang in LANGUAGES},
        "names": list(dict.fromkeys(n.strip() for n in names if n and n.strip())),
        "born": _time(claims, "P569"),
        "died": _time(claims, "P570"),
        "human": any(c.get("mainsnak", {}).get("datavalue", {}).get("value", {}).get("id") == HUMAN
                     for c in claims.get("P31", [])),
        "kinds": _ids(claims, "P31"),                    # instance of
        "edition_of": (_ids(claims, "P629") or [None])[0],   # for an edition: its work
        "articles": {lang: raw["sitelinks"][f"{lang}wiki"]["title"]
                     for lang in LANGUAGES if f"{lang}wiki" in raw.get("sitelinks", {})},
    }


def summary(http: httpx.Client, lang: str, title: str) -> dict | None:
    """A Wikipedia article's opening paragraph: {'title', 'extract', 'url'}."""
    data = _get(http, SUMMARY.format(lang=lang, title=quote(title.replace(" ", "_"), safe="")))
    if not data.get("extract"):
        return None
    url = data.get("content_urls", {}).get("desktop", {}).get("page") or \
        f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
    return {"title": data.get("title", title), "extract": data["extract"], "url": url}


def summaries(http: httpx.Client, ent: dict) -> dict:
    """The summary in each bio language that has an article."""
    out = {}
    for lang in LANGUAGES:
        title = ent["articles"].get(lang)
        if title:
            found = summary(http, lang, title)
            if found:
                out[lang] = found
    return out

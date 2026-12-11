"""ScrapedDuck-events + LeekDuck-eventpagina's.

Python-poort van de beproefde PHP-snippet-logic (v1.9): events.json ophalen,
en per event de inhoudelijke secties van de LeekDuck-eventpagina scrapen
(Bonussen, Kenmerken, Spawns, Max Battles, Eitjes, Research, Shiny) en
raid-bosses voor raid-events.
"""

import html
import re
from typing import Any

import httpx

from worker.pogo import config

UA = "HobbygamersPipeline/1.0 (hobbygamers.be event-pipeline)"


async def fetch_events() -> list[dict[str, Any]]:
    """events.json (ScrapedDuck) ophalen. Lege lijst = onbeleesbare bron."""
    async with httpx.AsyncClient(timeout=20, headers={"user-agent": UA}) as c:
        r = await c.get(config.EVENTS_URL)
        r.raise_for_status()
        data = r.json()
    if not isinstance(data, list):
        return []
    events = []
    for ev in data:
        if not isinstance(ev, dict):
            continue
        if not ev.get("name") or not ev.get("start") or not ev.get("end"):
            continue
        events.append(ev)
    return events


async def fetch_event_html(link: str) -> str:
    """De LeekDuck-eventpagina ophalen (leidt zelf aan time-outs/fouten)."""
    if not link:
        return ""
    try:
        async with httpx.AsyncClient(timeout=25, headers={"user-agent": UA}, follow_redirects=True) as c:
            r = await c.get(link)
            if r.status_code == 200:
                return r.text
    except httpx.HTTPError:
        return ""
    return ""


SECTIONS = [
    ("bonuses", "Bonussen"),
    ("features", "Kenmerken"),
    ("spawns", "Spawns"),
    ("max-battles", "Max Battles"),
    ("eggs", "Eitjes"),
    ("research", "Research"),
    ("shiny", "Shiny"),
]
SECTION_BORDERS = [
    '<h2 id="bonuses"', '<h2 id="features"', '<h2 id="spawns"',
    '<h2 id="research"', '<h2 id="shiny"', '<h2 id="moves"',
    '<h2 id="go-pass"', '<h2 id="max-battles"', '<h2 id="eggs"',
    '<h2 id="sales"', 'id="author-box"', "</article>",
]

_LIST_ITEM_RE = re.compile(r'<li class="pkmn-list-item".*?</li>', re.S)
_PKMN_NAME_RE = re.compile(r'<div class="pkmn-name">([^<]+)</div>')
_SUBHEAD_RE = re.compile(r"<h[2-4](\s[^>]*)?>(.*?)</h[2-4]>", re.S | re.I)
_PKMN_UL_RE = re.compile(r'<ul class="pkmn-list-flex[^"]*">.*?</ul>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean_pokemon_ul(ul_html: str) -> str:
    items = []
    for li in _LIST_ITEM_RE.findall(ul_html):
        m = _PKMN_NAME_RE.search(li)
        if not m:
            continue
        name = html.unescape(m.group(1)).strip()
        shiny = "&#10024;" if "shiny-icon" in li else ""
        items.append(f"<li>{name} {shiny}</li>" if shiny else f"<li>{name}</li>")
    return f"<ul>{''.join(items)}</ul>" if items else ""


def extract_event_info(event: dict[str, Any], page_html: str) -> dict[str, Any]:
    """Inhoudelijke info uit de eventpagina: raid-bosses + secties (HTML)."""
    info: dict[str, Any] = {"raid_bosses": [], "sections": []}
    if not page_html:
        return info

    etype = str(event.get("eventType") or "")
    name = str(event.get("name") or "").strip()

    # --- Raid-bosses (raid-events): uit de Raids-sectie, vangnet = naam ---
    if etype in ("raid-battles", "raid-hour"):
        begin = page_html.find('id="raids"')
        if begin != -1:
            end = len(page_html)
            for marker in ('id="shiny"', "author-box", "</article>"):
                pos = page_html.find(marker, begin)
                if pos != -1:
                    end = min(end, pos)
            segment = page_html[begin:end]
            for li in _LIST_ITEM_RE.findall(segment):
                m = _PKMN_NAME_RE.search(li)
                if m:
                    info["raid_bosses"].append({
                        "name": html.unescape(m.group(1)).strip(),
                        "shiny": "shiny-icon" in li,
                    })
        if not info["raid_bosses"]:
            m = re.match(r"^(.*?)\s+in\s+", name, re.I) if etype == "raid-battles" else re.match(r"^(.*?)\s+Raid\s+Hour$", name, re.I)
            if m:
                info["raid_bosses"].append({"name": m.group(1).strip(), "shiny": False})

    # --- Secties (alle niet-raid events; raid-events alleen bosses zoals in v1.6.4+) ---
    if etype in ("raid-battles", "raid-hour"):
        return info
    for sec_id, label in SECTIONS:
        begin = page_html.find(f'<h2 id="{sec_id}"')
        if begin == -1:
            continue
        end = len(page_html)
        for border in SECTION_BORDERS:
            pos = page_html.find(border, begin + 10)
            if pos != -1:
                end = min(end, pos)
        segment = page_html[begin:end]
        kop = segment.find("</h2>")
        if kop != -1:
            segment = segment[kop + 5:]
        # Subkoppen binnen een sectie -> vette regel (geen koppen-soep, les v1.8.2).
        segment = _SUBHEAD_RE.sub(lambda m: f"<p><strong>{m.group(2)}</strong></p>", segment)
        # Pokemon-lijsten op hun plek vervangen door nette ul met shiny-ster.
        lists: list[str] = []

        def _stash_ul(m: re.Match) -> str:
            ul = _clean_pokemon_ul(m.group(0))
            if not ul:
                return ""
            lists.append(ul)
            return f"@@HGPKMN{len(lists) - 1}@@"

        segment = _PKMN_UL_RE.sub(_stash_ul, segment)
        # Relatieve LeekDuck-links absoluteren (anders dood op hobbygamers.be).
        segment = segment.replace('href="/', 'href="https://leekduck.com/')
        # Blokeinden worden regeleinden (enkel tags die toch verdwijnen; les v1.8.2).
        segment = re.sub(r"<br\s*/?>", "\n", segment, flags=re.I)
        segment = re.sub(r"</(div|tr)\s*>", "\n\n", segment, flags=re.I)
        segment = re.sub(r"</(td|th)\s*>", "\n", segment, flags=re.I)
        # Alleen veilige tags overhouden (zoals wp_kses in de PHP-versie).
        for tag in re.findall(r"</?([a-zA-Z0-9]+)", segment):
            if tag not in ("p", "strong", "b", "em", "i", "ul", "ol", "li", "a", "br"):
                segment = re.sub(rf"</?{tag}(\s[^>]*)?>", " ", segment)
        # <a>-tags reduceren tot alleen href (andere attributen eruit).
        segment = re.sub(r"<a\s+(.*?)href=\"([^\"]+)\"(.*?)>", r'<a href="\2">', segment)
        segment = re.sub(r"<p>\s*(<strong>\s*</strong>)?\s*</p>", "", segment, flags=re.I)
        # Netjes afkappen op alinea-/lijstgrens na ~2800 tekens (les v1.8.3).
        if len(segment) > 3000:
            cut = segment.find("</p>", 2800)
            if cut != -1:
                segment = segment[: cut + 4].rstrip() + "\n<p>...</p>"
            else:
                cut = segment.find("</ul>", 2800)
                if cut != -1:
                    segment = segment[: cut + 5].rstrip() + "\n<p>...</p>"
        for i, ul in enumerate(lists):
            segment = segment.replace(f"@@HGPKMN{i}@@", ul)
        text = segment.strip()
        if _TAG_RE.sub("", text).strip():
            info["sections"].append({"id": sec_id, "label": label, "html": text})
    return info


def is_big_event(event: dict[str, Any]) -> bool:
    """Community Days, seizoenen, GO Fest-achtigen -> site-bericht i.p.v. forum-topic."""
    etype = str(event.get("eventType") or "").lower()
    if etype in config.BIG_EVENT_TYPES:
        return True
    name = str(event.get("name") or "").lower()
    if any(p in name for p in config.BIG_NAME_PATTERNS):
        return True
    try:
        from datetime import datetime
        s = _parse_dt(str(event.get("start")))
        e = _parse_dt(str(event.get("end")))
        return s is not None and e is not None and (e - s).days >= config.BIG_MIN_DURATION_DAYS
    except (ValueError, TypeError):
        return False


def _parse_dt(dt: str):
    """ScrapedDuck gebruikt ISO ('2026-12-02T06:00:00.000'); oude notatie ook toestaan."""
    from datetime import datetime
    try:
        return datetime.strptime(dt, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    try:
        d = datetime.fromisoformat(dt)
            if d.tzinfo is not None:
                d = d.replace(tzinfo=None)
            return d
        except ValueError:
        return None

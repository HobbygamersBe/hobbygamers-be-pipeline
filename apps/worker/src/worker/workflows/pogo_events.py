"""Cox Cos News 2.0: de Hobbygamers Pokemon GO-event-pipeline als Mistral Workflow.

Droogloop is de standaard (input dry_run: true): alles wordt verwerkt en gelogd,
niets gepost. Live zetten = input {"dry_run": false} via het schema.

Let op: modules die httpx gebruiken (pogo.scraper / pogo.wordpress) mogen NIET op
top-niveau geïmporteerd worden - de workflow-sandbox verbiedt netwerk-imports in
workflow-code. Daarom importeren de activities ze binnen de functie.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any

import mistralai.workflows as workflows
from mistralai.workflows import Depends
from mistralai.workflows.client import get_mistral_client
from pydantic import BaseModel, Field

DAYS_NL = ["ma", "di", "wo", "do", "vr", "za", "zo"]
# Host beperkt geverifieerde REST-calls (403 bij te veel kort na elkaar): bij een
# 403 wacht de run dit aantal seconden en herstart zichzelf, max dit aantal retries.
THROTTLE_WACHT_SEC = 2 * 3600
THROTTLE_MAX_RETRIES = 2
MONTHS_NL = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def _parse_dt(dt):
    """ScrapedDuck gebruikt ISO ('2026-12-02T06:00:00.000'); oude notatie ook toestaan."""
    if dt is None:
        return None
    s = str(dt)
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    try:
        d = datetime.fromisoformat(s)
        if d.tzinfo is not None:
            d = d.replace(tzinfo=None)
        return d
    except ValueError:
        return None


def fmt_datum(start, end) -> str:
    s, e = _parse_dt(start), _parse_dt(end)
    if not s or not e:
        return f"{start} t/m {end}"
    def d(x: datetime) -> str:
        return f"{DAYS_NL[x.weekday()]} {x.day} {MONTHS_NL[x.month - 1]} {x.year}"
    if s.date() == e.date():
        return f"{d(s)} ({s.hour:02d}:{s.minute:02d} - {e.hour:02d}:{e.minute:02d} uur)"
    return f"{d(s)} {s.hour:02d}:{s.minute:02d} uur t/m {d(e)} {e.hour:02d}:{e.minute:02d} uur"


def _strip_fence(text: str) -> str:
    """AI-antwoord: code-omheining en losse quotes aan de randen weg."""
    t = (text or "").strip()
    t = re.sub(r"^(\x60\x60\x60[a-z]*\s*)+", "", t)
    t = re.sub(r"(\x60\x60\x60\s*)+$", "", t)
    t = t.strip()
    for ch in ("\u201c", "\u201d", '"', "'"):
        while t.startswith(ch):
            t = t[1:].lstrip()
        while t.endswith(ch):
            t = t[:-1].rstrip()
    return t


def base_topic_html(ev: dict[str, Any], info: dict[str, Any]) -> str:
    """Zelfde opbouw als de PHP-snippet v1.9 (Engels); het model vertaalt ze daarna."""
    parts: list[str] = []
    if ev.get("image"):
        parts.append(f'<p><img src="{ev["image"]}" alt="{ev["name"]}" width="100%" /></p>')
    datum = fmt_datum(ev.get("start"), ev.get("end"))
    parts.append(f'<p><strong>{ev["name"]}</strong> runs {datum}.</p>')
    s_dt, e_dt = _parse_dt(ev.get("start")), _parse_dt(ev.get("end"))
    if s_dt and e_dt:
        ep_start = int(s_dt.replace(tzinfo=timezone.utc).timestamp())
        ep_end = int(e_dt.replace(tzinfo=timezone.utc).timestamp())
        parts.append(f'<p><span class="hg-event-status" data-start="{ep_start}" '
                     f'data-end="{ep_end}">Binnenkort</span></p>')
    if ev.get("heading"):
        parts.append(f'<p><em>Category: {ev["heading"]}</em></p>')
    if info.get("raid_bosses"):
        label = "Raid Hour with:" if ev.get("eventType") == "raid-hour" else (
            "Raid boss in this event:" if len(info["raid_bosses"]) == 1 else "Raid bosses in this event:")
        if len(info["raid_bosses"]) == 1:
            b = info["raid_bosses"][0]
            shiny = " &#10024;" if b.get("shiny") else ""
            parts.append(f'<p>{label} <strong>{b["name"]}</strong>{shiny}</p>')
        else:
            items = "".join(
                f'<li>{b["name"]}{" &#10024;" if b.get("shiny") else ""}</li>' for b in info["raid_bosses"]
            )
            parts.append(f"<p>{label}</p><ul>{items}</ul>")
    for sec in info.get("sections", []):
        parts.append(f'<h3>{sec["label"]}</h3>{sec["html"]}')
    link = ev.get("link") or "https://leekduck.com/events/"
    parts.append(
        f'<p class="hg-bron-regel">Full official event info: <a href="{link}" target="_blank" rel="noopener">LeekDuck.com - {ev["name"]}</a>.</p>'
    )
    parts.append("<p><strong>Tip your fellow players, share your catches or ask questions below!</strong></p>")
    parts.append("<p><em>Event info from LeekDuck.com, collected by ScrapedDuck.</em></p>")
    return "\n".join(parts)


class PipelineInput(BaseModel):
    dry_run: bool = Field(default=True, description="true = alleen loggen, niets posten")
    max_events: int = Field(default=0, description="Optioneel: verwerk max N events deze run (0 = alles)")


class PipelineReport(BaseModel):
    log: list[str] = Field(default_factory=list)
    new_topics: int = 0
    new_drafts: int = 0
    updated_index: bool = False


# ------------------------------------------------------------------ activities

@workflows.activity()
async def fetch_and_plan(dry_run: bool) -> dict[str, Any]:
    """Events ophalen, venster+dedupe toepassen, classificeren; niets posten."""
    from worker.pogo import config, scraper, wordpress as wp_mod
    log: list[str] = [f"=== Cox Cos News 2.0 - run {'DROOGLOOP' if dry_run else 'LIVE'} ==="]
    wp = wp_mod.WordPress(log)
    try:
        events = await scraper.fetch_events()
        log.append(f"BRON: {len(events)} events in events.json (venster: {config.WINDOW_DAYS} dagen).")
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        window_end = now + timedelta(days=config.WINDOW_DAYS)

        in_window = []
        for ev in events:
            s, e = _parse_dt(ev.get("start")), _parse_dt(ev.get("end"))
            if not s or not e or e <= now:
                continue
            if s > window_end:
                continue
            in_window.append(ev)
        log.append(f"BRON: {len(in_window)} event(s) binnen het venster (niet afgelopen).")

        me = await wp.me()
        if not me:
            return {"log": log, "todo": [], "author_id": 0, "forum_id": 0, "throttled": wp.throttled}
        author_id = int(me["id"])
        forum_id = await wp.forum_id()
        topics = await wp.list_author_topics(author_id)
        posts = await wp.list_posts(author_id, "publish,draft")
        log.append(f"WORDPRESS: auteur '{me.get('name')}' (id {author_id}), forum id {forum_id}, "
                   f"{len(topics)} bestaande topics, {len(posts)} berichten (concept+gepubliceerd).")

        todo = []
        for ev in in_window:
            if wp_mod.find_topic_for_event(topics, ev["name"]):
                continue
            # Grote events worden site-berichten: geen duplicaat aanmaken als er
            # al een concept of gepubliceerd bericht bestaat (titel 'Pokemon GO: <naam>').
            if scraper.is_big_event(ev) and wp_mod.find_post_for_event(posts, ev["name"]):
                continue
            todo.append({"ev": ev, "key": wp_mod.topic_key(ev["name"]), "big": scraper.is_big_event(ev)})
        def prio(item):
            s = _parse_dt(item["ev"]["start"])
            e = _parse_dt(item["ev"]["end"])
            if s <= now:
                return (1, e)
            if s <= now + timedelta(days=7):
                return (0, s)
            return (2, s)
        todo.sort(key=prio)
        if todo and config.MAX_NEW_PER_DAY > 0:
            todo = todo[: config.MAX_NEW_PER_DAY]
        log.append(f"PLAN: {len(todo)} nieuw(e) event(s) te verwerken "
                   f"({sum(1 for t in todo if t['big'])} groot, {sum(1 for t in todo if not t['big'])} klein).")
        return {"log": log, "todo": todo, "author_id": author_id, "forum_id": forum_id, "throttled": wp.throttled}
    finally:
        await wp.close()


@workflows.activity()
async def process_event(item: dict[str, Any], dry_run: bool,
                        client: Any = Depends(get_mistral_client)) -> dict[str, Any]:
    """Een event verwerken: scrape -> NL maken -> posten (of loggen in droogloop)."""
    from worker.pogo import config, prompts, scraper, wordpress as wp_mod
    log: list[str] = []
    ev = item["ev"]
    big = item["big"]
    datum = fmt_datum(ev.get("start"), ev.get("end"))
    page_html = await scraper.fetch_event_html(ev.get("link") or "")
    info = scraper.extract_event_info(ev, page_html)
    base_html = base_topic_html(ev, info)
    log.append(f"EVENT: '{ev['name']}' ({datum}) - {'GROOT -> site-bericht (concept)' if big else 'klein -> forum-topic'}, "
               f"{len(info.get('raid_bosses', []))} boss(es), {len(info.get('sections', []))} secties gescrapet.")

    user_tmpl = prompts.ARTICLE_USER_TMPL if big else prompts.FORUM_USER_TMPL
    user_msg = user_tmpl.format(
        name=ev["name"], datum=datum, heading=ev.get("heading") or "-",
        content=base_html[:12000],
    )
    content_nl = ""
    try:
        response = await client.chat.complete_async(
            model=config.MODEL,
            messages=[
                {"role": "system", "content": prompts.SYSTEM_ARTICLE if big else prompts.SYSTEM_FORUM},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.3,
        )
        content_nl = _strip_fence(response.choices[0].message.content or "")
    except Exception as exc:  # noqa: BLE001 - vangnet: Engelse fallback
        log.append(f"MODEL: vertaling mislukt ({exc}); Engelse fallback gebruikt.")
    if not content_nl or ("<p" not in content_nl and "<!-- wp:" not in content_nl):
        content_nl = base_html
        log.append("MODEL: leeg/ongeldig antwoord; Engelse fallback gebruikt.")
    title = f"PKM GO {ev['name'].strip()} ({datum})"

    # --- counters voorbereiden (raid-/max-events: aparte reactie onder het topic) ---
    bosses = [str(b["name"]) for b in info.get("raid_bosses", [])]
    naam_l = (str(ev.get("name", "")) + " " + str(ev.get("eventType", ""))).lower()
    is_max = ("dynamax" in naam_l) or ("gigantamax" in naam_l) or ("max monday" in naam_l)
    if is_max and not bosses:
        m = re.match("^(?:Dynamax|Gigantamax) (.+?) (?:during|in) ", str(ev.get("name", "")), re.I)
        if m:
            bosses = [m.group(1)]
    do_count = bool(bosses) and (is_max or ev.get("eventType") in ("raid-battles", "raid-hour")) and not big

    wp = wp_mod.WordPress(log)
    try:
        if dry_run:
            log.append(f"DROOGLOOP: zou {'concept-bericht' if big else 'forum-topic'} '{title}' aanmaken "
                       f"({len(content_nl)} tekens).")
            if do_count:
                log.append(f"DROOGLOOP: zou counters-reactie onder het topic toevoegen "
                           f"({len(bosses)} boss(es): {', '.join(bosses[:3])}).")
            return {"log": log, "title": title, "big": big, "throttled": False}
        if big:
            post_id = await wp.create_draft_post(f"Pokemon GO: {ev['name'].strip()}", content_nl)
            if post_id:
                log.append(f"BERICHT: concept #{post_id} aangemaakt voor '{ev['name']}'.")
        else:
            forum_id = await wp.forum_id()
            topic_id = await wp.create_topic(forum_id, title, content_nl) if forum_id else 0
            if topic_id:
                log.append(f"TOPIC: #{topic_id} aangemaakt voor '{ev['name']}'.")
            if topic_id and do_count:
                from worker.pogo import counters as counters_mod
                counter_reply = await counters_mod.build_counter_reply(bosses, is_max)
                if counter_reply:
                    rid = await wp.create_reply(topic_id, counter_reply)
                    if rid:
                        log.append(f"REACTIE: counters-reactie #{rid} onder topic #{topic_id} "
                                   "(types: PokeAPI, aanraders: eigen lijst).")
        return {"log": log, "title": title, "big": big, "throttled": wp.throttled}
    finally:
        await wp.close()


@workflows.activity()
async def update_index(dry_run: bool, author_id: int) -> dict[str, Any]:
    """De gepinde agenda-index bijwerken (bestaand topic, in place)."""
    from worker.pogo import config, scraper, wordpress as wp_mod
    log: list[str] = []
    events = await scraper.fetch_events()
    wp = wp_mod.WordPress(log)
    try:
        if not author_id:
            me = await wp.me()
            if not me:
                return {"log": log}
            author_id = int(me["id"])
        topics = await wp.list_author_topics(author_id)
        posts = await wp.list_posts(author_id, "publish")

        items = []
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for ev in events:
            s, e = _parse_dt(ev.get("start")), _parse_dt(ev.get("end"))
            if not s or (e and e < now):
                continue
            loopt = bool(s <= now and e and now <= e)
            topic = wp_mod.find_topic_for_event(topics, ev["name"])
            if topic:
                items.append({"ev": ev, "start": s, "end": e, "loopt": loopt,
                              "link": str(topic.get("link", ""))})
                continue
            # Groot event zonder forum-topic: in de agenda zodra het
            # site-bericht gepubliceerd is (concept = nog niet tonen, dode link).
            if scraper.is_big_event(ev):
                post = wp_mod.find_post_for_event(posts, ev["name"])
                if post:
                    items.append({"ev": ev, "start": s, "end": e, "loopt": loopt,
                                  "link": str(post.get("link", "")), "artikel": True})
        items.sort(key=lambda it: (-(it["start"].year * 12 + it["start"].month), it["start"]))
        log.append(f"AGENDA: {len(items)} toekomstige/lopende events met een topic.")

        html_parts = [
            "<p>Dit is de agenda van alle Pokemon GO-events met een eigen topic op het forum, "
            "gegroepeerd per maand. Lopende events zijn in het groen aangeduid. "
            "De lijst wordt automatisch bijgewerkt.</p>"
        ]
        huidige = ""
        for it in items:
            maand = f"{MONTHS_NL[it['start'].month - 1]} {it['start'].year}"
            if maand != huidige:
                if huidige:
                    html_parts.append("</ul>")
                html_parts.append(f"<h3>{maand}</h3><ul>")
                huidige = maand
            d1 = f"{DAYS_NL[it['start'].weekday()]} {it['start'].day} {MONTHS_NL[it['start'].month - 1]}"
            d2 = f"{DAYS_NL[it['end'].weekday()]} {it['end'].day} {MONTHS_NL[it['end'].month - 1]}"
            datum = d1 if it["start"].date() == it["end"].date() else f"{d1} t/m {d2}"
            loopt = ' <strong class="hg-loopt-nu">&#9654; loopt nu</strong>' if it["loopt"] else ""
            artikel = ' <em>(site-bericht)</em>' if it.get("artikel") else ""
            html_parts.append(
                f'<li><strong>{datum}</strong> &ndash; '
                f'<a href="{it["link"]}">{it["ev"]["name"]}</a>{loopt}{artikel}</li>'
            )
        if huidige:
            html_parts.append("</ul>")
        content = "\n".join(html_parts)

        index = await wp.find_index_topic(author_id, topics)
        if index is None:
            ag = [str(tt.get("title", "")) for tt in topics if "agenda" in str(tt.get("title", "")).lower()]
            log.append(f"AGENDA-DEBUG: index niet gevonden; {len(topics)} topics van auteur; agenda-achtige titels: {ag}")
        if dry_run:
            log.append(f"DROOGLOOP: zou index-topic {config.INDEX_TITLE} "
                       f"{'bijwerken (#' + str(index['id']) + ')' if index else 'aanmaken'} met {len(items)} items.")
        elif index:
            current = await wp.get_topic_content(int(index["id"]))
            if current.strip() and current.strip() == content.strip():
                log.append("AGENDA: index al actueel, geen wijziging nodig.")
            else:
                ok = await wp.update_topic_content(int(index["id"]), content)
                log.append(f"AGENDA: index #{index['id']} bijgewerkt." if ok else "AGENDA: index-bijwerking mislukt.")
        else:
            log.append(f"AGENDA: geen index-topic gevonden op titel '{config.INDEX_TITLE}' - "
                       "bestaande (gepinde) index zoeken en titel in config overnemen.")
        return {"log": log, "throttled": wp.throttled}
    finally:
        await wp.close()


@workflows.activity(start_to_close_timeout=timedelta(hours=3))
async def wacht(seconden: int) -> dict[str, Any]:
    """Wachten (bv. 2u) zodat de host-REST-limiet (403) kan aflopen."""
    import asyncio
    await asyncio.sleep(seconden)
    return {"gewacht": seconden}


# ------------------------------------------------------------------ workflow

@workflows.workflow.define(name="pogo-event-pipeline")
class PogoEventPipeline:
    @workflows.workflow.entrypoint
    async def run(self, input: PipelineInput) -> PipelineReport:
        poging = 0
        while True:
            plan = await fetch_and_plan(input.dry_run)
            log: list[str] = list(plan.get("log", []))
            throttled = bool(plan.get("throttled"))
            report = PipelineReport()
            todo = plan.get("todo", [])
            if input.max_events and input.max_events > 0:
                todo = todo[: input.max_events]
            for item in todo:
                result = await process_event(item, input.dry_run)
                log.extend(result.get("log", []))
                throttled = throttled or bool(result.get("throttled"))
                if not input.dry_run:
                    joined = " ".join(result.get("log", []))
                    if result.get("big") and "BERICHT:" in joined:
                        report.new_drafts += 1
                    if not result.get("big") and "TOPIC:" in joined:
                        report.new_topics += 1
            idx = await update_index(input.dry_run, int(plan.get("author_id", 0) or 0))
            log.extend(idx.get("log", []))
            throttled = throttled or bool(idx.get("throttled"))
            report.log = log
            report.updated_index = any("AGENDA: index #" in r for r in report.log)
            if not throttled or input.dry_run or poging >= THROTTLE_MAX_RETRIES:
                if throttled and not input.dry_run:
                    report.log.append(
                        f"THROTTLED: 403 bleef aanhouden na {poging + 1} poging(en); run gestopt. "
                        "De volgende scheduled run pakt de rest op."
                    )
                break
            poging += 1
            report.log.append(
                f"THROTTLED: 403 (host-REST-limiet); wacht {THROTTLE_WACHT_SEC // 3600} uur en "
                f"herstart de run volledig (poging {poging + 1} van {THROTTLE_MAX_RETRIES + 1})."
            )
            await wacht(THROTTLE_WACHT_SEC)
        report.log.append("=== EINDE RUN ===")
        return report

"""WordPress-client voor hobbygamers.be via de hgpx-REST-brug.

Waarom een brug: bbPress stelt topics niet beschikbaar via wp/v2 (404). Op de
site draait daarom de Code Snippet "hgpx-bridge" met namespace hgpx/v1
(topics lijsten, topic aanmaken, inhoud bijwerken, concept-bericht, setup).
Authenticatie: application password van "Cox Cos News" (Basic auth).
"""

import asyncio
import base64
import re
from typing import Any

import httpx

from worker.pogo import config

UA = "HobbygamersPipeline/1.0 (hobbygamers.be event-pipeline)"


class WordPress:
    def __init__(self, log: list[str]):
        self.log = log
        if not config.WP_APP_PASSWORD:
            raise RuntimeError("HG_WP_APP_PASSWORD is niet ingesteld (workspace secret ontbreekt?)")
        token = base64.b64encode(f"{config.WP_USER}:{config.WP_APP_PASSWORD}".encode()).decode()
        self.client = httpx.AsyncClient(
            base_url=config.BASE_URL,
            timeout=30,
            headers={"user-agent": UA, "authorization": f"Basic {token}"},
        )
        self._setup: dict[str, Any] = {}
        self.throttled = False  # True zodra een call HTTP 403 krijgt (host-REST-limiet)

    async def close(self) -> None:
        await self.client.aclose()

    # ---------- basis ----------

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        if config.WP_CALL_DELAY > 0:
            await asyncio.sleep(config.WP_CALL_DELAY)
        r = await self.client.get(f"/wp-json/{path.lstrip('/')}", params=params or {})
        if r.status_code == 403:
            self.throttled = True
        return r

    async def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        if config.WP_CALL_DELAY > 0:
            await asyncio.sleep(config.WP_CALL_DELAY)
        r = await self.client.post(f"/wp-json/{path.lstrip('/')}", json=payload)
        if r.status_code == 403:
            self.throttled = True
        return r

    async def me(self) -> dict[str, Any] | None:
        r = await self._get("wp/v2/users/me", {"context": "edit"})
        if r.status_code != 200:
            self.log.append(f"FOUT: users/me gaf HTTP {r.status_code} - applicatiewachtwoord of gebruikersnaam checken.")
            return None
        return r.json()

    async def setup(self) -> dict[str, Any]:
        """hgpx/v1/setup: forum-id, categorie-id, auteur. Cache per WordPress-sessie."""
        if self._setup:
            return self._setup
        r = await self._get("hgpx/v1/setup")
        if r.status_code != 200:
            self.log.append(f"FOUT: hgpx/v1/setup gaf HTTP {r.status_code} - staat de brug-snippet actief?")
            return {}
        self._setup = r.json()
        if not self._setup.get("bbpress"):
            self.log.append("FOUT: brug meldt dat bbpress niet actief is.")
        return self._setup

    async def forum_id(self) -> int:
        s = await self.setup()
        return int(s.get("forum_id", 0) or 0)

    async def category_id(self) -> int:
        s = await self.setup()
        return int(s.get("category_id", 0) or 0)

    # ---------- forum-topics (via de brug) ----------

    async def list_author_topics(self, author_id: int) -> list[dict[str, Any]]:
        r = await self._get("hgpx/v1/topics", {"author_id": author_id})
        if r.status_code != 200:
            self.log.append(f"FOUT: hgpx/v1/topics gaf HTTP {r.status_code}.")
            return []
        return r.json().get("topics", [])

    async def create_topic(self, forum_id: int, title: str, content: str) -> int:
        r = await self._post("hgpx/v1/topic", {"title": title, "content": content, "forum_id": forum_id})
        if r.status_code not in (200, 201):
            self.log.append(f"FOUT: topic aanmaken gaf HTTP {r.status_code}: {r.text[:300]}")
            return 0
        return int(r.json()["id"])

    async def create_reply(self, topic_id: int, content: str) -> int:
        """Reactie onder een topic plaatsen (hgpx/v1/reply, bridge v1.1+)."""
        r = await self._post("hgpx/v1/reply", {"topic_id": topic_id, "content": content})
        if r.status_code not in (200, 201):
            self.log.append(f"FOUT: hgpx/v1/reply gaf HTTP {r.status_code}: {r.text[:200]}")
            return 0
        return int(r.json()["id"])

    async def get_topic_content(self, topic_id: int) -> str:
        r = await self._get("hgpx/v1/topic", {"id": topic_id})
        if r.status_code != 200:
            return ""
        return str(r.json().get("content", ""))

    async def update_topic_content(self, topic_id: int, content: str) -> bool:
        r = await self._post("hgpx/v1/topic-content", {"id": topic_id, "content": content})
        ok = r.status_code in (200, 201)
        if not ok:
            self.log.append(f"FOUT: topic #{topic_id} bijwerken gaf HTTP {r.status_code}: {r.text[:300]}")
        return ok

    # ---------- site-berichten (concept) ----------

    async def create_draft_post(self, title: str, content: str) -> int:
        payload: dict[str, Any] = {"title": title, "content": content}
        cat_id = await self.category_id()
        if cat_id:
            payload["category_id"] = cat_id
        r = await self._post("hgpx/v1/draft", payload)
        if r.status_code not in (200, 201):
            self.log.append(f"FOUT: concept-bericht aanmaken gaf HTTP {r.status_code}: {r.text[:300]}")
            return 0
        return int(r.json()["id"])

    # ---------- agenda-index ----------

    @staticmethod
    def _dash_norm(s: str) -> str:
        # HTML-entities (&amp;), en/em-dashes gelijkschakelen (v1.9-titel bevat beide)
        import html as _html
        return _html.unescape(str(s)).replace("\u2013", "-").replace("\u2014", "-").lower()

    async def list_posts(self, author_id: int, status: str = "publish") -> list[dict[str, Any]]:
        """Site-berichten van de auteur; status bv. 'publish', 'draft' of 'publish,draft'."""
        r = await self._get("wp/v2/posts", {
            "author": author_id, "per_page": 100, "status": status,
            "orderby": "date", "order": "desc",
        })
        if r.status_code != 200:
            self.log.append(f"FOUT: wp/v2/posts gaf HTTP {r.status_code}.")
            return []
        data = r.json()
        return data if isinstance(data, list) else []

    async def find_index_topic(self, author_id: int, topics: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        if topics is None:
            topics = await self.list_author_topics(author_id)
        target = self._dash_norm(config.INDEX_TITLE)
        for t in topics:
            title = t.get("title", "")
            if isinstance(title, dict):
                title = str(title.get("rendered", ""))
            if target in self._dash_norm(title):
                return t
        return None


def topic_key(name: str) -> str:
    """Normalisatie voor dedupe: 'PKM GO <naam> (<datum>)' uit v1.9 moet matchen.
    Eventnamen bevatten zelf soms een datum tussen haakjes, bv.
    '... (December 15, 2026)'; topic-titels worden bij de EERSTE '(' afgekapt,
    dus die haakjes moeten uit de key weg anders matcht nooit iets."""
    key = name.lower().strip()
    key = re.sub(r"^\s*pkm\s*go\s*", "", key)
    key = re.sub(r"\s*\([^)]*\d[^)]*\)", " ", key)
    key = re.sub(r"[^a-z0-9]", "", key)
    return key


def _plain_title(t: dict[str, Any]) -> str:
    """Topictitel als platte tekst: entities gedecodeerd, tags weg, 1 spatie, lowercase."""
    import html as _html
    title = t.get("title", "")
    if isinstance(title, dict):
        title = str(title.get("rendered", ""))
    title = _html.unescape(str(title))
    title = re.sub(r"<[^>]+>", "", title)
    return re.sub(r"\s+", " ", title).strip().lower()


def find_post_for_event(posts: list[dict[str, Any]], event_name: str) -> dict[str, Any] | None:
    """Gepubliceerd site-bericht zoeken dat bij een GROOT event hoort
    (draft-titel is letterlijk 'Pokemon GO: <naam>')."""
    needle = f"pokemon go: {str(event_name).strip().lower()}".strip()
    for p in posts:
        title = _plain_title(p)
        if title == needle or title.startswith(needle):
            return p
    return None


def find_topic_for_event(topics: list[dict[str, Any]], event_name: str) -> dict[str, Any] | None:
    """Topic zoeken dat bij een event hoort. Titels zijn 'PKM GO <naam> (<datum>)'
    waarin <naam> ZELF haakjes kan bevatten (bv. 'Tornadus (Therian Forme) ... Raid
    Hour') - daarom niet op de eerste '(' afknippen maar op de volledige naam
    matchen, gevolgd door einde of ' (' (de datum). HTML-entities (bv. &amp;)
    worden aan beide kanten gedecodeerd."""
    needle = f"pkm go {str(event_name).strip().lower()}".strip()
    for t in topics:
        title = _plain_title(t)
        if title == needle or title.startswith(needle + " ("):
            return t
    return None


def existing_topic_keys(topics: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map van genormaliseerde eventnaam -> topic (titel bevat 'PKM GO <naam> (...)')."""
    out: dict[str, dict[str, Any]] = {}
    for t in topics:
        title = t.get("title", "")
        if isinstance(title, dict):
            title = str(title.get("rendered", ""))
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(title))).strip()
        key = topic_key(plain.split(" (")[0])
        if key:
            out.setdefault(key, t)
    return out

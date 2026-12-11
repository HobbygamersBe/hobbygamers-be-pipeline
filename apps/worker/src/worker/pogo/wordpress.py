"""WordPress REST API-client voor hobbygamers.be (bbPress-forum + berichten).

Authenticatie: application password van "Cox Cos News" (Basic auth).
De workflow post berichten ALS CONCEPT; forum-topics rechtstreeks gepubliceerd,
precies zoals de PHP-snippet dat deed.
"""

from __future__ import annotations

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

    async def close(self) -> None:
        await self.client.aclose()

    # ---------- basis ----------

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        return await self.client.get(f"/wp-json/{path.lstrip('/')}", params=params or {})

    async def _post(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        return await self.client.post(f"/wp-json/{path.lstrip('/')}", json=payload)

    async def me(self) -> dict[str, Any] | None:
        r = await self._get("wp/v2/users/me", {"context": "edit"})
        if r.status_code != 200:
            self.log.append(f"FOUT: users/me gaf HTTP {r.status_code} - applicatiewachtwoord of gebruikersnaam checken.")
            return None
        return r.json()

    async def forum_id(self) -> int:
        r = await self._get("wp/v2/forums", {"slug": config.FORUM_SLUG})
        if r.status_code == 200:
            data = r.json()
            if data:
                return int(data[0]["id"])
        self.log.append(f"FOUT: forum '{config.FORUM_SLUG}' niet via REST gevonden (HTTP {r.status_code}).")
        return 0

    async def category_ids(self) -> list[int]:
        """Categorie voor grote-event-berichten (expliciet meegeven: zonder categorie
        krijgt een REST-post automatisch de defaultcategorie, zo geleerd in nov. 2026)."""
        if not config.CATEGORY_SLUG:
            return []
        r = await self._get("wp/v2/categories", {"slug": config.CATEGORY_SLUG})
        if r.status_code == 200:
            data = r.json()
            if data:
                return [int(data[0]["id"])]
        self.log.append(f"WARSCHUWING: categorie '{config.CATEGORY_SLUG}' niet gevonden; bericht krijgt defaultcategorie.")
        return []

    # ---------- forum-topics ----------

    async def list_author_topics(self, author_id: int, per_page: int = 100) -> list[dict[str, Any]]:
        """Alle topics van de nieuwsauteur (dedupe + agenda-materiaal)."""
        topics: list[dict[str, Any]] = []
        page = 1
        while True:
            r = await self._get("wp/v2/topics", {
                "author": author_id, "per_page": per_page, "page": page,
                "_fields": "id,title,link,date,status",
                "orderby": "date", "order": "desc",
            })
            if r.status_code != 200:
                if page == 1:
                    self.log.append(f"FOUT: topics ophalen gaf HTTP {r.status_code} (bbPress REST beschikbaar?).")
                break
            batch = r.json()
            topics.extend(batch)
            if len(batch) < per_page:
                break
            page += 1
        return topics

    async def create_topic(self, forum_id: int, title: str, content: str) -> int:
        payload: dict[str, Any] = {
            "title": title,
            "content": content,
            "status": "publish",
            "meta": {"bbp_forum_id": forum_id},
        }
        r = await self._post("wp/v2/topics", payload)
        if r.status_code not in (200, 201):
            self.log.append(f"FOUT: topic aanmaken gaf HTTP {r.status_code}: {r.text[:300]}")
            return 0
        return int(r.json()["id"])

    # ---------- site-berichten (concept) ----------

    async def create_draft_post(self, title: str, content: str) -> int:
        payload: dict[str, Any] = {"title": title, "content": content, "status": "draft"}
        cats = await self.category_ids()
        if cats:
            payload["categories"] = cats
        r = await self._post("wp/v2/posts", payload)
        if r.status_code not in (200, 201):
            self.log.append(f"FOUT: concept-bericht aanmaken gaf HTTP {r.status_code}: {r.text[:300]}")
            return 0
        return int(r.json()["id"])

    # ---------- agenda-index ----------

    async def find_index_topic(self, author_id: int) -> dict[str, Any] | None:
        r = await self._get("wp/v2/topics", {"search": config.INDEX_TITLE, "per_page": 20})
        if r.status_code != 200:
            return None
        for t in r.json():
            if config.INDEX_TITLE.lower() in str(t.get("title", {}).get("rendered", "")).lower():
                return t
        return None

    async def update_topic_content(self, topic_id: int, content: str) -> bool:
        r = await self.client.post(f"/wp-json/wp/v2/topics/{topic_id}", json={"content": content})
        ok = r.status_code in (200, 201)
        if not ok:
            self.log.append(f"FOUT: topic #{topic_id} bijwerken gaf HTTP {r.status_code}: {r.text[:300]}")
        return ok


def topic_key(name: str) -> str:
    """Normalisatie voor dedupe: 'PKM GO <naam> (<datum>)' uit v1.9 moet matchen."""
    key = name.lower().strip()
    key = re.sub(r"^\s*pkm\s*go\s*", "", key)
    key = re.sub(r"[^a-z0-9]", "", key)
    return key


def existing_topic_keys(topics: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map van genormaliseerde eventnaam -> topic (titel bevat 'PKM GO <naam> (...)')."""
    out: dict[str, dict[str, Any]] = {}
    for t in topics:
        title = str(t.get("title", {}).get("rendered", ""))
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title)).strip()
        key = topic_key(plain.split(" (")[0])
        if key:
            out.setdefault(key, t)
    return out

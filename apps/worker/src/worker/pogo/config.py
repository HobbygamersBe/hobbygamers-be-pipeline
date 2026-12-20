"""Instellingen van de Hobbygamers Pokemon GO-pipeline (omgevingsvariabelen)."""

import os

BASE_URL = os.environ.get("HG_WP_BASE_URL", "https://hobbygamers.be").rstrip("/")
WP_USER = os.environ.get("HG_WP_USER", "Cox Cos News")
WP_APP_PASSWORD = os.environ.get("HG_WP_APP_PASSWORD", "")
FORUM_SLUG = os.environ.get("HG_WP_FORUM_SLUG", "pokemon-go")
# Categorie voor grote-event-berichten: "Belangrijk GO nieuws" (zonder categorie
# krijgt een REST-post automatisch de defaultcategorie "ad", les uit nov. 2026).
CATEGORY_SLUG = os.environ.get("HG_WP_CATEGORY_SLUG", "belangrijk-go-nieuws")
MODEL = os.environ.get("HG_MODEL", "mistral-small-latest")
# Beleefdheidspauze (seconden) tussen WordPress REST-calls: smeert bursts uit
# zodat de host-limiet (403 bij te veel authed calls kort na elkaar) niet aanslaat.
WP_CALL_DELAY = float(os.environ.get("HG_WP_CALL_DELAY", "1.0"))

EVENTS_URL = "https://raw.githubusercontent.com/bigfoott/ScrapedDuck/data/events.json"

# Events tot X dagen vooraf worden opgepakt (zelfde venster als de PHP-snippet v1.9).
WINDOW_DAYS = int(os.environ.get("HG_WINDOW_DAYS", "14"))
# Spreiding: max. nieuwe topics/berichten per kalenderdag (telt mee met wat de
# PHP-snippet al plaatste; na de overgang is de workflow de enige poster).
MAX_NEW_PER_DAY = int(os.environ.get("HG_MAX_NEW_PER_DAY", "2"))

# Titel van de gepinde agenda-index (zelfde als de bestaande uit v1.9).
INDEX_TITLE = "Pokemon GO \u2013 events & agenda"  # en dash, identiek aan het bestaande gepinde v1.9-topic

# Grote events: eventType of naam-patronen (Community Days, seizoenen,
# GO Fest-achtigen). Alles wat niet matched = klein event (forum-topic).
BIG_EVENT_TYPES = {"community-day", "season"}
BIG_NAME_PATTERNS = (
    "community day", "communityday",
    "season", "seizoen",
    "go fest", "gofest", "go tour", "gotour",
    "grand event",
)
# Daarnaast: events die langer dan dit aantal dagen lopen zijn ook "groot" (seizoenen-achtigen).
BIG_MIN_DURATION_DAYS = 14

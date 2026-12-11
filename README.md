# Hobbygamers.be - Pokemon GO event-pipeline

Automatische, Nederlandstalige Pokemon GO-eventpirplijn voor [hobbygamers.be](https://hobbygamers.be),
draaiend als **Mistral Workflow** (managed deployment, dagelijks schema).

## Wat het doet
- Haalt `events.json` op (ScrapedDuck / LeekDuck.com) + de LeekDuck-eventpagina per event.
- **Kleine events**: Nederlands forum-topic in het Pokemon GO-forum (auteur: Cox Cos News),
  vertaald en aangevuld door een Mistral-model.
- **Grote events** (Community Days, seizoenen, GO Fest-achtigen): volwaardig Nederlands
  site-bericht **als concept** in Gutenberg-blokken.
- Houdt de gepinde agenda-index bij (bestaand topic, in place bijgewerkt).
- **Droogloop-modus** (`dry_run: true`, de standaard): alles wordt verwerkt en gelogd,
  maar er wordt NIETS gepost. Elke run eindigt met een leesbaar lograpport.

## Structuur
```
apps/worker/src/worker/
  entrypoints/worker.py        # worker-startpunt (managed deployment)
  workflows/pogo_events.py    # de workflow + activities
  pogo/
    config.py                 # alle instellingen (env-variabelen)
    scraper.py                # ScrapedDuck JSON + LeekDuck-secties (poort van de PHP-snippet v1.9)
    wordpress.py              # WordPress REST API (forum-topics, concept-berichten, agenda)
    prompts.py                # prompt-sjablonen voor vertaling/aanvulling (huisstijl hobbygamers.be)
deploy/docker/Dockerfile.worker
```

## Benodigde secrets / omgevingsvariabelen
| Variabele | Waarde |
|---|---|
| `HG_WP_APP_PASSWORD` | WordPress application password van "Cox Cos News" (workspace secret, NOOIT committen) |
| `HG_WP_BASE_URL` | `https://hobbygamers.be` |
| `HG_WP_USER` | `Cox Cos News` |
| `HG_WP_FORUM_SLUG` | `pokemon-go` |
| `HG_WP_CATEGORY_SLUG` | WP-categorie voor grote-event-berichten (optioneel) |
| `HG_MODEL` | `mistral-small-latest` |

## Handmatige run (droogloop)
```
POST /v1/workflows/pogo-event-pipeline/execute
{ "input": { "dry_run": true } }
```

## Credits
Eventdata: [LeekDuck.com](https://leekduck.com), verzameld door
[ScrapedDuck](https://github.com/bigfoott/ScrapedDuck). Pipeline: hobbygamers.be.

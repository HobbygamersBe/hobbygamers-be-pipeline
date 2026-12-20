"""Raid-/Dynamax-counters: volledig berekend, geen AI-feiten.

Boss-types komen van PokeAPI (pokeapi.co, Engelse namen, zelfde als LeekDuck
gebruikt). De type-tabel is de klassieke gen-6+ chart (2x / 0.5x / 0x): dat is
de ranking die alle counter-gidsen hanteren. De aanbevolen aanvallers + moves
staan in ATTACKERS_BY_TYPE: een door hobbygamers samengestelde lijst van
bewezen sterke raid-aanvallers. Onderhoud: af en toe nieuwe top-aanvallers
bijzetten (alleen in deze tabel, de rest van de code blijft onaangeroerd).
"""

import re

import httpx

POKEAPI = "https://pokeapi.co/api/v2/pokemon/"

# attack-type -> { defender-type -> multiplier }; ontbrekende combinaties zijn 1x
CHART = {
    "normal": {"rock": 0.5, "steel": 0.5, "ghost": 0.0},
    "fire": {"grass": 2.0, "ice": 2.0, "bug": 2.0, "steel": 2.0,
             "fire": 0.5, "water": 0.5, "rock": 0.5, "dragon": 0.5},
    "water": {"fire": 2.0, "ground": 2.0, "rock": 2.0,
              "water": 0.5, "grass": 0.5, "dragon": 0.5},
    "electric": {"water": 2.0, "flying": 2.0,
                 "electric": 0.5, "grass": 0.5, "dragon": 0.5, "ground": 0.0},
    "grass": {"water": 2.0, "ground": 2.0, "rock": 2.0,
              "fire": 0.5, "grass": 0.5, "poison": 0.5, "flying": 0.5,
              "bug": 0.5, "dragon": 0.5, "steel": 0.5},
    "ice": {"grass": 2.0, "ground": 2.0, "flying": 2.0, "dragon": 2.0,
            "fire": 0.5, "water": 0.5, "ice": 0.5, "steel": 0.5},
    "fighting": {"normal": 2.0, "ice": 2.0, "rock": 2.0, "dark": 2.0, "steel": 2.0,
                 "poison": 0.5, "flying": 0.5, "psychic": 0.5, "bug": 0.5,
                 "fairy": 0.5, "ghost": 0.0},
    "poison": {"grass": 2.0, "fairy": 2.0,
               "poison": 0.5, "ground": 0.5, "rock": 0.5, "ghost": 0.5, "steel": 0.0},
    "ground": {"fire": 2.0, "electric": 2.0, "poison": 2.0, "rock": 2.0, "steel": 2.0,
               "grass": 0.5, "bug": 0.5, "flying": 0.0},
    "flying": {"grass": 2.0, "fighting": 2.0, "bug": 2.0,
               "electric": 0.5, "rock": 0.5, "steel": 0.5},
    "psychic": {"fighting": 2.0, "poison": 2.0,
                "psychic": 0.5, "steel": 0.5, "dark": 0.0},
    "bug": {"grass": 2.0, "psychic": 2.0, "dark": 2.0,
            "fire": 0.5, "fighting": 0.5, "poison": 0.5, "flying": 0.5,
            "ghost": 0.5, "steel": 0.5, "fairy": 0.5},
    "rock": {"fire": 2.0, "ice": 2.0, "flying": 2.0, "bug": 2.0,
             "fighting": 0.5, "ground": 0.5, "steel": 0.5},
    "ghost": {"psychic": 2.0, "ghost": 2.0, "normal": 0.0, "dark": 0.5},
    "dragon": {"dragon": 2.0, "steel": 0.5, "fairy": 0.0},
    "dark": {"psychic": 2.0, "ghost": 2.0,
             "fighting": 0.5, "dark": 0.5, "fairy": 0.5},
    "steel": {"ice": 2.0, "rock": 2.0, "fairy": 2.0,
              "fire": 0.5, "water": 0.5, "electric": 0.5, "steel": 0.5},
    "fairy": {"fighting": 2.0, "dragon": 2.0, "dark": 2.0,
              "fire": 0.5, "poison": 0.5, "steel": 0.5},
}

# Vorm-tokens -> PokeAPI-suffix. 'shadow', 'forme', 'form' en 'of' vallen weg
# (shadow-bosses hebben dezelfde types als de basisvorm).
_FORM_SUFFIX = {
    "mega": "-mega", "alolan": "-alola", "galarian": "-galar", "hisuian": "-hisui",
    "therian": "-therian", "incarnate": "-incarnate", "origin": "-origin",
    "primal": "-primal", "gmax": "-gmax", "gigantamax": "-gmax",
    "white": "-white", "black": "-black", "x": "-x", "y": "-y",
    "shadow": "", "forme": "", "form": "", "of": "",
}

# Beste aanvallers per type (naam, fast move, charged move).
# Samengestelde lijst van hobbygamers.be; bewust compact en onderhoudbaar.
ATTACKERS_BY_TYPE = {
    "fighting": [("Conkeldurr", "Counter", "Dynamic Punch"), ("Machamp", "Counter", "Dynamic Punch"),
                 ("Lucario", "Counter", "Aura Sphere"), ("Blaziken", "Counter", "Focus Blast"),
                 ("Terrakion", "Double Kick", "Sacred Sword"), ("Keldeo", "Low Kick", "Sacred Sword")],
    "flying": [("Rayquaza", "Air Slash", "Hurricane"), ("Moltres", "Wing Attack", "Sky Attack"),
               ("Yveltal", "Gust", "Hurricane"), ("Staraptor", "Wing Attack", "Brave Bird"),
               ("Togekiss", "Air Slash", "Aerial Ace")],
    "poison": [("Roserade", "Poison Jab", "Sludge Bomb"), ("Gengar", "Lick", "Sludge Bomb"),
               ("Victreebel", "Acid", "Sludge Bomb"), ("Nidoking", "Poison Jab", "Sludge Wave"),
               ("Salazzle", "Poison Jab", "Sludge Bomb")],
    "ground": [("Groudon", "Dragon Tail", "Precipice Blades"), ("Garchomp", "Mud Shot", "Earth Power"),
               ("Excadrill", "Mud-Slap", "Scorching Sands"),
               ("Landorus (Therian Forme)", "Mud Shot", "Earth Power"),
               ("Rhyperior", "Mud-Slap", "Earthquake")],
    "rock": [("Rampardos", "Smack Down", "Rock Slide"), ("Rhyperior", "Smack Down", "Rock Wrecker"),
             ("Terrakion", "Smack Down", "Rock Slide"), ("Gigalith", "Smack Down", "Rock Slide"),
             ("Tyranitar", "Smack Down", "Stone Edge")],
    "bug": [("Scizor", "Fury Cutter", "X-Scissor"), ("Genesect", "Fury Cutter", "X-Scissor"),
            ("Yanmega", "Bug Bite", "Bug Buzz"), ("Escavalier", "Bug Bite", "X-Scissor"),
            ("Vikavolt", "Bug Bite", "Bug Buzz")],
    "ghost": [("Giratina (Origin Forme)", "Shadow Claw", "Shadow Ball"),
              ("Chandelure", "Hex", "Shadow Ball"), ("Gengar", "Lick", "Shadow Ball"),
              ("Dragapult", "Hex", "Shadow Ball"), ("Blacephalon", "Hex", "Shadow Ball")],
    "steel": [("Metagross", "Bullet Punch", "Meteor Mash"), ("Dialga", "Metal Claw", "Iron Head"),
              ("Duraludon", "Metal Claw", "Flash Cannon"), ("Melmetal", "Thunder Shock", "Flash Cannon"),
              ("Cobalion", "Metal Claw", "Iron Head")],
    "fire": [("Reshiram", "Fire Fang", "Fusion Flare"), ("Charizard", "Fire Spin", "Blast Burn"),
             ("Blaziken", "Fire Spin", "Blast Burn"), ("Volcarona", "Fire Spin", "Overheat"),
             ("Entei", "Fire Fang", "Flamethrower")],
    "water": [("Kyogre", "Waterfall", "Hydro Pump"), ("Swampert", "Water Gun", "Hydro Cannon"),
              ("Greninja", "Water Shuriken", "Hydro Cannon"), ("Gyarados", "Waterfall", "Hydro Pump"),
              ("Feraligatr", "Waterfall", "Hydro Cannon")],
    "grass": [("Sceptile", "Bullet Seed", "Frenzy Plant"), ("Tangrowth", "Vine Whip", "Power Whip"),
              ("Rillaboom", "Razor Leaf", "Grass Knot"), ("Zarude", "Vine Whip", "Power Whip"),
              ("Roserade", "Razor Leaf", "Grass Knot")],
    "electric": [("Xurkitree", "Thunder Shock", "Thunderbolt"), ("Zekrom", "Charge Beam", "Fusion Bolt"),
                 ("Electivire", "Thunder Shock", "Thunderbolt"), ("Magnezone", "Spark", "Wild Charge"),
                 ("Raikou", "Thunder Shock", "Wild Charge")],
    "psychic": [("Mewtwo", "Confusion", "Psystrike"), ("Latios", "Zen Headbutt", "Luster Purge"),
                ("Alakazam", "Confusion", "Psychic"), ("Espeon", "Confusion", "Psychic"),
                ("Solgaleo", "Zen Headbutt", "Psychic")],
    "ice": [("Mamoswine", "Powder Snow", "Avalanche"), ("Weavile", "Ice Shard", "Avalanche"),
            ("Glaceon", "Frost Breath", "Icy Wind"), ("Kyurem", "Dragon Breath", "Blizzard"),
            ("Darmanitan (Galarian)", "Ice Shard", "Avalanche")],
    "dragon": [("Rayquaza", "Dragon Tail", "Outrage"), ("Salamence", "Dragon Tail", "Outrage"),
               ("Dragonite", "Dragon Tail", "Outrage"), ("Palkia", "Dragon Tail", "Draco Meteor"),
               ("Garchomp", "Dragon Tail", "Outrage"), ("Dialga", "Dragon Breath", "Draco Meteor")],
    "dark": [("Tyranitar", "Bite", "Crunch"), ("Hydreigon", "Bite", "Dark Pulse"),
             ("Yveltal", "Snarl", "Dark Pulse"), ("Darkrai", "Snarl", "Dark Pulse"),
             ("Weavile", "Snarl", "Foul Play")],
    "fairy": [("Gardevoir", "Charm", "Dazzling Gleam"), ("Togekiss", "Charm", "Dazzling Gleam"),
              ("Sylveon", "Charm", "Dazzling Gleam"), ("Primarina", "Charm", "Moonblast"),
              ("Granbull", "Charm", "Play Rough"), ("Xerneas", "Tackle", "Moonblast")],
}

_TYPE_CACHE = {}


def to_slug(name):
    words = re.sub("[^a-z0-9 ]", " ", name.lower()).split()
    core = []
    mods = []
    for w in words:
        s = _FORM_SUFFIX.get(w)
        if s is not None:
            if s and s not in mods:
                mods.append(s)
        else:
            core.append(w)
    slug = "-".join(core)
    for m in mods:
        slug = slug + m
    return slug


async def fetch_types(name):
    key = str(name).strip().lower()
    if key in _TYPE_CACHE:
        return _TYPE_CACHE[key]
    async with httpx.AsyncClient(timeout=15) as client:
        for basis in (key, key.split("(")[0]):
            slug = to_slug(basis)
            if not slug or slug.startswith("-"):
                continue
            try:
                r = await client.get(POKEAPI + slug)
            except Exception:
                break
            if r.status_code == 200:
                try:
                    types = tuple(str(t["type"]["name"]) for t in r.json().get("types", []))
                except Exception:
                    types = ()
                if types:
                    _TYPE_CACHE[key] = types
                    return types
    _TYPE_CACHE[key] = None
    return None


def weaknesses(def_types):
    """Aanvalstypes waar de boss zwak voor is, sterkste eerst."""
    out = []
    for atk in CHART:
        m = 1.0
        for d in def_types:
            m = m * CHART[atk].get(d, 1.0)
        if m > 1.0:
            out.append((m, atk))
    out.sort(key=lambda x: (-x[0], x[1]))
    return [t for _, t in out]


def counters_for(def_types, limit=6):
    """Top-aanraders: 4 uit het sterkste zwakke type, 2 uit het tweede, 1 uit het derde."""
    per_type = (4, 2, 1)
    seen = set()
    picks = []
    weak = weaknesses(def_types)
    for i, t in enumerate(weak[:3]):
        for entry in ATTACKERS_BY_TYPE.get(t, [])[: per_type[i]]:
            if entry[0] in seen:
                continue
            seen.add(entry[0])
            picks.append((entry, t))
            if len(picks) >= limit:
                return picks
    return picks


async def build_counter_reply(bosses, is_max=False):
    """NL-reactie met counters per boss (max 3 bosses); None als er niets bruikbaars is."""
    blocks = []
    for boss in list(bosses)[:3]:
        t = await fetch_types(boss)
        if not t:
            blocks.append(
                "<p><em>Voor " + str(boss) + " konden de types niet worden opgezocht "
                "(PokeAPI onbereikbaar of vorm niet herkend); check een actuele counter-gids.</em></p>"
            )
            continue
        weak = weaknesses(t)
        picks = counters_for(t)
        if not weak or not picks:
            continue
        zwak = ", ".join(weak[:3])
        kop = ("Counters tegen <strong>" + str(boss) + "</strong> (" + "/".join(t)
               + "; zwak voor <strong>" + zwak + "</strong>):")
        items = "".join(
            "<li>" + n + " (" + fast + " + " + charged + ", " + soort + ")</li>"
            for (n, fast, charged), soort in picks
        )
        blocks.append("<p>" + kop + "</p><ul>" + items + "</ul>")
    if not blocks:
        return None
    if is_max:
        intro = ("Deze counters zijn berekend uit de type-zwaktes van de boss. "
                 "In Dynamax- en Gigantamax-gevechten gelden dezelfde zwaktes; let erop dat je "
                 "alleen Pokemon kunt inzetten die zelf kunnen Dynamaxen.")
    else:
        intro = ("Deze counters zijn berekend uit de type-zwaktes van de boss. "
                 "Neem voor zware raids een team met zoveel mogelijk van deze aanvallers en "
                 "kijk of je ze met dezelfde aanvallen kunt uitrusten.")
    footer = ('<p class="hg-bron-regel"><em>Types via PokeAPI; de aanraders zijn een samengestelde '
              'lijst van hobbygamers.be. Bij twijfel raadpleeg je altijd een actuele counter-gids.</em></p>')
    return "<p>" + intro + "</p>" + "".join(blocks) + footer

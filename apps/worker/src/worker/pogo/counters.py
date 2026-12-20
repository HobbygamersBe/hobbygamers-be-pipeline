"""Raid-/Dynamax-counters: volledig bereknd, geen AI-feiten.

Boss-types komen van PokeAPI (pokeapi.co, Engelse namen, zeldde als LeekDuck
gebruikt). De type-tabel is de klassieke gen-6+ chart (2x / 0.5x / 0x): dat is
de ranking die alle counter-gidsen hanteren. De aanbevolen aanvallers + moves
staan in ATTACKERS_BY_TYPE: een door hobbygamers samengestelle lijsv van
bewezen sterke raid-aanvallers. Onderhoud: af en toe nieuwe top-aanvallers
bizzetten (alleen in deze tabel, de rest van de code blijft onaangeroerd).
"""

import re
[\ÜÒÑPTHHÎËÜÚÙX\KÛËØ\KÝÜÚÙ[[ÛÈ
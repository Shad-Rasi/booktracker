"""Zuschaltbare Funktionen: jeder Nutzer entscheidet, wie umfangreich die App für ihn ist.

Neue Funktion hinzufügen: hier eintragen (Schlüssel, Icon, Standard) und in translations.py
'feature_<schlüssel>_title' / 'feature_<schlüssel>_desc' ergänzen. Abfragen mit ist_aktiv().
Gespeichert wird nur, was der Nutzer umgestellt hat (Tabelle user_features); alles andere
gilt mit dem Standardwert – neue Funktionen erscheinen dadurch automatisch richtig.
"""
from dataclasses import dataclass

import database


@dataclass(frozen=True)
class Funktion:
    schluessel: str
    icon: str
    standard: bool
    route: str | None = None   # Seite im Menü, die mit der Funktion ein-/ausgeblendet wird


FUNKTIONEN = [
    Funktion('authors', 'people', True, '/authors'),
    Funktion('series', 'layers', True, '/series'),
    Funktion('genres', 'local_offer', True, '/genres'),
    Funktion('statistics', 'trending_up', True, '/statistics'),
    Funktion('calendar', 'calendar_month', True, '/calendar'),
    Funktion('quick_log', 'bookmark_add', True),
    Funktion('suggestion', 'casino', False),
    Funktion('wishlist', 'favorite_border', False, '/wishlist'),
]
_NACH_SCHLUESSEL = {f.schluessel: f for f in FUNKTIONEN}
_NACH_ROUTE = {f.route: f.schluessel for f in FUNKTIONEN if f.route}


def aktive(user_id):
    """{schlüssel: an/aus} für alle Funktionen dieses Nutzers."""
    gespeichert = database.lade_user_features(user_id)
    return {f.schluessel: gespeichert.get(f.schluessel, f.standard) for f in FUNKTIONEN}


def ist_aktiv(schluessel, user_id):
    if schluessel not in _NACH_SCHLUESSEL:
        raise KeyError(f"Unbekannte Funktion: {schluessel}")
    return aktive(user_id)[schluessel]


def route_aktiv(route, aktiv):
    """Ist die Menü-Seite unter `route` sichtbar? Seiten ohne Schalter immer."""
    schluessel = _NACH_ROUTE.get(route)
    return schluessel is None or aktiv[schluessel]


def setzen(user_id, schluessel, wert):
    if schluessel not in _NACH_SCHLUESSEL:
        raise KeyError(f"Unbekannte Funktion: {schluessel}")
    database.speichere_user_feature(user_id, schluessel, bool(wert))

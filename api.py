from fastapi import APIRouter, Security, HTTPException, status
from fastapi.security.api_key import APIKeyHeader
import os
import secrets
import database

router = APIRouter(prefix="/api/v1", tags=["Home Assistant"])

# Der An/Aus-Schalter wird in der DB (Tabelle app_settings) gespeichert,
# damit er einen Neustart bzw. ein Container-Update übersteht.
API_SETTING_KEY = 'api_aktiv'


def ist_api_aktiv() -> bool:
    return database.lade_app_setting(API_SETTING_KEY, '0') == '1'


def setze_api_aktiv(aktiv: bool):
    database.speichere_app_setting(API_SETTING_KEY, '1' if aktiv else '0')

# =========================================================================
# API-KEY SCHUTZ FÜR AUTHELIA-BYPASS
# =========================================================================
# Definiert den Header-Namen. HA muss diesen mitschicken.
API_KEY_NAME = "X-Booktracker-Token"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)

# Holt das erwartete Token aus den Umgebungsvariablen deines Containers
# Falls nicht gesetzt, ist das Standard-Passwort 'change_me_in_production'
EXPECTED_API_KEY = os.getenv("BOOKTRACKER_API_KEY", "")

async def get_api_key(api_key: str = Security(api_key_header)):
    # WENN ein Key im Container hinterlegt wurde, MUSS er matchen
    if EXPECTED_API_KEY:
        # compare_digest: Vergleich in konstanter Zeit (schützt vor Timing-Angriffen)
        if api_key and secrets.compare_digest(api_key.encode(), EXPECTED_API_KEY.encode()):
            return api_key
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Ungültiger oder fehlender API-Key (X-Booktracker-Token)"
        )
    # WENN kein Key hinterlegt ist (lokales Heimnetz), einfach durchwinken
    return None
# =========================================================================


@router.get("/stats")
async def get_stats(api_key: str = Security(get_api_key)):
    """Holt die Buchstatistiken, wenn die API global aktiviert ist."""
    
    # HIER DIE PRÜFUNG: Wenn False, kommt keiner durch
    if not ist_api_aktiv():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API ist in den Einstellungen deaktiviert."
        )
    
    # 1. Alle registrierten User sauber aus der DB holen
    user_liste = database.lade_alle_user() 

    user_daten = {}
    gesamt_buecher_set = set()

    # 2. Schleife über jeden User, um den "Userteil" zu berechnen
    for u_id, u_name in user_liste:
        rows = database.lade_buecher_aus_db(u_id)

        reading_books = []
        last_finished_book = "Keines"

        for r in rows:
            # Für die globale Zählung merken
            gesamt_buecher_set.add(r['id'])
            if r['status'] == 'READING':
                reading_books.append(r['title'])

        # Gelesen = abgeschlossene Durchgänge (zweimal gelesen zählt doppelt), sortiert nach Enddatum
        beendete = database.lade_durchgaenge_fuer_user(u_id, nur_gelesen=True)
        read_books_count = len(beendete)
        if beendete:
            beendete.sort(key=lambda d: d['finished_at'] or "0000-00-00")
            last_finished_book = beendete[-1]['title']

        # Den Userteil für diesen spezifischen User befüllen
        user_daten[u_name.lower()] = {
            "currently_reading": reading_books,
            "books_read": read_books_count,
            "last_finished_book": last_finished_book
        }

    # 3. Das finale JSON-Format zusammenbauen
    return {
        "general": {
            "status": "online",
            "books_total": len(gesamt_buecher_set),
            "users_count": len(user_liste)
        },
        "users": user_daten
    }
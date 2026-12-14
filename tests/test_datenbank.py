"""Datenbank-Logik ohne Oberfläche: Migrationen, Mehrnutzer-Sichtbarkeit, Lesestatus, ISBN."""
import glob
import os
import sqlite3
import time
from datetime import datetime

import pytest

HEUTE = datetime.now().strftime('%Y-%m-%d')


# --------------------------------------------------------------------------- Migrationen

ALTES_SCHEMA = [
    """CREATE TABLE books (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, subtitle TEXT, author TEXT,
       translator TEXT, narrator TEXT, illustrator TEXT, editor TEXT, isbn_13 TEXT UNIQUE, isbn_10 TEXT,
       publisher TEXT, published_date TEXT, language TEXT, description TEXT, pages INTEGER DEFAULT 0,
       special BOOLEAN DEFAULT FALSE, is_series BOOLEAN DEFAULT FALSE, series_name TEXT,
       series_number INTEGER DEFAULT 0, location_id INTEGER, ownership TEXT DEFAULT 'OWNED',
       format TEXT DEFAULT 'PHYSICAL', quantity INTEGER DEFAULT 1)""",
    """CREATE TABLE user_settings (user_id INTEGER PRIMARY KEY, view_mode TEXT DEFAULT 'grid',
       dark_mode BOOLEAN DEFAULT 0, vorschlag_aktiv BOOLEAN DEFAULT 1)""",
    "INSERT INTO books (title, isbn_13) VALUES ('Alt 1', '')",
    "INSERT INTO books (title, isbn_13) VALUES ('Alt 2', '  ')",
]


@pytest.fixture
def alte_db(tmp_path, monkeypatch):
    """Datenbank im Stand vor dem Migrationssystem (user_version 0)."""
    monkeypatch.chdir(tmp_path)
    os.makedirs('data')
    con = sqlite3.connect('data/database.db')
    for sql in ALTES_SCHEMA:
        con.execute(sql)
    con.commit()
    con.close()
    import database
    return database


def test_migration_alter_datenbank(alte_db):
    alte_db.init_db()
    with alte_db.get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == alte_db.MIGRATIONEN[-1][0]
        assert c.execute("SELECT COUNT(*) FROM books WHERE isbn_13 IS NULL").fetchone()[0] == 2
        assert 'api_priority' in [r['name'] for r in c.execute("PRAGMA table_info(user_settings)")]
    sicherungen = glob.glob('data/backups/database_vor_v*.db')
    assert len(sicherungen) == 1, "vor der Migration wird genau eine Sicherung angelegt"
    s = sqlite3.connect(sicherungen[0])
    assert s.execute("PRAGMA user_version").fetchone()[0] == 0, "Sicherung enthält den Stand VOR der Migration"
    s.close()

    alte_db.init_db()
    assert len(glob.glob('data/backups/*.db')) == 1, "zweiter Start: keine erneute Migration"


def test_fehlerhafte_migration_wird_zurueckgerollt(alte_db, monkeypatch):
    alte_db.init_db()
    stand = alte_db.MIGRATIONEN[-1][0]

    def kaputt(cursor):
        cursor.execute("UPDATE books SET title = 'GEAENDERT'")
        cursor.execute("ALTER TABLE books ADD COLUMN test_spalte TEXT")
        raise RuntimeError("absichtlicher Fehler")

    monkeypatch.setattr(alte_db, 'MIGRATIONEN', alte_db.MIGRATIONEN + [(stand + 1, kaputt)])
    with pytest.raises(RuntimeError):
        alte_db.init_db()
    with alte_db.get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == stand
        assert c.execute("SELECT COUNT(*) FROM books WHERE title = 'GEAENDERT'").fetchone()[0] == 0
        assert 'test_spalte' not in [r['name'] for r in c.execute("PRAGMA table_info(books)")]


def test_alte_sicherungen_werden_aufgeraeumt(db):
    os.makedirs('data/backups', exist_ok=True)
    for i in range(7):
        pfad = f'data/backups/database_vor_v0_alt{i}.db'
        open(pfad, 'w').close()
        os.utime(pfad, (time.time() - 1000 + i, time.time() - 1000 + i))
    neu = db._sicherung_anlegen(db.get_connection(), 99)
    rest = glob.glob('data/backups/database_vor_v*.db')
    assert len(rest) == db.ANZAHL_SICHERUNGEN
    assert str(neu) in rest and 'data/backups/database_vor_v0_alt0.db' not in rest


def test_frische_datenbank_ohne_sicherung(db):
    with db.get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.MIGRATIONEN[-1][0]
    assert not os.path.exists('data/backups')


# --------------------------------------------------------------------------- ISBN & Speichern

def test_buecher_ohne_isbn_und_duplikate(db, buch_anlegen):
    a = buch_anlegen(1, 'Ohne ISBN 1', status='READ', rating=5)
    b = buch_anlegen(1, 'Ohne ISBN 2')
    assert a != b, "mehrere Bücher ohne ISBN sind erlaubt"

    c = buch_anlegen(1, 'Mit ISBN', isbn='9783161484100', status='READ')
    with pytest.raises(db.BuchExistiertBereits) as fehler:
        buch_anlegen(1, 'Duplikat', isbn='9783161484100')
    assert fehler.value.book_id == c
    assert tuple(db.hole_buch_durch_isbn(1, ' 9783161484100 ')) == (c, 'Mit ISBN')
    assert db.hole_buch_durch_isbn(1, '') is None
    assert db.lade_buch(1, c)['status'] == 'READ', "Duplikat hat das vorhandene Buch nicht überschrieben"


def test_lade_buch_einzeln(db, buch_anlegen):
    b = buch_anlegen(1, 'Einzeln', pages=123)
    zeile = db.lade_buch(1, b)
    assert zeile['title'] == 'Einzeln' and zeile['pages'] == 123 and zeile['status'] == 'UNREAD'
    assert db.lade_buch(1, 99999) is None


def test_user_settings_lesen_schreibt_nicht(db, monkeypatch):
    db.lade_user_settings(1)  # legt beim ersten Mal an
    befehle = []
    original = db.get_connection

    def mitschneiden():
        conn = original()
        conn.set_trace_callback(befehle.append)
        return conn

    monkeypatch.setattr(db, 'get_connection', mitschneiden)
    einstellungen = db.lade_user_settings(1)
    assert 'dark_mode' in einstellungen
    schreibend = [b for b in befehle if b.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE'))]
    assert schreibend == [], f"Lesen hat geschrieben: {schreibend}"


def test_genres_aller_buecher_in_einer_abfrage(db, buch_anlegen):
    b1, b2 = buch_anlegen(1, 'Eins'), buch_anlegen(1, 'Zwei')
    db.speichere_genre_in_db(1, 'Krimi')
    db.speichere_genre_in_db(1, 'Fantasy')
    db.aktualisiere_buch_genres(b1, ['Krimi', 'Fantasy'], 1)
    assert db.lade_genres_aller_buecher(1) == {b1: ['Fantasy', 'Krimi']}
    assert db.lade_genres_aller_buecher(1).get(b2, []) == []


# --------------------------------------------------------------------------- Mehrere Nutzer

def test_buecher_anderer_nutzer_sind_sichtbar(db, nutzer, buch_anlegen):
    import genres
    anna, ben = nutzer('Anna'), nutzer('Ben')
    b = buch_anlegen(anna, 'Annas Buch', status='READ')
    db.speichere_genre_in_db(anna, 'Fantasy')
    db.speichere_genre_in_db(ben, 'Fantasy')
    db.aktualisiere_buch_genres(b, ['Fantasy'], anna)

    assert db.hole_zufaelliges_buch_vorschlag(anna) is None, "gelesen -> kein Vorschlag"
    assert db.hole_zufaelliges_buch_vorschlag(ben)['id'] == b, "für Ben ungelesen -> Vorschlag"
    assert db.hole_zufaelliges_buch_vorschlag(ben, 'Fantasy') is None, "Annas Genre-Zuordnung zählt nicht für Ben"
    assert dict(db.hole_genre_verteilung_stats(ben)).get('Fantasy') is None

    db.aktualisiere_buch_genres(b, ['Fantasy'], ben)
    assert db.hole_zufaelliges_buch_vorschlag(ben, 'Fantasy')['id'] == b
    assert dict(db.hole_genre_verteilung_stats(anna)).get('Fantasy') == 1, "keine Doppelzählung"
    zeilen = genres.hole_buecher_nach_genre(ben, 'Fantasy')
    assert len(zeilen) == 1 and zeilen[0]['status'] == 'UNREAD'


def test_reihe_startet_bei_erstem_ungelesenen_band(db, nutzer, buch_anlegen):
    anna, ben = nutzer('Anna'), nutzer('Ben')
    r1 = buch_anlegen(anna, 'Saga 1', status='READ', reihe='Saga', band=1)
    r2 = buch_anlegen(anna, 'Saga 2', reihe='Saga', band=2)
    for _ in range(20):
        assert db.hole_zufaelliges_buch_vorschlag(ben)['id'] == r1
        assert db.hole_zufaelliges_buch_vorschlag(anna)['id'] == r2


# --------------------------------------------------------------------------- Lesedurchgänge

def _zyklen(db, user_id, book_id):
    with db.get_connection() as c:
        return [tuple(r) for r in c.execute(
            "SELECT id, status, started_at, finished_at FROM reading_cycles WHERE user_id=? AND book_id=? ORDER BY id",
            (user_id, book_id))]


def test_lesestatus_ablauf(db, buch_anlegen):
    u = 1
    b = buch_anlegen(u, 'Buch A')
    assert _zyklen(db, u, b) == []
    assert db.hole_aktiven_zyklus(u, b) is None and _zyklen(db, u, b) == [], "Abfragen legt nichts an"

    assert db.setze_lesestatus(u, b, 'READING') == 'READING'
    assert _zyklen(db, u, b)[0][1:3] == ('READING', HEUTE)
    db.trage_lese_log_ein(u, b, 120)

    # Ungelesen mit eingetragenen Seiten -> abgebrochen, Seiten bleiben
    assert db.setze_lesestatus(u, b, 'UNREAD') == 'ABANDONED'
    z = _zyklen(db, u, b)
    assert len(z) == 1 and z[0][1] == 'ABANDONED'
    assert db.hole_letzte_seite_aus_logs(z[0][0]) == 120

    # Weiterlesen setzt denselben Durchgang fort
    assert db.setze_lesestatus(u, b, 'READING') == 'READING' and len(_zyklen(db, u, b)) == 1
    db.trage_lese_log_ein(u, b, 300)
    db.schliesse_aktiven_zyklus_ab(u, b, '2026-03-01')
    assert db.lade_buch(u, b)['status'] == 'READ'

    # Erneut lesen -> zweiter Durchgang; Statistik zählt beide
    db.initialisiere_reread_status(u, b)
    db.schliesse_aktiven_zyklus_ab(u, b, '2026-05-01')
    import statistics as statistik
    gelesen = db.lade_durchgaenge_fuer_user(u, nur_gelesen=True)
    werte = statistik.berechne_zeitliche_statistiken(gelesen, '2026')
    assert werte['buecher_gelesen_count'] == 2 and werte['total_pages_read'] == 600

    # "Ungelesen" bei gelesenem Buch: bleibt gelesen, nichts geht verloren
    assert db.setze_lesestatus(u, b, 'UNREAD') == 'READ' and len(_zyklen(db, u, b)) == 2
    # "Lese gerade" öffnet den letzten Durchgang wieder (kein dritter)
    assert db.setze_lesestatus(u, b, 'READING') == 'READING' and len(_zyklen(db, u, b)) == 2
    assert db.setze_lesestatus(u, b, 'READ') == 'READ' and _zyklen(db, u, b)[-1][3] == HEUTE

    # Durchgänge löschen: Status folgt dem verbleibenden
    erster, zweiter = _zyklen(db, u, b)[0][0], _zyklen(db, u, b)[1][0]
    db.loesche_reading_cycle_aus_db(zweiter)
    assert db.hole_aktuelle_lesezeiten(u, b)[1] == '2026-03-01'
    db.loesche_reading_cycle_aus_db(erster)
    assert db.lade_buch(u, b)['status'] == 'UNREAD' and _zyklen(db, u, b) == []


def test_gelesen_ohne_datum_zaehlt_nicht_in_jahresstatistik(db, buch_anlegen):
    """Gewollt: alte Bücher als gelesen markieren, ohne die Jahresstatistik zu verfälschen."""
    b = buch_anlegen(1, 'Vor Jahren gelesen', status='READ')
    z = _zyklen(db, 1, b)
    assert len(z) == 1 and z[0][1:] == ('READ', None, None)
    import statistics as statistik
    werte = statistik.berechne_zeitliche_statistiken(db.lade_durchgaenge_fuer_user(1, nur_gelesen=True), 'ALL')
    assert werte['buecher_gelesen_count'] == 0


def test_formular_bearbeitet_aktuellen_durchgang(db, buch_anlegen):
    d = buch_anlegen(1, 'Formular', status='READ', start='2025-01-02', ende='2025-02-03')
    db.speichere_buch_in_db(d, 1, {'title': 'Formular', 'author': 'X', 'isbn': '', 'pages': 300, 'special': False,
                                   'is_series': False, 'series_name': '', 'series_number': 0},
                            {'status': 'READ', 'rating': 4, 'started_at': '2025-01-05', 'finished_at': '2025-02-10'})
    z = _zyklen(db, 1, d)
    assert len(z) == 1 and z[0][1:] == ('READ', '2025-01-05', '2025-02-10')
    assert db.lade_buch(1, d)['rating'] == 4


def test_seiten_eintragen_ohne_startdatum(db, buch_anlegen):
    e = buch_anlegen(1, 'Ohne Start', status='READING')
    erfolg, _ = db.trage_lese_log_ein(1, e, 10, '2026-01-01')
    assert erfolg and _zyklen(db, 1, e)[0][2] == '2026-01-01'


# --------------------------------------------------------------------------- Sonstiges

def test_api_schalter_wird_gespeichert(db):
    import api
    assert api.ist_api_aktiv() is False
    api.setze_api_aktiv(True)
    assert db.lade_app_setting('api_aktiv') == '1' and api.ist_api_aktiv()
    api.setze_api_aktiv(False)
    assert api.ist_api_aktiv() is False


def test_sprache_ohne_browser_ist_deutsch():
    import translations
    assert translations.hole_sprache() == 'de'
    assert translations.format_localized_date('1999-03-21') == '21. März 1999'


def test_alle_uebersetzungen_in_beiden_sprachen():
    import translations
    de, en = translations.TRANSLATIONS['de'], translations.TRANSLATIONS['en']
    assert set(de) - set(en) == set(), "Schlüssel fehlen im Englischen"
    assert set(en) - set(de) == set(), "Schlüssel fehlen im Deutschen"

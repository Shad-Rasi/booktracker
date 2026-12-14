"""Haushalte: getrennte Büchereien in einer Installation (Migration 4 und Datenzugriff)."""
import os
import sqlite3

import pytest


# --------------------------------------------------------------------------- Migration

@pytest.fixture
def db_stand_3(tmp_path, monkeypatch):
    """Datenbank im Stand vor den Haushalten (Migration 1–3) mit typischen Daten."""
    monkeypatch.chdir(tmp_path)
    os.makedirs('data')
    import database
    alle = database.MIGRATIONEN
    monkeypatch.setattr(database, 'MIGRATIONEN', alle[:3])
    database.init_db()

    # Direkt per SQL (ohne Fremdschlüssel-Prüfung), so wie alte Datenbanken aussehen können
    con = sqlite3.connect('data/database.db')
    con.executescript("""
        INSERT INTO users (id, name) VALUES (2, 'Anna');
        INSERT INTO books (id, title, author, isbn_13, pages, location_id) VALUES
            (1, 'Mit ISBN', 'Autorin', '9783161484100', 200, 1),
            (2, 'Verwaister Standort', 'Autorin', NULL, 100, 99),
            (3, 'Später gelöscht', 'Autorin', NULL, 100, NULL);
        DELETE FROM books WHERE id = 3;
        INSERT INTO user_books (user_id, book_id, status) VALUES (1, 1, 'READ'), (2, 1, 'UNREAD');
        INSERT INTO reading_cycles (id, user_id, book_id, status, started_at, finished_at)
            VALUES (1, 1, 1, 'READ', '2026-01-01', '2026-01-10');
        INSERT INTO reading_logs (cycle_id, log_date, progress_page, pages_read)
            VALUES (1, '2026-01-05', 100, 100), (1, '2026-01-10', 200, 100);
        INSERT INTO genres (id, user_id, name) VALUES (1, 1, 'Krimi');
        INSERT INTO book_genres (book_id, genre_id) VALUES (1, 1);
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(database, 'MIGRATIONEN', alle)
    return database


def _anzahl(db, tabelle):
    with db.get_connection() as c:
        return c.execute(f"SELECT COUNT(*) FROM {tabelle}").fetchone()[0]


def test_migration_behaelt_alle_lesedaten(db_stand_3):
    db = db_stand_3
    vorher = {t: _anzahl(db, t) for t in ('books', 'user_books', 'reading_cycles', 'reading_logs',
                                          'book_genres', 'locations', 'users')}
    db.init_db()
    nachher = {t: _anzahl(db, t) for t in vorher}
    assert nachher == vorher, "Tabellen-Umbau darf nichts per Kaskade löschen"

    with db.get_connection() as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.MIGRATIONEN[-1][0]
        assert [r[0] for r in c.execute("SELECT name FROM households")] == ['Mein Haushalt']
        assert {r[0] for r in c.execute("SELECT DISTINCT household_id FROM books")} == {1}
        assert {r[0] for r in c.execute("SELECT DISTINCT household_id FROM users")} == {1}
        assert {r[0] for r in c.execute("SELECT DISTINCT household_id FROM locations")} == {1}
        # Verweis auf einen nicht vorhandenen Standort wird geleert statt die Migration zu blockieren
        assert c.execute("SELECT location_id FROM books WHERE id = 2").fetchone()[0] is None
        assert c.execute("SELECT location_id FROM books WHERE id = 1").fetchone()[0] == 1
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []

    # Statistik-Grundlage unverändert
    assert len(db.lade_durchgaenge_fuer_user(1, nur_gelesen=True)) == 1
    assert len(db.lade_lese_logs_fuer_user(1)) == 2


def test_migration_vergibt_geloeschte_buch_ids_nicht_neu(db_stand_3):
    """Sonst bekäme ein neues Buch die liegengebliebene Cover-Datei eines gelöschten."""
    db = db_stand_3
    db.init_db()
    neu = db.speichere_buch_in_db(None, 1, {'title': 'Neu', 'author': 'X', 'isbn': '', 'pages': 10, 'special': False,
                                            'is_series': False, 'series_name': '', 'series_number': 0},
                                  {'status': 'UNREAD', 'rating': 0, 'started_at': '', 'finished_at': ''})
    assert neu == 4


def test_fremdschluessel_nach_migration_wieder_aktiv(db_stand_3):
    db = db_stand_3
    db.init_db()
    with db.get_connection() as c:
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO books (title, household_id) VALUES ('Ohne Haushalt', 999)")


# --------------------------------------------------------------------------- Trennung

@pytest.fixture
def zwei_haushalte(db, nutzer, buch_anlegen):
    """Haushalt 1 mit Anna, Haushalt 2 ('WG') mit Ben – je ein Buch, dieselbe ISBN."""
    anna = nutzer('Anna')
    wg = db.lege_haushalt_an('WG')
    db.speichere_user_in_db('Ben', wg)
    ben = db.get_user_id_by_name('Ben')
    buch_anna = buch_anlegen(anna, 'Annas Buch', isbn='9783161484100')
    buch_ben = buch_anlegen(ben, 'Bens Buch', isbn='9783161484100')
    return {'anna': anna, 'ben': ben, 'wg': wg, 'buch_anna': buch_anna, 'buch_ben': buch_ben}


def test_jeder_sieht_nur_die_buecher_seines_haushalts(db, zwei_haushalte):
    h = zwei_haushalte
    assert [b['title'] for b in db.lade_buecher_aus_db(h['anna'])] == ['Annas Buch']
    assert [b['title'] for b in db.lade_buecher_aus_db(h['ben'])] == ['Bens Buch']
    assert db.lade_buch(h['ben'], h['buch_anna']) is None, "fremdes Buch per Adresse nicht erreichbar"
    assert db.hole_buch_durch_isbn(h['ben'], '9783161484100')['id'] == h['buch_ben']
    assert [a['name'] for a in db.lade_alle_autoren_aus_db(h['ben'])] == ['Autorin']
    assert [b['id'] for b in db.lade_buecher_von_autor(h['ben'], 'Autorin')] == [h['buch_ben']]
    assert db.hole_zufaelliges_buch_vorschlag(h['ben'])['id'] == h['buch_ben']


def test_isbn_nur_im_eigenen_haushalt_eindeutig(db, zwei_haushalte, buch_anlegen):
    with pytest.raises(db.BuchExistiertBereits):
        buch_anlegen(zwei_haushalte['ben'], 'Doppelt', isbn='9783161484100')


def test_standorte_je_haushalt(db, zwei_haushalte):
    h = zwei_haushalte
    assert db.lade_alle_regale(h['ben']) == []
    assert db.speichere_regal_in_db(h['ben'], 'Nachttisch'), "gleicher Name wie in Haushalt 1 ist erlaubt"
    assert not db.speichere_regal_in_db(h['ben'], 'Nachttisch')
    assert [r['name'] for r in db.lade_alle_regale(h['ben'])] == ['Nachttisch']
    assert len(db.lade_alle_regale(h['anna'])) == 3


def test_umzug_nimmt_lesehistorie_mit(db, zwei_haushalte):
    h = zwei_haushalte
    db.trage_lese_log_ein(h['anna'], h['buch_anna'], 50, '2026-03-01')
    assert db.setze_haushalt_von_user(h['anna'], h['wg'])
    assert [b['title'] for b in db.lade_buecher_aus_db(h['anna'])] == ['Bens Buch']
    assert len(db.lade_durchgaenge_fuer_user(h['anna'])) == 1, "eigene Lesedaten bleiben"
    assert db.lade_aktuelle_buecher(h['anna']) == [], "Schnell-Eintrag nur für Bücher des Haushalts"
    assert not db.setze_haushalt_von_user(h['anna'], 999)


def test_haushalt_loeschen_nur_wenn_leer(db, zwei_haushalte):
    h = zwei_haushalte
    assert not db.loesche_haushalt(h['wg']), "Ben und sein Buch sind noch drin"
    leer = db.lege_haushalt_an('Leer')
    db.speichere_user_in_db('Platzhalter', leer)
    db.speichere_regal_in_db(db.get_user_id_by_name('Platzhalter'), 'Keller')
    db.setze_haushalt_von_user(db.get_user_id_by_name('Platzhalter'), 1)
    assert db.loesche_haushalt(leer)
    with db.get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM locations WHERE name = 'Keller'").fetchone()[0] == 0


def test_fremde_buecherei_nur_wenn_freigegeben(db, zwei_haushalte, buch_anlegen):
    h = zwei_haushalte
    assert db.lade_freigegebene_haushalte(h['anna']) == []
    assert db.lade_fremde_buecherei(h['anna'], h['wg']) is None, "nicht freigegeben"

    weg = buch_anlegen(h['ben'], 'Weggegeben')
    with db.get_connection() as c:
        c.execute("UPDATE books SET ownership = 'GIVEN_AWAY' WHERE id = ?", (weg,))
        c.execute("UPDATE books SET ownership = NULL WHERE id = ?", (h['buch_ben'],))
    db.trage_lese_log_ein(h['ben'], h['buch_ben'], 30, '2026-03-01')

    assert db.setze_haushalt_freigabe(h['wg'], True)
    assert db.lade_freigegebene_haushalte(h['anna']) == [{'id': h['wg'], 'name': 'WG', 'buecher': 1}]
    assert db.lade_freigegebene_haushalte(h['ben']) == [], "der eigene Haushalt zählt nicht als fremd"
    name, buecher = db.lade_fremde_buecherei(h['anna'], h['wg'])
    assert name == 'WG'
    assert [b['title'] for b in buecher] == ['Bens Buch'], "weggegebene Bücher fehlen, ohne Besitzangabe nicht"
    assert not {'status', 'rating', 'location_id', 'started_at'} & set(buecher[0]), "nichts über die Bewohner"
    assert db.lade_fremde_buecherei(h['ben'], h['wg']) is None, "eigener Haushalt: dafür gibt es das Regal"

    db.setze_haushalt_freigabe(h['wg'], False)
    assert db.lade_fremde_buecherei(h['anna'], h['wg']) is None


def test_haushalt_namen_eindeutig(db, zwei_haushalte):
    assert db.lege_haushalt_an('WG') is None
    assert db.lege_haushalt_an('  ') is None
    assert not db.benenne_haushalt_um(1, 'WG')
    assert db.benenne_haushalt_um(1, 'Familie')
    assert {h['name']: (h['personen'], h['buecher']) for h in db.lade_haushalte()} == {
        'Familie': (2, 1), 'WG': (1, 1)}

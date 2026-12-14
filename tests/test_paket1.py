"""Paket 1: Seiten im tatsächlichen Monat, Cover-Versionen, Backup im Hintergrund."""
import io
import os
import sqlite3
import zipfile


# --------------------------------------------------------------------------- Seiten je Monat

def test_seiten_zaehlen_im_monat_des_lesens(db, nutzer, buch_anlegen):
    import statistics
    uid = nutzer('Leserin')

    # 300 Seiten: Januar 100, Februar 150, beendet im März -> Rest 50 im März
    a = buch_anlegen(uid, 'Über drei Monate', pages=300)
    db.trage_lese_log_ein(uid, a, 100, '2026-01-10')
    db.trage_lese_log_ein(uid, a, 250, '2026-02-05')
    db.schliesse_aktiven_zyklus_ab(uid, a, '2026-03-01')

    # Ohne Lese-Einträge, nur Start/Ende -> alle 200 Seiten im Abschlussmonat April
    buch_anlegen(uid, 'Nur Daten', status='READ', start='2026-04-01', ende='2026-04-20', pages=200)

    # Noch nicht beendet: die 40 Seiten zählen trotzdem im Februar
    c = buch_anlegen(uid, 'Läuft noch', pages=500)
    db.trage_lese_log_ein(uid, c, 40, '2026-02-20')

    # Gelesen ohne Datum (gewollter Workaround für alte Bücher) -> zählt nirgends
    buch_anlegen(uid, 'Vor Jahren gelesen', status='READ', pages=999)

    # Begonnen im Dezember 2025, beendet im Januar 2026 -> Seiten auf beide Jahre verteilt
    d = buch_anlegen(uid, 'Jahreswechsel', pages=100)
    db.trage_lese_log_ein(uid, d, 60, '2025-12-28')
    db.schliesse_aktiven_zyklus_ab(uid, d, '2026-01-03')

    # Alter Vertipper in den Daten (Seite 2634 bei 272 Seiten; heute beim Eintragen abgelehnt)
    # -> zählt höchstens das Buch (272), im Mai
    e = buch_anlegen(uid, 'Vertipper', pages=272)
    db.trage_lese_log_ein(uid, e, 88, '2026-05-06')
    with db.get_connection() as conn:
        zyklus = conn.execute("SELECT id FROM reading_cycles WHERE book_id = ?", (e,)).fetchone()['id']
        conn.execute("INSERT INTO reading_logs (cycle_id, log_date, progress_page, pages_read) "
                     "VALUES (?, '2026-05-17', 2634, 2546)", (zyklus,))
        conn.commit()
    db.schliesse_aktiven_zyklus_ab(uid, e, '2026-05-17')

    grund = statistics.berechne_grund_statistiken(uid)
    assert '2025' in grund['jahres_liste'] and '2026' in grund['jahres_liste']

    s = statistics.berechne_zeitliche_statistiken(grund['durchgaenge'], '2026', grund['lese_logs'])
    seiten = dict(zip(statistics.MONATE, s['werte_seiten']))
    buecher = dict(zip(statistics.MONATE, s['werte_buecher']))
    assert seiten['01'] == 100 + 40          # Januar: Buch A + Rest vom Jahreswechsel-Buch
    assert seiten['02'] == 150 + 40
    assert seiten['03'] == 50
    assert seiten['04'] == 200
    assert seiten['05'] == 272
    assert s['total_pages_read'] == sum(seiten.values()) == 852
    assert buecher['01'] == 1 and buecher['03'] == 1 and buecher['04'] == 1 and buecher['05'] == 1
    assert s['buecher_gelesen_count'] == 4

    vorjahr = statistics.berechne_zeitliche_statistiken(grund['durchgaenge'], '2025', grund['lese_logs'])
    assert vorjahr['total_pages_read'] == 60 and vorjahr['buecher_gelesen_count'] == 0

    alle = statistics.berechne_zeitliche_statistiken(grund['durchgaenge'], 'ALL', grund['lese_logs'])
    assert alle['x_achse_keys'] == ['2025', '2026']
    assert alle['werte_seiten'] == [60, 852]


def test_seite_ueber_buchende_wird_abgelehnt(db, nutzer, buch_anlegen):
    uid = nutzer('Tipperin')
    b = buch_anlegen(uid, 'Kurz', pages=272)
    erfolg, meldung = db.trage_lese_log_ein(uid, b, 2634, '2026-01-17')
    assert not erfolg and '272' in meldung
    with db.get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM reading_cycles WHERE book_id = ?", (b,)).fetchone()[0] == 0, \
            "abgelehnter Eintrag legt keinen Durchgang an"
    assert db.trage_lese_log_ein(uid, b, 272, '2026-01-17') == (True, 272)

    ohne_seitenzahl = buch_anlegen(uid, 'Seitenzahl unbekannt', pages=0)
    assert db.trage_lese_log_ein(uid, ohne_seitenzahl, 5000, '2026-01-17')[0], "ohne Seitenzahl keine Grenze"


# --------------------------------------------------------------------------- Cover

def test_cover_adresse_traegt_version(db):
    os.makedirs('data/covers', exist_ok=True)
    assert db.hole_cover_url(5) == '/covers/placeholder.jpg'
    db.speichere_cover_bytes(5, b'\xff\xd8\xff erstes Bild')
    os.utime('data/covers/5.jpg', ns=(1_000_000_000, 1_000_000_000))
    erste = db.hole_cover_url(5)
    assert erste.startswith('/covers/5.jpg?v=')
    db.speichere_cover_bytes(5, b'\xff\xd8\xff zweites Bild')
    os.utime('data/covers/5.jpg', ns=(2_000_000_000, 2_000_000_000))
    assert db.hole_cover_url(5) != erste, "neues Cover -> neue Adresse (Browser-Cache greift nicht)"
    assert db.alle_cover_versionen() == {'5.jpg': 2_000_000_000}


def test_cover_download_nimmt_nur_bilder(db, monkeypatch):
    class Antwort:
        def __init__(self, inhalt, status=200):
            self.content, self.status_code = inhalt, status

    class Client:
        antwort = None
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url): return Client.antwort

    monkeypatch.setattr(db.httpx, 'Client', Client)
    Client.antwort = Antwort(b'<html>Not found</html>')
    assert db.lade_cover_bytes('http://x/cover') is None
    Client.antwort = Antwort(b'\x89PNG\r\n\x1a\n...')
    assert db.lade_cover_bytes('http://x/cover') == b'\x89PNG\r\n\x1a\n...'
    Client.antwort = Antwort(b'\xff\xd8\xff...', status=404)
    assert db.lade_cover_bytes('http://x/cover') is None
    assert db.lade_cover_bytes('') is None


# --------------------------------------------------------------------------- Backup

def test_backup_zip_mit_fortschritt(db, buch_anlegen):
    import settings
    buch_anlegen(1, 'Im Backup')
    os.makedirs('data/covers', exist_ok=True)
    os.makedirs('data/authors', exist_ok=True)
    for i in range(3):
        open(f'data/covers/{i}.jpg', 'wb').write(b'\xff\xd8\xff' + bytes([i]))
    open('data/authors/author_1.jpg', 'wb').write(b'foto')

    fortschritt = {}
    daten = settings.backup_zip_bauen(fortschritt)
    assert fortschritt == {'fertig': 5, 'gesamt': 5}

    with zipfile.ZipFile(io.BytesIO(daten)) as z:
        namen = set(z.namelist())
        assert {'database.db', 'media/covers/0.jpg', 'media/authors/author_1.jpg'} <= namen
        assert z.getinfo('media/covers/0.jpg').compress_type == zipfile.ZIP_STORED
        open('kopie.db', 'wb').write(z.read('database.db'))
    con = sqlite3.connect('kopie.db')
    assert con.execute("SELECT title FROM books").fetchall() == [('Im Backup',)]
    con.close()

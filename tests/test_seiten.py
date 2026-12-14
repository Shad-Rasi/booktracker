"""Seiten mit NiceGUIs Browser-Simulation: Rendern, Filter in der URL, getrennte Browser, Export."""
import csv
import io
import os
import sqlite3

import pytest
from nicegui import ui
from nicegui.testing import User

from conftest import tabellen_leeren


def _buch(titel, status='UNREAD', isbn=''):
    import database
    return database.speichere_buch_in_db(
        None, 1, {'title': titel, 'author': 'Autorin', 'isbn': isbn, 'pages': 200, 'special': False,
                  'is_series': False, 'series_name': '', 'series_number': 0},
        {'status': status, 'rating': 0, 'started_at': '', 'finished_at': ''})


@pytest.fixture(autouse=True)
def daten():
    import database
    os.makedirs('data', exist_ok=True)
    database.init_db()
    ids = {
        'alpha': _buch('Alpha gelesen', 'READ', '9780000000001'),
        'beta': _buch('Beta ungelesen', isbn='9780000000002'),
        'gamma': _buch('Gamma ungelesen', isbn='9780000000003'),
    }
    # abgebrochenes Buch mit Seiten
    ids['abgebrochen'] = _buch('ZZ Abgebrochen')
    database.trage_lese_log_ein(1, ids['abgebrochen'], 50, '2026-02-01')
    database.setze_lesestatus(1, ids['abgebrochen'], 'UNREAD')
    # zweimal gelesenes Buch
    ids['zweimal'] = _buch('ZZ Zweimal gelesen')
    database.trage_lese_log_ein(1, ids['zweimal'], 200, '2026-01-10')
    database.schliesse_aktiven_zyklus_ab(1, ids['zweimal'], '2026-01-10')
    database.initialisiere_reread_status(1, ids['zweimal'])
    database.schliesse_aktiven_zyklus_ab(1, ids['zweimal'], '2026-04-01')
    yield ids
    tabellen_leeren()


def _anzahl_durchgaenge():
    con = sqlite3.connect('data/database.db')
    n = con.execute("SELECT COUNT(*) FROM reading_cycles").fetchone()[0]
    con.close()
    return n


# --------------------------------------------------------------------------- Regal

async def test_regal_zeigt_alle_buecher(user: User):
    await user.open('/')
    for titel in ('Alpha gelesen', 'Beta ungelesen', 'Gamma ungelesen'):
        await user.should_see(titel)


async def test_filter_aus_url(user: User):
    await user.open('/?status=READ')
    await user.should_see('Alpha gelesen')
    await user.should_not_see('Beta ungelesen')
    await user.open('/?status=ABANDONED')
    await user.should_see('ZZ Abgebrochen')
    await user.should_not_see('ZZ Zweimal gelesen')
    await user.open('/?q=gamma')
    await user.should_see('Gamma ungelesen')
    await user.should_not_see('Alpha gelesen')


async def test_ungueltige_url_parameter_fallen_zurueck(user: User):
    await user.open('/?status=QUATSCH&ort=999&genre=GibtsNicht&sort=xyz&seite=abc')
    for titel in ('Alpha gelesen', 'Beta ungelesen', 'Gamma ungelesen'):
        await user.should_see(titel)


async def test_zwei_browser_teilen_keinen_filter(create_user):
    """Früherer Fehler: Der Filter in Browser A wurde auch im Regal von Browser B angewendet."""
    browser_a: User = create_user()
    browser_b: User = create_user()
    await browser_a.open('/')
    await browser_b.open('/')
    browser_a.find(ui.input).type('gamma')
    await browser_a.should_not_see('Alpha gelesen')
    for titel in ('Alpha gelesen', 'Beta ungelesen', 'Gamma ungelesen'):
        await browser_b.should_see(titel)


# --------------------------------------------------------------------------- Detailseite

async def test_detailseiten_legen_keine_durchgaenge_an(user: User, daten):
    vorher = _anzahl_durchgaenge()
    for b_id in daten.values():
        await user.open(f'/book/{b_id}')
    assert _anzahl_durchgaenge() == vorher


async def test_abgebrochenes_buch(user: User, daten):
    await user.open(f"/book/{daten['abgebrochen']}")
    await user.should_see('Weiterlesen')
    await user.should_see('Abgebrochen')


async def test_zweimal_gelesen_zeigt_zwei_durchgaenge(user: User, daten):
    await user.open(f"/book/{daten['zweimal']}")
    await user.should_see('1. Lesedurchgang')
    await user.should_see('2. Lesedurchgang')


async def test_bearbeiten_seite(user: User, daten):
    await user.open(f"/edit/{daten['abgebrochen']}")
    await user.should_see('Abgebrochen')
    await user.open('/edit/99999')  # unbekanntes Buch darf nicht abstürzen


async def test_unbekanntes_buch(user: User):
    await user.open('/book/99999')


# --------------------------------------------------------------------------- Weitere Seiten

async def test_kalender(user: User):
    await user.open('/calendar?jahr=2025&monat=3')
    await user.should_see('2025')
    await user.open('/calendar?jahr=abc&monat=99&modus=XYZ')  # darf nicht abstürzen
    await user.open('/calendar?modus=TIMELINE&jahr=2026')
    await user.should_see('ZZ Zweimal gelesen')


def _browser_ereignis(user, typ, args=None):
    """Simuliert ein emitEvent(typ, ...) aus dem Browser; args wie vom Browser: Liste von JSON-Texten.
    typ darf auf * enden (Präfix)."""
    layout = user.client.layout
    for listener_id, listener in list(layout._event_listeners.items()):
        if listener.type == typ or (typ.endswith('*') and listener.type.startswith(typ[:-1])
                                    and not listener.type.endswith('_fehler')):
            user.client.handle_event({'id': layout.id, 'listener_id': listener_id, 'args': [] if args is None else args})


async def test_endlos_regal_laedt_in_bloecken(user: User):
    import database
    endlos_block = 48  # main.ENDLOS_BLOCK (main nicht importieren: würde die App ein zweites Mal aufbauen)
    for i in range(60):
        _buch(f'Massenbuch {i:03d}')
    database.aktualisiere_user_settings(1, view_mode='INFINITE')
    try:
        await user.open('/')
        erster_block = len(user.find('Massenbuch').elements)
        assert erster_block == endlos_block - 3   # Alpha, Beta, Gamma stehen davor
        _browser_ereignis(user, 'regal_mehr')
        assert len(user.find('Massenbuch').elements) == 60
        _browser_ereignis(user, 'regal_mehr')          # nichts mehr übrig: bleibt bei 60
        assert len(user.find('Massenbuch').elements) == 60
        await user.should_see('ZZ Zweimal gelesen')
    finally:
        database.aktualisiere_user_settings(1, view_mode='PAGINATED')


async def test_abgeschaltete_funktion_verschwindet_aus_menue(user: User):
    import features

    def menue_ziele():
        return {e.props.get('href') for e in user.find(ui.link).elements}

    await user.open('/')
    assert '/calendar' in menue_ziele()
    features.setzen(1, 'calendar', False)
    await user.open('/')
    assert '/calendar' not in menue_ziele()
    assert '/statistics' in menue_ziele()
    await user.open('/settings')
    await user.should_see('Funktionen')


async def test_haushalte_in_auswahl_und_einstellungen(user: User):
    import database
    await user.open('/settings')
    await user.should_see('Haushalte')
    await user.should_see('Mein Haushalt')

    wg = database.lege_haushalt_an('WG')
    database.speichere_user_in_db('Ben', wg)
    await user.open('/')
    # Bei zwei Haushalten steht der Haushalt in der Nutzerauswahl hinter dem Namen
    auswahl = [e for e in user.find(ui.select).elements if 'Ben · WG' in getattr(e, 'options', {}).values()]
    assert auswahl, "Nutzerauswahl zeigt den Haushalt"
    database.loesche_user_aus_db(database.get_user_id_by_name('Ben'))


async def test_fremde_buecherei_ansehen(user: User):
    import database
    wg = database.lege_haushalt_an('WG')
    database.speichere_user_in_db('Ben', wg)
    ben = database.get_user_id_by_name('Ben')
    database.speichere_buch_in_db(
        None, ben, {'title': 'Bens Krimi', 'author': 'Autorin', 'isbn': '', 'pages': 100, 'special': False,
                    'is_series': False, 'series_name': '', 'series_number': 0},
        {'status': 'READ', 'rating': 5, 'started_at': '', 'finished_at': ''})
    try:
        await user.open(f'/buecherei/{wg}')
        await user.should_see('Diese Bücherei ist nicht freigegeben.')
        await user.open('/')
        await user.should_not_see('Andere Büchereien')

        database.setze_haushalt_freigabe(wg, True)
        await user.open('/')
        await user.should_see('Andere Büchereien')
        await user.should_not_see('Bens Krimi')
        await user.open(f'/buecherei/{wg}')
        await user.should_see('Bücherei: WG')
        await user.should_see('Bens Krimi')
        await user.should_not_see('Alpha gelesen')
        # Klick auf die Kachel (nicht nur auf ihr Titel-Label) öffnet das Info-Fenster
        from nicegui.testing.user_interaction import UserInteraction
        karten = {k for k in user.find(ui.card).elements
                  if any(getattr(e, 'text', None) == 'Bens Krimi' for e in k.descendants())}
        assert len(karten) == 1
        UserInteraction(user, karten, None).click()
        await user.should_see('100 Seiten')
    finally:
        database.loesche_user_aus_db(ben)


async def test_wunschliste_anlegen_und_ins_regal_uebernehmen(user: User):
    import database
    import features
    await user.open('/')
    await user.should_not_see('Wunschliste')
    features.setzen(1, 'wishlist', True)

    await user.open('/wishlist')
    await user.should_see('Deine Wunschliste ist noch leer.')
    user.find('Buchtitel').type('Neues Wunschbuch')
    user.find('Auf die Wunschliste').click()
    await user.should_see('Neues Wunschbuch')
    wunsch = database.lade_sichtbare_wuensche(1)[0]

    # "Gekauft – ins Regal": Formular vorbelegt, nach dem Speichern ist der Wunsch erfüllt
    await user.open(f"/add?wunsch={wunsch['id']}")
    titel = [e for e in user.find(ui.input).elements if e.props.get('label') == 'Buchtitel']
    assert titel and titel[0].value == 'Neues Wunschbuch'
    user.find('Im Regal speichern').click()
    import asyncio
    for _ in range(50):  # Speichern läuft asynchron
        if not database.lade_sichtbare_wuensche(1):
            break
        await asyncio.sleep(0.05)
    assert database.lade_sichtbare_wuensche(1) == []
    assert 'Neues Wunschbuch' in [b['title'] for b in database.lade_buecher_aus_db(1)]


async def test_wunschliste_filter_nach_person(user: User):
    import database
    database.speichere_user_in_db('Ben')
    ben = database.get_user_id_by_name('Ben')
    try:
        database.speichere_wunsch(1, 'Mein Wunsch')
        database.speichere_wunsch(ben, 'Bens Wunsch')
        await user.open('/wishlist')
        await user.should_see('Mein Wunsch')
        await user.should_see('Bens Wunsch')
        await user.open(f'/wishlist?von={ben}')
        await user.should_see('Bens Wunsch')
        await user.should_not_see('Mein Wunsch')
        await user.should_not_see('Entfernen')  # fremder Wunsch: nur Ben darf entfernen
        await user.should_see('Gekauft – ins Regal')  # gleicher Haushalt darf übernehmen
    finally:
        database.loesche_user_aus_db(ben)


async def test_jahresrueckblick(user: User):
    await user.open('/statistics')
    await user.should_see('Jahresrückblick')
    # Testdaten: "ZZ Zweimal gelesen" beendet im Januar und April 2026
    await user.open('/recap?jahr=2026')
    await user.should_see('Bücher wieder gelesen')
    await user.open('/recap?jahr=1999')  # ohne Daten -> neuestes Jahr mit Daten
    await user.should_see('2026')


async def test_isbn_scan_traegt_ein_und_sucht(user: User, monkeypatch):
    import asyncio
    import book_api
    gesucht = []

    async def suche(isbn, reihenfolge=None):
        gesucht.append(isbn)
        return {'title': 'Gescanntes Buch', 'author': 'Autorin', 'cover_url': ''}
    monkeypatch.setattr(book_api, 'hole_buch_details_kaskadierend', suche)

    await user.open('/add')
    knoepfe = [b for b in user.find(ui.button).elements if b.props.get('icon') == 'qr_code_scanner']
    assert len(knoepfe) == 1, "Scan-Knopf neben dem ISBN-Feld"

    # Öffnen startet die Kamera mit der echten Element-ID im Browser (NiceGUI 4: "ng-<id>")
    js_befehle = []
    monkeypatch.setattr(ui, 'run_javascript', lambda code, *a, **k: js_befehle.append(code))
    from nicegui.testing.user_interaction import UserInteraction
    UserInteraction(user, set(knoepfe), None).click()
    start = [b for b in js_befehle if 'btScanStarten' in b]
    assert len(start) == 1
    kamera_ids = {e.html_id for e in user.client.elements.values()}
    assert start[0].split("'")[1] in kamera_ids, "Startbefehl nennt ein vorhandenes Element"

    _browser_ereignis(user, 'bt_isbn_scan_*', ['"9783161484101"'])  # falsche Prüfziffer -> ignoriert
    await asyncio.sleep(0.1)
    assert gesucht == []
    _browser_ereignis(user, 'bt_isbn_scan_*', ['"9783161484100"'])
    for _ in range(40):
        if gesucht:
            break
        await asyncio.sleep(0.05)
    assert gesucht == ['9783161484100'], "erkannte ISBN startet die Online-Suche"
    await user.should_see('ISBN 9783161484100 erkannt')


def test_isbn13_pruefziffer():
    import scanner
    assert scanner.isbn13_gueltig('9783161484100')
    assert not scanner.isbn13_gueltig('9783161484101')
    assert not scanner.isbn13_gueltig('4006381333931'), "EAN, aber kein Buch"
    assert not scanner.isbn13_gueltig('978316148410')


async def test_uebersichtsseiten_rendern(user: User):
    for seite in ('/statistics', '/genres', '/series', '/authors', '/settings', '/add'):
        await user.open(seite)


async def test_gemeinsame_buchkachel_auf_allen_seiten(user: User):
    """Regal, Reihe, Genre und Autor zeigen dieselbe Kachel (Titel, Status, Bandnummer)."""
    import database
    band = database.speichere_buch_in_db(
        None, 1, {'title': 'Reihenband (Sonderedition)', 'author': 'Kachel Autorin', 'isbn': '', 'pages': 100,
                  'special': False, 'is_series': True, 'series_name': 'Testreihe', 'series_number': 3},
        {'status': 'READING', 'rating': 4, 'started_at': '', 'finished_at': ''})
    database.speichere_genre_in_db(1, 'Testgenre')
    database.aktualisiere_buch_genres(band, ['Testgenre'], 1)
    autor_id = database.hole_autoren_id_durch_name(1, 'Kachel Autorin')

    await user.open('/')
    await user.should_see('Reihenband')                 # Klammerzusatz ausgeblendet
    await user.should_see('Testreihe - ')              # Reihenzeile im Regal
    await user.open('/series')
    await user.should_see('Testreihe')
    await user.open('/series/Testreihe')
    await user.should_see('#3')
    await user.should_not_see('Testreihe - ')          # auf der Reihen-Seite überflüssig
    await user.open('/genres')
    await user.should_see('Testgenre')
    await user.open('/genres/Testgenre')
    await user.should_see('Reihenband')
    await user.open(f'/author/{autor_id}')
    await user.should_see('Reihenband')


# --------------------------------------------------------------------------- Export & API

async def test_pdf_export_im_speicher(user: User):
    import os
    import pdf_export_service
    pdf, dateiname = await pdf_export_service.export_personal_pdf(1, '2026')
    assert pdf[:4] == b'%PDF' and dateiname == 'Lesebericht_2026.pdf'
    assert not os.path.exists('data/exports'), "keine Dateien auf dem Server"


async def test_goodreads_export_zaehlt_durchgaenge(user: User, monkeypatch):
    import settings
    erfasst = {}
    monkeypatch.setattr(settings.ui, 'download', lambda inhalt, filename=None, **kw: erfasst.setdefault('csv', inhalt))
    await user.open('/settings')
    with user.client:
        settings.exportiere_buecher()
    zeilen = {z['Title']: z for z in csv.DictReader(io.StringIO(erfasst['csv'].decode('utf-8')))}
    assert zeilen['ZZ Zweimal gelesen']['Read Count'] == '2'
    assert zeilen['ZZ Zweimal gelesen']['Date Read'] == '2026/04/01'
    assert zeilen['ZZ Abgebrochen']['Exclusive Shelf'] == 'to-read'


class _Anzeige:
    """Ersatz für Label, Fortschrittsbalken und Log des Imports."""
    value = ''
    def set_text(self, text): self.text = text
    def set_value(self, wert): pass
    def update(self): pass


async def test_export_und_reimport_legt_keine_duplikate_an(user: User, monkeypatch):
    """Eigene ISBN-Werte (Box-ISBN + Bandnummer) und Bücher ohne ISBN dürfen beim Re-Import
    nicht als neu gelten."""
    import database
    import settings
    _buch('Box Band 2', isbn='9783551557407  2')
    _buch('Box Band 3', isbn='97835515574073')
    _buch('Ohne ISBN')
    anzahl_vorher = len(database.lade_buecher_aus_db(1))

    erfasst = {}
    monkeypatch.setattr(settings.ui, 'download', lambda inhalt, filename=None, **kw: erfasst.setdefault('csv', inhalt))
    await user.open('/settings')
    with user.client:
        settings.exportiere_buecher()
    inhalt = erfasst['csv'].decode('utf-8')

    eintraege = settings.import_datei_lesen(inhalt)
    assert len(eintraege) == anzahl_vorher
    await settings.import_queue_verarbeiten(eintraege, _Anzeige(), _Anzeige(), _Anzeige(), user.client)
    assert len(database.lade_buecher_aus_db(1)) == anzahl_vorher

    # Ein wirklich neues Buch ohne ISBN, zweimal in derselben Datei -> genau einmal angelegt
    neu = settings.import_datei_lesen('Title,Author,ISBN13\nGanz neu,Jemand,=""\nGanz neu,Jemand,=""\n')
    await settings.import_queue_verarbeiten(neu, _Anzeige(), _Anzeige(), _Anzeige(), user.client)
    titel = [b['title'] for b in database.lade_buecher_aus_db(1)]
    assert titel.count('Ganz neu') == 1

    # Sonderausgabe ohne ISBN neben der normalen Ausgabe mit ISBN (gleicher Titel + Autor) -> wird angelegt
    sonder = settings.import_datei_lesen('Title,Author,ISBN13\nBeta ungelesen,Autorin,=""\n')
    await settings.import_queue_verarbeiten(sonder, _Anzeige(), _Anzeige(), _Anzeige(), user.client)
    titel = [b['title'] for b in database.lade_buecher_aus_db(1)]
    assert titel.count('Beta ungelesen') == 2


async def test_api_und_health(user: User):
    import api
    from nicegui import app
    health = next(r.endpoint for r in app.routes if getattr(r, 'path', None) == '/health')
    assert health() == {'status': 'ok'}
    api.setze_api_aktiv(True)
    try:
        daten = await api.get_stats(api_key='egal')
        assert sum(v['books_read'] for v in daten['users'].values()) == 3  # Alpha + 2x Zweimal
    finally:
        api.setze_api_aktiv(False)

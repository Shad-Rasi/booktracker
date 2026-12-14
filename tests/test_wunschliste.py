"""Wunschliste: eigene Tabelle, pro Nutzer, Ausleihen aus freigegebenen Büchereien."""
import os


def test_wunschliste_standardmaessig_aus(db, nutzer):
    import features
    assert features.ist_aktiv('wishlist', nutzer('Neu')) is False


def test_wuensche_gehoeren_einer_person(db, nutzer):
    anna, ben = nutzer('Anna'), nutzer('Ben')
    assert db.speichere_wunsch(anna, '   ') is None, "ohne Titel kein Wunsch"
    w = db.speichere_wunsch(anna, 'Der Name des Windes', 'Rothfuss', isbn='978-3-608-93815-9', note='gebunden')
    assert [x['title'] for x in db.lade_wuensche(anna)] == ['Der Name des Windes']
    assert db.lade_wuensche(ben) == []
    assert db.lade_wunsch(ben, w) is None
    assert not db.loesche_wunsch(ben, w), "fremde Wünsche lassen sich nicht löschen"
    assert db.lade_wunsch(anna, w)['note'] == 'gebunden'
    assert db.loesche_wunsch(anna, w)
    assert db.lade_wuensche(anna) == []


def test_wuensche_nicht_im_regal_und_nicht_in_statistik(db, nutzer):
    anna = nutzer('Anna')
    db.speichere_wunsch(anna, 'Nur ein Wunsch')
    assert db.lade_buecher_aus_db(anna) == []
    assert db.lade_durchgaenge_fuer_user(anna) == []


def test_cover_aus_isbn_suche_wird_abgelegt_und_mitgeloescht(db, nutzer):
    anna = nutzer('Anna')
    w = db.speichere_wunsch(anna, 'Mit Cover', cover_bytes=b'\xff\xd8\xff' + b'0' * 100)
    pfad = os.path.join(db.COVER_DIR, f'wunsch_{w}.jpg')
    assert os.path.exists(pfad)
    assert db.wunsch_cover_url(db.lade_wuensche(anna)[0]).startswith(f'/covers/wunsch_{w}.jpg?v=')
    db.loesche_wunsch(anna, w)
    assert not os.path.exists(pfad)


def test_ausleihen_aus_fremder_buecherei(db, nutzer, buch_anlegen):
    anna = nutzer('Anna')
    wg = db.lege_haushalt_an('WG')
    db.speichere_user_in_db('Ben', wg)
    ben = db.get_user_id_by_name('Ben')
    buch = buch_anlegen(ben, 'Bens Buch', isbn='9783161484100')
    eigenes = buch_anlegen(anna, 'Annas Buch')

    assert db.wunsch_aus_buecherei(anna, buch) == ('nicht_erlaubt', None), "nicht freigegeben"
    db.setze_haushalt_freigabe(wg, True)
    ergebnis, w = db.wunsch_aus_buecherei(anna, buch)
    assert ergebnis == 'ok'
    assert db.wunsch_aus_buecherei(anna, buch) == ('schon_da', w)
    assert db.wunsch_aus_buecherei(anna, eigenes)[0] == 'nicht_erlaubt', "eigener Haushalt"

    wunsch = db.lade_wuensche(anna)[0]
    assert (wunsch['title'], wunsch['isbn_13'], wunsch['bei_haushalt'], wunsch['bei_haushalt_id']) == \
        ('Bens Buch', '9783161484100', 'WG', wg)

    # Buch wird in der WG gelöscht -> der Wunsch bleibt, nur ohne Herkunft
    db.loesche_buch_aus_db(buch)
    wunsch = db.lade_wuensche(anna)[0]
    assert wunsch['title'] == 'Bens Buch' and wunsch['source_book_id'] is None and wunsch['bei_haushalt'] is None


def test_wuensche_verschwinden_mit_dem_nutzer(db, nutzer):
    anna = nutzer('Anna')
    db.speichere_wunsch(anna, 'Weg')
    db.loesche_user_aus_db(anna)
    with db.get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0] == 0

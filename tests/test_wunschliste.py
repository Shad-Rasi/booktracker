"""Wunschliste: eigene Tabelle, sichtbar im Haushalt und für freigegebene Haushalte,
Ausleihen aus freigegebenen Büchereien."""
import os

import pytest


def _titel(db, user_id):
    return [w['title'] for w in db.lade_sichtbare_wuensche(user_id)]


@pytest.fixture
def leute(db, nutzer):
    """Anna und Clara in Haushalt 1, Ben in der WG (noch nicht freigegeben)."""
    anna, clara = nutzer('Anna'), nutzer('Clara')
    wg = db.lege_haushalt_an('WG')
    db.speichere_user_in_db('Ben', wg)
    return {'anna': anna, 'clara': clara, 'ben': db.get_user_id_by_name('Ben'), 'wg': wg}


def test_wunschliste_standardmaessig_aus(db, nutzer):
    import features
    assert features.ist_aktiv('wishlist', nutzer('Neu')) is False


def test_sichtbar_im_haushalt_und_fuer_freigegebene(db, leute):
    l = leute
    assert db.speichere_wunsch(l['anna'], '   ') is None, "ohne Titel kein Wunsch"
    db.speichere_wunsch(l['anna'], 'Annas Wunsch')
    db.speichere_wunsch(l['ben'], 'Bens Wunsch')

    assert _titel(db, l['clara']) == ['Annas Wunsch'], "gleicher Haushalt ja, WG (privat) nein"
    assert _titel(db, l['ben']) == ['Bens Wunsch']

    db.setze_haushalt_freigabe(l['wg'], True)
    assert sorted(_titel(db, l['clara'])) == ['Annas Wunsch', 'Bens Wunsch'], "freigegebene WG sichtbar"
    assert _titel(db, l['ben']) == ['Bens Wunsch'], "Haushalt 1 ist nicht freigegeben"

    bens = next(w for w in db.lade_sichtbare_wuensche(l['clara']) if w['title'] == 'Bens Wunsch')
    assert (bens['owner_name'], bens['owner_household'], bens['eigener_haushalt']) == ('Ben', 'WG', 0)


def test_ins_regal_darf_der_haushalt_entfernen_nur_der_besitzer(db, leute):
    l = leute
    w = db.speichere_wunsch(l['anna'], 'Annas Wunsch', note='gebunden')
    assert db.lade_wunsch(l['clara'], w)['note'] == 'gebunden', "Clara (gleicher Haushalt) darf übernehmen"
    assert db.lade_wunsch(l['ben'], w) is None, "fremder Haushalt nicht"
    assert not db.erfuelle_wunsch(l['ben'], w)
    assert not db.loesche_wunsch(l['clara'], w), "Entfernen nur durch Anna"
    assert db.erfuelle_wunsch(l['clara'], w), "gekauft -> Wunsch erfüllt"
    assert _titel(db, l['anna']) == []


def test_hinweis_wenn_das_buch_schon_da_ist(db, leute, buch_anlegen):
    l = leute
    db.setze_haushalt_freigabe(l['wg'], True)
    buch_anlegen(l['anna'], 'Haben wir', isbn='9783161484100')
    db.speichere_wunsch(l['ben'], 'Haben wir', isbn='9783161484100')
    db.speichere_wunsch(l['ben'], 'Ohne ISBN')

    wuensche = {w['title']: w for w in db.lade_sichtbare_wuensche(l['anna'])}
    assert wuensche['Haben wir']['im_regal_id'] is not None, "Ben wünscht es, wir haben es -> verleihen?"
    assert wuensche['Ohne ISBN']['im_regal_id'] is None
    assert db.lade_sichtbare_wuensche(l['ben'])[0]['im_regal_id'] is None, "Ben selbst hat es nicht"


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
    assert db.wunsch_cover_url(db.lade_sichtbare_wuensche(anna)[0]).startswith(f'/covers/wunsch_{w}.jpg?v=')
    db.loesche_wunsch(anna, w)
    assert not os.path.exists(pfad)


def test_ausleihen_aus_fremder_buecherei(db, leute, buch_anlegen):
    l = leute
    buch = buch_anlegen(l['ben'], 'Bens Buch', isbn='9783161484100')
    eigenes = buch_anlegen(l['anna'], 'Annas Buch')

    assert db.wunsch_aus_buecherei(l['anna'], buch) == ('nicht_erlaubt', None), "nicht freigegeben"
    db.setze_haushalt_freigabe(l['wg'], True)
    ergebnis, w = db.wunsch_aus_buecherei(l['anna'], buch)
    assert ergebnis == 'ok'
    assert db.wunsch_aus_buecherei(l['anna'], buch) == ('schon_da', w)
    assert db.wunsch_aus_buecherei(l['anna'], eigenes)[0] == 'nicht_erlaubt', "eigener Haushalt"

    wunsch = db.lade_sichtbare_wuensche(l['anna'])[0]
    assert (wunsch['title'], wunsch['isbn_13'], wunsch['bei_haushalt'], wunsch['bei_haushalt_id']) == \
        ('Bens Buch', '9783161484100', 'WG', l['wg'])

    # Buch wird in der WG gelöscht -> der Wunsch bleibt, nur ohne Herkunft
    db.loesche_buch_aus_db(buch)
    wunsch = db.lade_sichtbare_wuensche(l['anna'])[0]
    assert wunsch['title'] == 'Bens Buch' and wunsch['source_book_id'] is None and wunsch['bei_haushalt'] is None


def test_wuensche_verschwinden_mit_dem_nutzer(db, nutzer):
    anna = nutzer('Anna')
    db.speichere_wunsch(anna, 'Weg')
    db.loesche_user_aus_db(anna)
    with db.get_connection() as c:
        assert c.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0] == 0

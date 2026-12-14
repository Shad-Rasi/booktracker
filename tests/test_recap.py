"""Jahresrückblick: Berechnung ohne Oberfläche."""
import sys
from datetime import date
from pathlib import Path

import pytest

PROJEKT = Path(__file__).resolve().parent.parent


@pytest.fixture
def recap():
    """recap (und damit statistics) importieren und danach wieder vergessen – sonst würden
    spätere Seiten-Tests ihre @ui.page-Routen nicht neu registrieren (siehe conftest.db)."""
    vorher = set(sys.modules)
    import recap as modul
    yield modul
    for name in set(sys.modules) - vorher:
        if Path(getattr(sys.modules[name], '__file__', None) or '').resolve().parent == PROJEKT:
            del sys.modules[name]


def _d(cycle_id, book_id, titel, start, ende, seiten=300, autor='Autorin'):
    return {'cycle_id': cycle_id, 'book_id': book_id, 'status': 'READ', 'started_at': start,
            'finished_at': ende, 'title': titel, 'author': autor, 'pages': seiten}


def _log(cycle_id, datum, seiten, buch_seiten=300):
    return {'cycle_id': cycle_id, 'log_date': datum, 'pages_read': seiten, 'book_pages': buch_seiten}


DURCHGAENGE = [
    _d(1, 10, 'Altes Lieblingsbuch', '2024-05-01', '2024-05-20', 200, 'Pratchett'),
    _d(2, 11, 'Dick', '2025-01-02', '2025-03-01', 900, 'Pratchett'),
    _d(3, 12, 'Dünn', '2025-04-01', '2025-04-02', 120, 'Pratchett'),
    _d(4, 10, 'Altes Lieblingsbuch', '2025-06-01', '2025-06-10', 200, 'Pratchett'),
    _d(5, 13, 'Ohne Seiten', '', '2025-07-01', 0, 'Jemand'),
]
LOGS = [_log(2, '2025-01-10', 300, 900), _log(2, '2025-01-11', 300, 900), _log(2, '2025-01-12', 300, 900),
        _log(4, '2025-06-05', 50, 200)]


def test_kennzahlen_eines_jahres(recap):
    r = recap.berechne_recap(DURCHGAENGE, LOGS, '2025', genres_je_buch={11: ['Fantasy'], 12: ['Fantasy', 'Krimi']},
                             bewertungen={10: 5, 11: 4})
    assert r['buecher'] == 4
    assert r['seiten'] == 900 + 120 + 200 + 0, "gleiche Rechnung wie die Statistik"
    assert (r['vorjahr_buecher'], r['vorjahr_seiten']) == (1, 200)
    assert r['top_monat'] == 0 and r['monats_seiten'][0] == 900, "Seiten zählen im Monat der Lese-Einträge"
    assert r['lesetage'] == 4 and r['laengste_serie'] == 3
    assert r['laengstes']['title'] == 'Dick' and r['kuerzestes']['title'] == 'Dünn'
    assert (r['schnellstes']['title'], r['schnellstes']['tage']) == ('Dünn', 2)
    assert r['top_autor'] == ('Pratchett', 3)
    assert r['top_genre'] == ('Fantasy', 2)
    assert [b['title'] for b in r['lieblinge']] == ['Altes Lieblingsbuch']
    assert [b['title'] for b in r['wieder_gelesen']] == ['Altes Lieblingsbuch']
    assert r['buecher_ids'] == [11, 12, 10, 13]


def test_kein_rueckblick_ohne_daten(recap):
    assert recap.berechne_recap(DURCHGAENGE, LOGS, '2023') is None


def test_einzelnes_buch_ist_nicht_zugleich_duennstes_und_autor_braucht_zwei(recap):
    r = recap.berechne_recap([_d(1, 1, 'Allein', '2026-01-01', '2026-01-05', 250)], [], '2026')
    assert r['laengstes']['title'] == 'Allein' and r['kuerzestes'] is None
    assert r['top_autor'] is None and r['top_genre'] is None and r['lieblinge'] == []


def test_seiten_pro_tag_im_vergangenen_jahr(recap):
    r = recap.berechne_recap([_d(1, 1, 'Buch', '2025-01-01', '2025-12-31', 365)], [], '2025')
    assert r['seiten_pro_tag'] == 1.0
    assert recap.jahre_mit_daten(DURCHGAENGE, LOGS) == ['2025', '2024']


def test_ein_tag_ohne_eintraege_ist_nicht_das_schnellste(recap):
    durchgaenge = [_d(1, 1, 'Nur markiert', '2026-02-01', '2026-02-01', 500),
                   _d(2, 2, 'Echt an einem Tag', '2026-03-01', '2026-03-01', 150),
                   _d(3, 3, 'Drei Tage', '2026-04-01', '2026-04-03', 300)]
    r = recap.berechne_recap(durchgaenge, [], '2026')
    assert r['schnellstes']['title'] == 'Drei Tage', "Start = Ende ohne Lese-Eintrag zählt nicht"
    r = recap.berechne_recap(durchgaenge, [_log(2, '2026-03-01', 150, 150)], '2026')
    assert (r['schnellstes']['title'], r['schnellstes']['tage']) == ('Echt an einem Tag', 1)


def test_collage_waehlt_bei_vielen_buechern_die_besten(recap):
    viele = [_d(i, i, f'Buch {i}', '2026-01-01', f'2026-{1 + i % 12:02d}-{1 + i % 28:02d}', 100) for i in range(1, 81)]
    viele.sort(key=lambda d: d['finished_at'])
    r = recap.berechne_recap(viele, [], '2026', bewertungen={5: 5, 70: 4})
    assert len(r['collage_ids']) == recap.COLLAGE_MAX and r['collage_rest'] == 80 - recap.COLLAGE_MAX
    assert {5, 70} <= set(r['collage_ids']), "bestbewertete bleiben drin"
    assert r['collage_ids'] == [b for b in r['buecher_ids'] if b in set(r['collage_ids'])], "Lesereihenfolge"
    wenige = recap.berechne_recap(viele[:10], [], '2026')
    assert wenige['collage_rest'] == 0 and len(wenige['collage_ids']) == 10
    assert recap.collage_groesse(30)[0] != recap.collage_groesse(31)[0] != recap.collage_groesse(57)[0]


def test_laengste_serie(recap):
    tage = {date(2025, 1, 1), date(2025, 1, 2), date(2025, 1, 4), date(2025, 1, 5), date(2025, 1, 6)}
    assert recap._laengste_serie(tage) == 3
    assert recap._laengste_serie(set()) == 0

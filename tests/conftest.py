"""Gemeinsame Test-Einstellungen.

Die App arbeitet mit relativen Pfaden (data/database.db). Die Tests laufen deshalb
entweder in einem frischen Ordner (CI, Docker-Kopie) oder wechseln für Datenbank-Tests
in ein temporäres Verzeichnis. Liegt im aktuellen Ordner schon eine echte Datenbank,
brechen die Tests ab, statt sie zu verändern.
"""
import os
import sqlite3
import sys
from pathlib import Path

import pytest

pytest_plugins = ['nicegui.testing.user_plugin']
PROJEKT = Path(__file__).resolve().parent.parent


def pytest_sessionstart(session):
    if Path('data/database.db').exists() and not os.getenv('BOOKTRACKER_TESTS_ERLAUBEN'):
        pytest.exit(
            "Abbruch: Im aktuellen Ordner liegt data/database.db – die Seiten-Tests würden diese Daten "
            "verändern. Tests in einer Kopie des Projekts oder im CI ausführen (siehe tests/README.md).",
            returncode=2,
        )


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Frische, leere Datenbank in einem temporären Ordner (für reine Datenbank-Tests)."""
    vorher = set(sys.modules)
    monkeypatch.chdir(tmp_path)
    os.makedirs('data')
    import database
    database.init_db()
    yield database
    # Direkt importierte App-Module (z. B. settings) wieder vergessen: sonst registrieren
    # spätere Seiten-Tests ihre @ui.page-Routen nicht neu, weil der Import gecacht ist.
    for name in set(sys.modules) - vorher:
        datei = getattr(sys.modules[name], '__file__', None) or ''
        if Path(datei).resolve().parent == PROJEKT:
            del sys.modules[name]


@pytest.fixture
def nutzer(db):
    """Legt einen Testnutzer an und gibt seine ID zurück."""
    def anlegen(name):
        db.speichere_user_in_db(name)
        return db.get_user_id_by_name(name)
    return anlegen


@pytest.fixture
def buch_anlegen(db):
    """Buch per Formular-Logik speichern: buch_anlegen(user_id, 'Titel', status='READ', ...)."""
    def anlegen(user_id, titel, status='UNREAD', isbn='', start='', ende='', pages=300,
                rating=0, reihe='', band=0):
        return db.speichere_buch_in_db(
            None, user_id,
            {'title': titel, 'author': 'Autorin', 'isbn': isbn, 'pages': pages, 'special': False,
             'is_series': bool(reihe), 'series_name': reihe, 'series_number': band},
            {'status': status, 'rating': rating, 'started_at': start, 'finished_at': ende})
    return anlegen


def tabellen_leeren():
    """Nach Seiten-Tests (die im Projektordner der Kopie laufen) alle Inhalte entfernen."""
    if not os.path.exists('data/database.db'):
        return
    con = sqlite3.connect('data/database.db')
    for tabelle in ('wishlist', 'user_features', 'reading_logs', 'reading_cycles', 'book_genres', 'genres', 'user_books', 'books'):
        con.execute(f'DELETE FROM {tabelle}')
    # Haushalte zurück auf den Ausgangszustand: alle Nutzer in Haushalt 1, keine weiteren
    con.execute('UPDATE users SET household_id = 1')
    con.execute('DELETE FROM locations WHERE household_id != 1')
    con.execute('DELETE FROM households WHERE id != 1')
    con.commit()
    con.close()

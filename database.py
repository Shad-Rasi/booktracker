import os
import httpx
import sqlite3
import random
import tempfile
from datetime import datetime
from pathlib import Path

DB_PATH = Path("data/database.db")
DB_PATH.parent.mkdir(exist_ok=True)


class BuchExistiertBereits(Exception):
    """Wird geworfen, wenn ein neues Buch mit einer bereits vorhandenen ISBN angelegt werden soll."""
    def __init__(self, book_id):
        super().__init__(f"Buch mit dieser ISBN existiert bereits (ID {book_id})")
        self.book_id = book_id


def _isbn_oder_none(isbn):
    """Leere ISBNs als NULL speichern: UNIQUE erlaubt beliebig viele NULLs, aber nur einen Leerstring."""
    if isbn is None:
        return None
    isbn = str(isbn).strip()
    return isbn or None

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")  # Aktiviert Verknüpfungsschutz für relationale DBs
    # Zeilen lassen sich per Spaltenname lesen (b['title']) – Index und Entpacken funktionieren weiterhin
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initialisiert die erweiterten Tabellenstrukturen in der exakt richtigen Reihenfolge."""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 1. Benutzer (Basis-Tabelle, hat keine Fremdschlüssel)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE
            );
        """)
        
        # 2. Standorte (Basis-Tabelle, hat keine Fremdschlüssel)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS locations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT
            );
        """)
        
        # 3. Genres (WICHTIG: Muss VOR book_genres kommen, da user_id genutzt wird)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS genres (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                UNIQUE(user_id, name),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            );
        """)

        # 4. Globale Buchdaten (Nutzt locations)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                subtitle TEXT,
                author TEXT,
                translator TEXT,
                narrator TEXT,
                illustrator TEXT,
                editor TEXT,
                isbn_13 TEXT UNIQUE,
                isbn_10 TEXT,
                publisher TEXT,
                published_date TEXT,
                language TEXT,
                description TEXT,
                pages INTEGER DEFAULT 0,
                special BOOLEAN DEFAULT FALSE,
                is_series BOOLEAN DEFAULT FALSE,
                series_name TEXT,
                series_number INTEGER DEFAULT 0,
                location_id INTEGER,
                ownership TEXT DEFAULT 'OWNED',
                format TEXT DEFAULT 'PHYSICAL',
                quantity INTEGER DEFAULT 1,
                FOREIGN KEY (location_id) REFERENCES locations(id)
            );
        """)

        # 5. Buch-Genres Koppel-Tabelle (Nutzt books UND genres -> MUSS dahinter stehen!)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS book_genres (
                book_id INTEGER NOT NULL,
                genre_id INTEGER NOT NULL,
                PRIMARY KEY (book_id, genre_id),
                FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE,
                FOREIGN KEY (genre_id) REFERENCES genres(id) ON DELETE CASCADE
            );
        """)
        
        # 6. Benutzer-Buch-Verknüpfung (Nutzt users UND books)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_books (
                user_id INTEGER,
                book_id INTEGER,
                status TEXT DEFAULT 'UNREAD',
                rating INTEGER DEFAULT 0,
                started_at TEXT,
                finished_at TEXT,
                PRIMARY KEY (user_id, book_id),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
            );
        """)

        # 7. Autoren
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS authors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                bio TEXT,
                birth_date TEXT,
                death_date TEXT,
                image_url TEXT,
                local_image_path TEXT
            );
        """)

        # 8. Benutzer-Einstellungen
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            view_mode TEXT DEFAULT 'PAGINATED',
            dark_mode BOOLEAN DEFAULT 0,
            buch_vorschlag_aktiv BOOLEAN DEFAULT 0,
            api_priority TEXT DEFAULT 'isbn_de,google_books',
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        """)

        # 9. Lesezyklus
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS reading_cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            book_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'READING',
            started_at TEXT,
            finished_at TEXT,
            rating INTEGER DEFAULT 0,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(book_id) REFERENCES books(id) ON DELETE CASCADE
        )
        """)

        # 10. Leseprotokoll
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS reading_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cycle_id INTEGER NOT NULL,
            log_date TEXT NOT NULL,
            progress_page INTEGER NOT NULL,
            pages_read INTEGER NOT NULL,
            FOREIGN KEY(cycle_id) REFERENCES reading_cycles(id) ON DELETE CASCADE
        )
        """)
        
        # 11. Globale App-Einstellungen (z.B. ob die REST-API aktiv ist)
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """)

        # Standard-User und -Regale nur in Datenbanken vor den Haushalten (Migration 4) –
        # also bei einer ganz neuen Datenbank. Die Migration ordnet sie dann Haushalt 1 zu.
        if not _spalte_existiert(cursor, 'locations', 'household_id'):
            cursor.execute("SELECT COUNT(*) FROM users")
            if cursor.fetchone()[0] == 0:
                cursor.execute("INSERT INTO users (name) VALUES (?)", ("Booktracker User",))

            cursor.execute("SELECT COUNT(*) FROM locations")
            if cursor.fetchone()[0] == 0:
                cursor.execute("INSERT INTO locations (name) VALUES (?)", ("Wohnzimmer Hauptregal",))
                cursor.execute("INSERT INTO locations (name) VALUES (?)", ("Nachttisch",))
                cursor.execute("INSERT INTO locations (name) VALUES (?)", ("Arbeitszimmer",))

        conn.commit()

        # Ausstehende Datenbank-Updates (Migrationen) ausführen
        _migrationen_ausfuehren(conn)


# =========================================================================
# DATENBANK-MIGRATIONEN
# =========================================================================
# Die Datenbank trägt ihre Versionsnummer in "PRAGMA user_version". Beim Start werden
# alle Migrationen mit höherer Nummer genau EINMAL ausgeführt – jede in einer eigenen
# Transaktion. Vorher wird automatisch eine Sicherungskopie angelegt.
#
# Neue Migration hinzufügen: Funktion _migration_<nr>(cursor) schreiben und unten in
# MIGRATIONEN eintragen. Bestehende Migrationen NIE nachträglich ändern.

SICHERUNGS_DIR = Path("data/backups")
ANZAHL_SICHERUNGEN = 5  # ältere automatische Sicherungen werden gelöscht


def _spalte_existiert(cursor, tabelle, spalte):
    cursor.execute(f"PRAGMA table_info({tabelle})")
    return any(row['name'] == spalte for row in cursor.fetchall())


def _migration_1_altbestand(cursor):
    """Fasst die früheren Behelfs-Migrationen zusammen (vor dem Migrationssystem)."""
    # api_priority wurde nachträglich zu user_settings hinzugefügt
    if not _spalte_existiert(cursor, 'user_settings', 'api_priority'):
        cursor.execute("ALTER TABLE user_settings ADD COLUMN api_priority TEXT DEFAULT 'isbn_de,google_books'")
    # Leere ISBNs auf NULL setzen, damit mehrere Bücher ohne ISBN möglich sind
    cursor.execute("UPDATE books SET isbn_13 = NULL WHERE TRIM(isbn_13) = ''")


def _migration_2_durchgaenge(cursor):
    """Macht reading_cycles zur einzigen Quelle für Lesestatus und Lesedaten.

    Früher standen Status und Daten zusätzlich in user_books und liefen auseinander:
    - Bücher, die per Status-Auswahl auf "Gelesen" gesetzt wurden, hatten keinen Durchgang
      (oder einen, der für immer offen blieb).
    - Das Öffnen der Detailseite hat teils leere Durchgänge angelegt.
    Danach gilt: user_books.status/started_at/finished_at sind nur noch eine Kopie,
    die aus dem neuesten Durchgang abgeleitet wird.
    """
    def hat_logs(cycle_id):
        return cursor.execute("SELECT EXISTS(SELECT 1 FROM reading_logs WHERE cycle_id = ?)", (cycle_id,)).fetchone()[0]

    def letztes_logdatum(cycle_id):
        return cursor.execute("SELECT MAX(log_date) FROM reading_logs WHERE cycle_id = ?", (cycle_id,)).fetchone()[0]

    def offenen_wegraeumen(cycle_id, start):
        """Offener Durchgang, der nicht mehr offen sein darf: mit Seiten -> abgebrochen, ohne -> löschen."""
        if hat_logs(cycle_id):
            cursor.execute("UPDATE reading_cycles SET status = 'ABANDONED', finished_at = ? WHERE id = ?",
                           (letztes_logdatum(cycle_id) or start, cycle_id))
        else:
            cursor.execute("DELETE FROM reading_cycles WHERE id = ?", (cycle_id,))

    eintraege = cursor.execute("SELECT user_id, book_id, status, started_at, finished_at FROM user_books").fetchall()
    for user_id, book_id, status, ub_start, ub_ende in eintraege:
        ub_start = ub_start or None
        ub_ende = ub_ende or None
        offene = cursor.execute("""SELECT id, started_at FROM reading_cycles
                                   WHERE user_id = ? AND book_id = ? AND status = 'READING' ORDER BY id DESC""",
                                (user_id, book_id)).fetchall()
        hat_beendete = cursor.execute("""SELECT EXISTS(SELECT 1 FROM reading_cycles
                                         WHERE user_id = ? AND book_id = ? AND status != 'READING')""",
                                      (user_id, book_id)).fetchone()[0]

        if status == 'READ':
            if offene and not hat_beendete:
                # Typischer Altfall: Lesen begonnen, dann per Auswahl "Gelesen" gesetzt -> Durchgang abschließen
                neuester_id, neuester_start = offene[0]
                ende = ub_ende or letztes_logdatum(neuester_id) or neuester_start or ub_start
                cursor.execute("UPDATE reading_cycles SET status = 'READ', finished_at = ?, started_at = COALESCE(started_at, ?) WHERE id = ?",
                               (ende, ub_start, neuester_id))
                for cycle_id, start in offene[1:]:
                    offenen_wegraeumen(cycle_id, start)
            elif offene:
                for cycle_id, start in offene:
                    offenen_wegraeumen(cycle_id, start)
            elif not hat_beendete:
                cursor.execute("""INSERT INTO reading_cycles (user_id, book_id, status, started_at, finished_at)
                                  VALUES (?, ?, 'READ', ?, ?)""", (user_id, book_id, ub_start, ub_ende))
        elif status == 'READING':
            if offene:
                for cycle_id, start in offene[1:]:
                    offenen_wegraeumen(cycle_id, start)
            else:
                cursor.execute("""INSERT INTO reading_cycles (user_id, book_id, status, started_at)
                                  VALUES (?, ?, 'READING', ?)""", (user_id, book_id, ub_start))
        else:  # UNREAD
            for cycle_id, start in offene:
                offenen_wegraeumen(cycle_id, start)

    paare = cursor.execute("SELECT user_id, book_id FROM user_books UNION SELECT user_id, book_id FROM reading_cycles").fetchall()
    for user_id, book_id in paare:
        _status_synchronisieren(cursor, user_id, book_id)


def _migration_3_funktionen(cursor):
    """Zuschaltbare Funktionen pro Nutzer (siehe features.py).

    Der bisherige Schalter für den Buchvorschlag (user_settings.buch_vorschlag_aktiv) wird
    übernommen; die alte Spalte bleibt stehen, wird aber nicht mehr verwendet.
    """
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_features (
            user_id INTEGER NOT NULL,
            feature TEXT NOT NULL,
            aktiv INTEGER NOT NULL,
            PRIMARY KEY (user_id, feature),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    # Sehr alte Datenbanken kennen die Spalte noch nicht – dann gibt es nichts zu übernehmen.
    spalten = {zeile[1] for zeile in cursor.execute("PRAGMA table_info(user_settings)")}
    if 'buch_vorschlag_aktiv' in spalten:
        cursor.execute("""
            INSERT OR IGNORE INTO user_features (user_id, feature, aktiv)
            SELECT user_id, 'suggestion', 1 FROM user_settings WHERE buch_vorschlag_aktiv = 1
        """)


_BUECHER_SPALTEN = """
    title TEXT NOT NULL,
    subtitle TEXT,
    author TEXT,
    translator TEXT,
    narrator TEXT,
    illustrator TEXT,
    editor TEXT,
    isbn_13 TEXT,
    isbn_10 TEXT,
    publisher TEXT,
    published_date TEXT,
    language TEXT,
    description TEXT,
    pages INTEGER DEFAULT 0,
    special BOOLEAN DEFAULT FALSE,
    is_series BOOLEAN DEFAULT FALSE,
    series_name TEXT,
    series_number INTEGER DEFAULT 0,
    location_id INTEGER,
    ownership TEXT DEFAULT 'OWNED',
    format TEXT DEFAULT 'PHYSICAL',
    quantity INTEGER DEFAULT 1
"""


def _tabelle_tauschen(cursor, alt, neu):
    """Ersetzt Tabelle `alt` durch `neu` und behält den AUTOINCREMENT-Zähler.

    Ohne den Zähler bekämen neue Bücher wieder IDs von bereits gelöschten – und damit
    deren liegengebliebene Cover-Datei.
    """
    zaehler = cursor.execute("SELECT seq FROM sqlite_sequence WHERE name = ?", (alt,)).fetchone()
    cursor.execute(f"DROP TABLE {alt}")
    cursor.execute(f"ALTER TABLE {neu} RENAME TO {alt}")
    if zaehler:
        cursor.execute("DELETE FROM sqlite_sequence WHERE name = ?", (alt,))
        cursor.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)",
                       (alt, max(zaehler[0], cursor.execute(f"SELECT COALESCE(MAX(id), 0) FROM {alt}").fetchone()[0])))


def _migration_4_haushalte(cursor):
    """Mehrere Haushalte (getrennte Büchereien) in einer Installation.

    Jeder Nutzer, jedes Buch und jeder Standort gehört zu genau einem Haushalt. Alles
    Bestehende wird Haushalt 1. ISBN und Standortname sind nur noch je Haushalt eindeutig –
    das lässt sich in SQLite nicht nachträglich ändern, deshalb werden books und locations
    neu aufgebaut (läuft mit abgeschalteten Fremdschlüsseln, siehe _migrationen_ausfuehren).
    Lesedaten (Durchgänge, Einträge) bleiben beim Nutzer, auch wenn er umzieht.
    """
    cursor.execute("""
        CREATE TABLE households (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        )
    """)
    cursor.execute("INSERT INTO households (id, name) VALUES (1, 'Mein Haushalt')")
    cursor.execute("ALTER TABLE users ADD COLUMN household_id INTEGER NOT NULL DEFAULT 1 REFERENCES households(id)")

    # Standorte
    cursor.execute("""
        CREATE TABLE locations_neu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            household_id INTEGER NOT NULL REFERENCES households(id),
            name TEXT NOT NULL,
            description TEXT,
            UNIQUE(household_id, name)
        )
    """)
    cursor.execute("""INSERT INTO locations_neu (id, household_id, name, description)
                      SELECT id, 1, name, description FROM locations""")
    _tabelle_tauschen(cursor, 'locations', 'locations_neu')

    # Bücher: nur Spalten übernehmen, die die alte Tabelle wirklich hat
    cursor.execute(f"""
        CREATE TABLE books_neu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            {_BUECHER_SPALTEN},
            household_id INTEGER NOT NULL REFERENCES households(id),
            FOREIGN KEY (location_id) REFERENCES locations(id),
            UNIQUE(household_id, isbn_13)
        )
    """)
    vorhanden = {r['name'] for r in cursor.execute("PRAGMA table_info(books)")}
    neu = [r['name'] for r in cursor.execute("PRAGMA table_info(books_neu)")]
    spalten = [s for s in neu if s in vorhanden and s not in ('location_id', 'household_id')]
    liste = ', '.join(spalten)
    # Verweise auf nicht (mehr) vorhandene Standorte werden dabei geleert
    standort = ("CASE WHEN location_id IN (SELECT id FROM locations) THEN location_id END"
                if 'location_id' in vorhanden else "NULL")
    cursor.execute(f"""
        INSERT INTO books_neu ({liste}, location_id, household_id)
        SELECT {liste}, {standort}, 1 FROM books
    """)
    _tabelle_tauschen(cursor, 'books', 'books_neu')


_migration_4_haushalte.fremdschluessel_aus = ('users', 'locations', 'books')


def _migration_5_freigabe(cursor):
    """Haushalte können ihre Bücher für andere Haushalte sichtbar machen (nur ansehen)."""
    cursor.execute("ALTER TABLE households ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")


def _migration_6_wunschliste(cursor):
    """Wunschliste pro Nutzer – eigene Tabelle, damit Wünsche nie in Regal oder Statistik landen.
    source_book_id: Wunsch aus einer freigegebenen fremden Bücherei ("ausleihen")."""
    cursor.execute("""
        CREATE TABLE wishlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            author TEXT,
            isbn_13 TEXT,
            note TEXT,
            source_book_id INTEGER REFERENCES books(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL
        )
    """)


MIGRATIONEN = [
    (1, _migration_1_altbestand),
    (2, _migration_2_durchgaenge),
    (3, _migration_3_funktionen),
    (4, _migration_4_haushalte),
    (5, _migration_5_freigabe),
    (6, _migration_6_wunschliste),
]


def datenbank_als_bytes():
    """Konsistente Kopie der Datenbank (SQLite-Backup-API), auch während gleichzeitig geschrieben wird."""
    with tempfile.TemporaryDirectory() as ordner:
        ziel = os.path.join(ordner, 'database.db')
        quelle = sqlite3.connect(DB_PATH)
        try:
            kopie = sqlite3.connect(ziel)
            try:
                quelle.backup(kopie)
            finally:
                kopie.close()
        finally:
            quelle.close()
        with open(ziel, 'rb') as f:
            return f.read()


def _sicherung_anlegen(conn, ziel_version):
    """Kopiert die Datenbank nach data/backups/, bevor Migrationen laufen."""
    SICHERUNGS_DIR.mkdir(parents=True, exist_ok=True)
    zeit = datetime.now().strftime('%Y%m%d-%H%M%S')
    ziel = SICHERUNGS_DIR / f"database_vor_v{ziel_version}_{zeit}.db"
    with sqlite3.connect(ziel) as kopie:
        conn.backup(kopie)  # konsistente Kopie über die SQLite-Backup-API
    kopie.close()

    # Nur die neuesten automatischen Sicherungen behalten
    alte = sorted(SICHERUNGS_DIR.glob("database_vor_v*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    for datei in alte[ANZAHL_SICHERUNGEN:]:
        try:
            datei.unlink()
        except OSError:
            pass
    return ziel


def _migrationen_ausfuehren(conn):
    cursor = conn.cursor()
    version = cursor.execute("PRAGMA user_version").fetchone()[0]
    ausstehend = [(nr, funktion) for nr, funktion in MIGRATIONEN if nr > version]
    if not ausstehend:
        return

    # Sicherung nur, wenn es überhaupt schon Daten gibt (nicht bei einer frischen Datenbank)
    hat_daten = cursor.execute("SELECT EXISTS(SELECT 1 FROM books)").fetchone()[0]
    if hat_daten:
        pfad = _sicherung_anlegen(conn, ausstehend[-1][0])
        print(f"[Datenbank] Sicherung vor Update angelegt: {pfad}", flush=True)

    for nr, funktion in ausstehend:
        # Tabellen-Umbauten (DROP + RENAME) brauchen abgeschaltete Fremdschlüssel, sonst würde
        # DROP TABLE books per ON DELETE CASCADE alle Lesedaten mitlöschen. Das Pragma wirkt nur
        # außerhalb einer Transaktion; geprüft wird danach mit foreign_key_check.
        # Das Attribut nennt die umgebauten Tabellen, deren Verweise danach geprüft werden.
        ohne_fremdschluessel = getattr(funktion, 'fremdschluessel_aus', ())
        if ohne_fremdschluessel:
            cursor.execute("PRAGMA foreign_keys = OFF")
        try:
            cursor.execute("BEGIN")
            funktion(cursor)
            if ohne_fremdschluessel:
                for tabelle in ohne_fremdschluessel:
                    fehler = cursor.execute(f"PRAGMA foreign_key_check({tabelle})").fetchall()
                    if fehler:
                        raise RuntimeError(f"Fremdschlüssel verletzt in {tabelle}: {len(fehler)} Zeile(n)")
            cursor.execute(f"PRAGMA user_version = {int(nr)}")
            conn.commit()
            print(f"[Datenbank] Update {nr} ({funktion.__name__}) ausgeführt", flush=True)
        except Exception:
            conn.rollback()
            print(f"[Datenbank] FEHLER bei Update {nr} ({funktion.__name__}) – Änderungen zurückgerollt", flush=True)
            raise
        finally:
            if ohne_fremdschluessel:
                cursor.execute("PRAGMA foreign_keys = ON")


# Haushalt des Nutzers als Unterabfrage – Parameter ist die user_id. Alle Bücher- und
# Standort-Abfragen filtern damit, so muss kein Aufrufer den Haushalt selbst mitgeben.
_HAUSHALT_VON = "(SELECT household_id FROM users WHERE id = ?)"


def hole_buch_durch_isbn(user_id, isbn):
    """Liefert (id, title) des Buchs mit dieser ISBN-13 im Haushalt des Nutzers oder None."""
    isbn = _isbn_oder_none(isbn)
    if not isbn:
        return None
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT id, title FROM books WHERE isbn_13 = ? AND household_id = {_HAUSHALT_VON}",
                       (isbn, user_id))
        return cursor.fetchone()


def lade_app_setting(key, default=None):
    """Liest eine globale (nicht benutzerspezifische) Einstellung."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row else default


def speichere_app_setting(key, value):
    """Speichert eine globale (nicht benutzerspezifische) Einstellung dauerhaft."""
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value))
        )
        conn.commit()


def get_user_id_by_name(username):
    """Holt die ID des ausgewählten Benutzers aus der Datenbank."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM users WHERE name = ?", (username,))
        row = cursor.fetchone()
        return row[0] if row else None
        
def speichere_user_in_db(name, household_id=None):
    """Legt einen neuen User im angegebenen Haushalt an (ohne Angabe: im ersten Haushalt)
    und verknüpft ihn mit den Büchern dieses Haushalts."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()

            # 1. Prüfen, ob der User bereits existiert
            cursor.execute("SELECT id FROM users WHERE name = ?", (name,))
            if cursor.fetchone():
                return False

            if household_id is None:
                household_id = cursor.execute("SELECT MIN(id) FROM households").fetchone()[0]

            # 2. Den neuen User in die Tabelle schreiben
            cursor.execute("INSERT INTO users (name, household_id) VALUES (?, ?)", (name, household_id))
            neue_user_id = cursor.lastrowid # Die gerade erzeugte ID abgreifen

            # 3. AUTOMATISIERUNG: Alle Bücher des Haushalts ermitteln
            cursor.execute("SELECT id FROM books WHERE household_id = ?", (household_id,))
            alle_buch_ids = [row[0] for row in cursor.fetchall()]
            
            # 4. Jedes Buch mit dem Status 'UNREAD' für den neuen User verknüpfen
            for b_id in alle_buch_ids:
                cursor.execute("""
                    INSERT OR IGNORE INTO user_books (user_id, book_id, status) 
                    VALUES (?, ?, 'UNREAD')
                """, (neue_user_id, b_id))
                
            conn.commit()
            return True
    except Exception as e:
        print(f"Fehler beim Erstellen des Users und Verknüpfen der Bücher: {str(e)}")
        return False

def loesche_user_aus_db(user_id):
    """Löscht einen Benutzer und kaskadiert alle seine Daten (Logs, Zyklen, Verknüpfungen)."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            # Da sqlite foreign keys aktiv sind (PRAGMA), müssen wir verknüpfte Logs, 
            # Zyklen und user_books manuell oder über Kaskade löschen. 
            # Sicherer Weg zu Fuß, falls ON DELETE CASCADE nicht überall definiert war:
            
            # 1. Alle cycle_ids dieses Users holen
            cursor.execute("SELECT id FROM reading_cycles WHERE user_id = ?", (user_id,))
            cycle_ids = [row[0] for row in cursor.fetchall()]
            
            if cycle_ids:
                platzhalter = ",".join(["?"] * len(cycle_ids))
                # Logs löschen
                cursor.execute(f"DELETE FROM reading_logs WHERE cycle_id IN ({platzhalter})", cycle_ids)
            
            # Zyklen löschen
            cursor.execute("DELETE FROM reading_cycles WHERE user_id = ?", (user_id,))
            # User-Buchverknüpfungen löschen
            cursor.execute("DELETE FROM user_books WHERE user_id = ?", (user_id,))
            # Den User selbst löschen
            cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
            
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Löschen des Benutzers: {e}")
            return False


# Gemeinsame Spaltenliste für lade_buecher_aus_db und lade_buch (Zugriff per Name, z.B. b['title']).
# status/rating sind None, wenn der Nutzer (noch) keinen Eintrag hat;
# started_at/finished_at stammen aus dem neuesten Lesedurchgang.
_BUCH_ABFRAGE = '''
            SELECT
                b.id, b.title, b.author, b.isbn_13, b.pages,
                ub.status, ub.rating, b.special,
                b.is_series, b.series_name, b.series_number,
                ub.started_at, ub.finished_at,
                b.subtitle, b.translator, b.narrator, b.illustrator, b.editor,
                b.isbn_10, b.publisher, b.published_date, b.language, b.description,
                b.format, b.ownership, b.quantity, b.location_id, l.name AS location_name
            FROM books b
            LEFT JOIN user_books ub ON b.id = ub.book_id AND ub.user_id = ?
            LEFT JOIN locations l ON b.location_id = l.id
'''


def lade_buecher_aus_db(user_id):
    """Alle Bücher des Haushalts inklusive Details und Nutzerstatus, nach Titel sortiert."""
    with get_connection() as conn:
        return conn.execute(_BUCH_ABFRAGE + f" WHERE b.household_id = {_HAUSHALT_VON} ORDER BY LOWER(b.title) ASC",
                            (user_id, user_id)).fetchall()


def lade_buch(user_id, book_id):
    """Genau ein Buch des Haushalts (gleiche Spalten wie lade_buecher_aus_db) oder None."""
    with get_connection() as conn:
        return conn.execute(_BUCH_ABFRAGE + f" WHERE b.id = ? AND b.household_id = {_HAUSHALT_VON}",
                            (user_id, book_id, user_id)).fetchone()

def speichere_buch_in_db(active_id, user_id, book_data, user_data):
    """Fügt ein Buch mit allen erweiterten Metadaten hinzu oder aktualisiert es.
    
    Format, Besitzstatus und Menge sind jetzt global beim Buch gespeichert!

    Wirft BuchExistiertBereits, wenn ein NEUES Buch mit einer bereits vorhandenen ISBN
    angelegt werden soll (statt das vorhandene Buch stillschweigend zu überschreiben).
    """
    isbn_13 = _isbn_oder_none(book_data.get('isbn'))

    with get_connection() as conn:
        cursor = conn.cursor()

        if active_id is None:
            haushalt = cursor.execute("SELECT household_id FROM users WHERE id = ?", (user_id,)).fetchone()
            if haushalt is None:
                raise ValueError(f"Unbekannter Nutzer: {user_id}")
            haushalt = haushalt[0]
            if isbn_13:
                cursor.execute("SELECT id FROM books WHERE isbn_13 = ? AND household_id = ?", (isbn_13, haushalt))
                vorhanden = cursor.fetchone()
                if vorhanden:
                    raise BuchExistiertBereits(vorhanden[0])

            # Neues Buch gehört zum Haushalt des Nutzers, der es anlegt
            cursor.execute(
                """INSERT INTO books
                   (title, subtitle, author, translator, narrator, illustrator, editor,
                    isbn_13, isbn_10, publisher, published_date, language, description,
                    pages, special, is_series, series_name, series_number, location_id,
                    ownership, format, quantity, household_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (book_data['title'], book_data.get('subtitle'), book_data['author'],
                 book_data.get('translator'), book_data.get('narrator'), book_data.get('illustrator'), book_data.get('editor'),
                 isbn_13, book_data.get('isbn_10'), book_data.get('publisher'),
                 book_data.get('published_date'), book_data.get('language'), book_data.get('description'),
                 book_data['pages'], book_data['special'], book_data['is_series'],
                 book_data['series_name'], book_data['series_number'], book_data.get('location_id'),
                 user_data.get('ownership', 'OWNED'), user_data.get('format', 'PHYSICAL'), user_data.get('quantity', 1),
                 haushalt)
            )
            # ID des gerade angelegten Buches (NICHT über die ISBN suchen – die kann leer sein)
            book_id = cursor.lastrowid
        else:
            book_id = active_id
            # 2. NEU: Auch beim Update die Werte in der 'books' Tabelle aktualisieren
            cursor.execute(
                """UPDATE books SET 
                   title = ?, subtitle = ?, author = ?, translator = ?, narrator = ?, illustrator = ?, editor = ?,
                   isbn_13 = ?, isbn_10 = ?, publisher = ?, published_date = ?, language = ?, description = ?,
                   pages = ?, special = ?, is_series = ?, series_name = ?, series_number = ?, location_id = ?,
                   ownership = ?, format = ?, quantity = ? -- HIERHER VERSCHOBEN
                   WHERE id = ?""",
                (book_data['title'], book_data.get('subtitle'), book_data['author'],
                 book_data.get('translator'), book_data.get('narrator'), book_data.get('illustrator'), book_data.get('editor'),
                 isbn_13, book_data.get('isbn_10'), book_data.get('publisher'),
                 book_data.get('published_date'), book_data.get('language'), book_data.get('description'),
                 book_data['pages'], book_data['special'], book_data['is_series'],
                 book_data['series_name'], book_data['series_number'], book_data.get('location_id'),
                 user_data.get('ownership', 'OWNED'), user_data.get('format', 'PHYSICAL'), user_data.get('quantity', 1), book_id)
            )
        
        # 3. Bewertung gehört zum Buch, Status und Daten zu den Durchgängen
        cursor.execute("INSERT OR IGNORE INTO user_books (user_id, book_id, status, rating) VALUES (?, ?, 'UNREAD', 0)",
                       (user_id, book_id))
        cursor.execute("UPDATE user_books SET rating = ? WHERE user_id = ? AND book_id = ?",
                       (user_data.get('rating', 0), user_id, book_id))
        # Formular/Import: Daten gelten für den neuesten Durchgang ('' = leer, nichts wird erfunden)
        _lesestatus_anwenden(cursor, user_id, book_id, user_data.get('status', 'UNREAD'),
                             start=user_data.get('started_at', ''), ende=user_data.get('finished_at', ''))
        conn.commit()

        return book_id

def loesche_buch_aus_db(book_id):
    """Entfernt das Buch und die Verknüpfungen komplett über Kaskadierung."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM user_books WHERE book_id = ?", (book_id,))
        cursor.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()

def lade_alle_regale(user_id):
    """Lädt die Regale/Standorte des Haushalts für Formular-Dropdowns."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT id, name FROM locations WHERE household_id = {_HAUSHALT_VON} ORDER BY name ASC",
                       (user_id,))
        return cursor.fetchall()

def speichere_regal_in_db(user_id, name, description=""):
    """Fügt ein neues Bücherregal/Standort im Haushalt des Nutzers ein."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(f"INSERT INTO locations (household_id, name, description) VALUES ({_HAUSHALT_VON}, ?, ?)",
                           (user_id, name, description))
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False # Name existiert im Haushalt schon (UNIQUE)

def loesche_regal_aus_db(location_id):
    """Setzt die location_id bei betroffenen Büchern auf NULL und löscht das Regal."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            # 1. Bücher in diesem Regal wieder freistellen
            cursor.execute("UPDATE books SET location_id = NULL WHERE location_id = ?", (location_id,))
            # 2. Das Regal selbst löschen
            cursor.execute("DELETE FROM locations WHERE id = ?", (location_id,))
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Löschen des Regals: {e}")
            return False

def lade_alle_autoren_aus_db(user_id):
    """
    Holt alle Autoren aus der globalen Tabelle, von denen im Haushalt des Nutzers
    Bücher existieren. Autoren selbst (Bio, Bild) gehören allen Haushalten gemeinsam.
    Stellt sicher, dass neue Autoren aus der 'books'-Tabelle in 'authors' eingepflegt werden.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 1. Schritt: Alle Autorennamen aus der books-Tabelle sauber getrimmt 
        # in die globale authors-Tabelle schubsen, falls sie dort fehlen.
        cursor.execute("""
            INSERT OR IGNORE INTO authors (name)
            SELECT DISTINCT TRIM(author)
            FROM books
            WHERE author IS NOT NULL AND author != ''
        """)
        conn.commit()
        
        # 2. Schritt: Genau die Autoren ausgeben, die auch wirklich ein Buch im System haben.
        cursor.execute(f"""
            SELECT DISTINCT a.id, a.name, a.bio, a.image_url, a.local_image_path
            FROM authors a
            JOIN books b ON TRIM(b.author) = a.name
            WHERE b.household_id = {_HAUSHALT_VON}
            ORDER BY a.name ASC
        """, (user_id,))
        
        return cursor.fetchall()

def lade_autor_details(autor_id):
    """Holt die Metadaten eines einzelnen Autors."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name, bio, birth_date, death_date, image_url, local_image_path FROM authors WHERE id = ?", (autor_id,))
        return cursor.fetchone()

def hole_autoren_id_durch_name(user_id, autor_name):
    """
    Sucht die ID eines Autors anhand seines exakten Namens.
    Stellt sicher, dass der Autor in der 'authors'-Tabelle existiert, 
    wenn er in den Büchern des Benutzers vorkommt.
    """
    if not autor_name:
        return None
        
    sauberer_name = autor_name.strip()
    
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 1. Versuch: Schauen, ob der Autor bereits existiert
        cursor.execute("SELECT id FROM authors WHERE name = ?", (sauberer_name,))
        row = cursor.fetchone()
        if row:
            return row[0]
            
        # 2. Sicherheitsnetz: Falls die authors-Tabelle verzögert gefüllt wird, 
        # legen wir den Eintrag schnell an (wird durch lade_alle_autoren_aus_db ohnehin synchronisiert)
        try:
            cursor.execute("INSERT OR IGNORE INTO authors (name) VALUES (?)", (sauberer_name,))
            conn.commit()
            
            # ID des neu erzeugten Autors zurückliefern
            cursor.execute("SELECT id FROM authors WHERE name = ?", (sauberer_name,))
            row = cursor.fetchone()
            return row[0] if row else None
        except sqlite3.Error:
            return None

def lade_buecher_von_autor(user_id, autoren_name):
    """Holt alle Bücher eines spezifischen Autors aus der globalen Tabelle inklusive benutzerspezifischer Daten."""
    with get_connection() as conn:
        cursor = conn.cursor()
        # Ein LEFT JOIN sorgt dafür, dass das Buch IMMER geladen wird, 
        # auch wenn in user_books noch kein Eintrag für diesen User existiert.
        cursor.execute(f"""
            SELECT b.id, b.title, b.author, b.isbn_13, b.pages, ub.status, ub.rating, b.published_date, b.ownership,
                   b.is_series, b.series_name, b.series_number
            FROM books b
            LEFT JOIN user_books ub ON b.id = ub.book_id AND ub.user_id = ?
            WHERE TRIM(b.author) = TRIM(?) AND b.household_id = {_HAUSHALT_VON}
        """, (user_id, autoren_name, user_id))
        return cursor.fetchall()

def aktualisiere_autor_in_db(autor_id, bio, birth, death, image_url=None):
    """Speichert die Metadaten und lädt das Profilbild lokal herunter."""
    local_path = None
    
    if image_url:
        # Ordner für Autorenfotos sicherstellen
        storage_dir = os.path.join('data', 'authors')
        os.makedirs(storage_dir, exist_ok=True)
        
        filename = f"author_{autor_id}.jpg"
        target_path = os.path.join(storage_dir, filename)
        
        try:
            # Bild synchron herunterladen
            with httpx.Client() as client:
                res = client.get(image_url, timeout=10.0)
                if res.status_code == 200 and len(res.content) > 1000:
                    with open(target_path, 'wb') as f:
                        f.write(res.content)
                    # Der Pfad, den NiceGUI über statische Routen ausliest
                    local_path = f"/authors/{filename}"
        except Exception as e:
            print(f"Fehler beim Download des Autorenfotos: {e}")

    with get_connection() as conn:
        cursor = conn.cursor()
        if local_path:
            cursor.execute("""
                UPDATE authors 
                SET bio = ?, birth_date = ?, death_date = ?, image_url = ?, local_image_path = ? 
                WHERE id = ?
            """, (bio, birth, death, image_url, local_path, autor_id))
        else:
            cursor.execute("""
                UPDATE authors 
                SET bio = ?, birth_date = ?, death_date = ?, image_url = ? 
                WHERE id = ?
            """, (bio, birth, death, image_url, autor_id))
        conn.commit()

def lade_aktuelle_buecher(user_id):
    """Holt alle Bücher, die der User aktuell auf dem Status 'READING' hat."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT b.id, b.title, b.pages
            FROM books b
            JOIN user_books ub ON b.id = ub.book_id
            WHERE ub.user_id = ? AND ub.status = 'READING' AND b.household_id = {_HAUSHALT_VON}
            ORDER BY b.title ASC
        """, (user_id, user_id))
        return cursor.fetchall()

# =========================================================================
# LESESTATUS & DURCHGÄNGE
# =========================================================================
# Die EINZIGE Quelle für Lesestatus und Lesedaten sind die Durchgänge (reading_cycles).
# Ein Durchgang ist READING (offen), READ (abgeschlossen) oder ABANDONED (abgebrochen).
# user_books.status/started_at/finished_at sind nur eine Kopie des neuesten Durchgangs,
# damit Regal-Filter & Co. einfach bleiben. Sie werden NUR über _status_synchronisieren
# geschrieben – niemals direkt. Die Bewertung (rating) gehört weiterhin zum Buch.

LESESTATUS = ('UNREAD', 'READING', 'READ', 'ABANDONED')


def _heute():
    return datetime.now().strftime('%Y-%m-%d')


def _neuester_zyklus(cursor, user_id, book_id):
    """Offener Durchgang zuerst, sonst der mit dem jüngsten Datum. -> (id, status, started_at, finished_at)"""
    return cursor.execute("""
        SELECT id, status, started_at, finished_at FROM reading_cycles
        WHERE user_id = ? AND book_id = ?
        ORDER BY (status = 'READING') DESC, COALESCE(finished_at, started_at, '') DESC, id DESC
        LIMIT 1
    """, (user_id, book_id)).fetchone()


def _status_synchronisieren(cursor, user_id, book_id):
    """Leitet den Buchstatus aus dem neuesten Durchgang ab und schreibt ihn nach user_books."""
    zyklus = _neuester_zyklus(cursor, user_id, book_id)
    status, start, ende = (zyklus['status'], zyklus['started_at'], zyklus['finished_at']) if zyklus else ('UNREAD', None, None)
    cursor.execute("INSERT OR IGNORE INTO user_books (user_id, book_id, status, rating) VALUES (?, ?, 'UNREAD', 0)",
                   (user_id, book_id))
    cursor.execute("UPDATE user_books SET status = ?, started_at = ?, finished_at = ? WHERE user_id = ? AND book_id = ?",
                   (status, start, ende, user_id, book_id))
    return status


def _letztes_logdatum(cursor, cycle_id):
    return cursor.execute("SELECT MAX(log_date) FROM reading_logs WHERE cycle_id = ?", (cycle_id,)).fetchone()[0]


def _lesestatus_anwenden(cursor, user_id, book_id, status, start=None, ende=None, standard_datum=None):
    """Übersetzt einen gewünschten Status in Änderungen an den Durchgängen.

    start/ende: None = nicht ändern, '' = leeren, sonst setzen.
    standard_datum: wird genommen, wenn ein Durchgang neu beginnt oder endet und kein Datum angegeben ist
                    (Status-Auswahl: heute; Formular/Import: None = kein Datum).
    Gibt den tatsächlichen (abgeleiteten) Status zurück.
    """
    if status not in LESESTATUS:
        status = 'UNREAD'

    def wert(angegeben, ersatz):
        x = angegeben if angegeben is not None else ersatz
        return x or None

    offen = cursor.execute("""SELECT id FROM reading_cycles WHERE user_id = ? AND book_id = ? AND status = 'READING'
                              ORDER BY id DESC LIMIT 1""", (user_id, book_id)).fetchone()
    offen_id = offen[0] if offen else None
    neuester = _neuester_zyklus(cursor, user_id, book_id)
    abgebrochen_id = neuester['id'] if neuester and neuester['status'] == 'ABANDONED' else None
    beendet_id = neuester['id'] if neuester and neuester['status'] in ('READ', 'ABANDONED') else None

    def daten_setzen(cycle_id):
        if start is not None:
            cursor.execute("UPDATE reading_cycles SET started_at = ? WHERE id = ?", (start or None, cycle_id))
        if ende is not None:
            cursor.execute("UPDATE reading_cycles SET finished_at = ? WHERE id = ?", (ende or None, cycle_id))

    if status == 'READING':
        if offen_id:
            daten_setzen(offen_id)
        elif beendet_id:
            # Status-Auswahl/Formular korrigieren den AKTUELLEN Durchgang: wieder öffnen statt einen
            # zweiten anzulegen. Bisher gelesene Seiten bleiben erhalten. (Neuer Durchgang: "Erneut lesen".)
            cursor.execute("UPDATE reading_cycles SET status = 'READING', finished_at = NULL WHERE id = ?", (beendet_id,))
            if start is not None:
                cursor.execute("UPDATE reading_cycles SET started_at = ? WHERE id = ?", (start or None, beendet_id))
        else:
            cursor.execute("INSERT INTO reading_cycles (user_id, book_id, status, started_at) VALUES (?, ?, 'READING', ?)",
                           (user_id, book_id, wert(start, standard_datum)))

    elif status == 'READ':
        ziel = offen_id or abgebrochen_id
        if ziel:
            cursor.execute("UPDATE reading_cycles SET status = 'READ', finished_at = ? WHERE id = ?",
                           (wert(ende, standard_datum), ziel))
            if start is not None:
                cursor.execute("UPDATE reading_cycles SET started_at = ? WHERE id = ?", (start or None, ziel))
        elif neuester:  # schon gelesen: nur die Daten des letzten Durchgangs anpassen
            daten_setzen(neuester['id'])
        else:
            cursor.execute("""INSERT INTO reading_cycles (user_id, book_id, status, started_at, finished_at)
                              VALUES (?, ?, 'READ', ?, ?)""",
                           (user_id, book_id, wert(start, standard_datum), wert(ende, standard_datum)))

    elif status == 'ABANDONED':
        if offen_id:
            cursor.execute("UPDATE reading_cycles SET status = 'ABANDONED', finished_at = ? WHERE id = ?",
                           (wert(ende, _letztes_logdatum(cursor, offen_id) or standard_datum), offen_id))
            if start is not None:
                cursor.execute("UPDATE reading_cycles SET started_at = ? WHERE id = ?", (start or None, offen_id))
        elif abgebrochen_id:
            daten_setzen(abgebrochen_id)
        # ohne offenen Durchgang gibt es nichts abzubrechen

    else:  # UNREAD: offenen Durchgang beenden – mit Seiten als "abgebrochen", ohne Seiten einfach löschen
        if offen_id:
            letztes = _letztes_logdatum(cursor, offen_id)
            if letztes:
                cursor.execute("UPDATE reading_cycles SET status = 'ABANDONED', finished_at = ? WHERE id = ?",
                               (letztes, offen_id))
            else:
                cursor.execute("DELETE FROM reading_cycles WHERE id = ?", (offen_id,))
        # Abgeschlossene Durchgänge bleiben bestehen (Lesehistorie). Sie lassen sich einzeln löschen.

    return _status_synchronisieren(cursor, user_id, book_id)


def setze_lesestatus(user_id, book_id, status):
    """Status-Auswahl auf der Detailseite. Gibt den tatsächlichen Status zurück
    (kann abweichen, z.B. UNREAD bei einem Buch mit abgeschlossenen Durchgängen)."""
    with get_connection() as conn:
        ergebnis = _lesestatus_anwenden(conn.cursor(), user_id, book_id, status, standard_datum=_heute())
        conn.commit()
        return ergebnis


def lade_bewertungen(user_id):
    """{book_id: Sterne} aller bewerteten Bücher des Nutzers – auch aus einem früheren Haushalt
    (gehört zur eigenen Lesehistorie, z.B. für den Jahresrückblick)."""
    with get_connection() as conn:
        return {r['book_id']: r['rating'] for r in conn.execute(
            "SELECT book_id, rating FROM user_books WHERE user_id = ? AND rating > 0", (user_id,))}


def setze_bewertung(user_id, book_id, rating):
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT OR IGNORE INTO user_books (user_id, book_id, status, rating) VALUES (?, ?, 'UNREAD', 0)",
                       (user_id, book_id))
        cursor.execute("UPDATE user_books SET rating = ? WHERE user_id = ? AND book_id = ?", (int(rating), user_id, book_id))
        conn.commit()


def hole_aktiven_zyklus(user_id, book_id):
    """ID des offenen Durchgangs oder None (legt NICHTS an)."""
    with get_connection() as conn:
        row = conn.execute("""SELECT id FROM reading_cycles WHERE user_id = ? AND book_id = ? AND status = 'READING'
                              ORDER BY id DESC LIMIT 1""", (user_id, book_id)).fetchone()
        return row[0] if row else None


def hole_oder_erstelle_aktiven_zyklus(user_id, book_id, wunsch_datum=None):
    """Holt den offenen Durchgang oder beginnt einen neuen (Buchstatus wird dann READING)."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id FROM reading_cycles
            WHERE user_id = ? AND book_id = ? AND status = 'READING'
            ORDER BY id DESC LIMIT 1
        """, (user_id, book_id))
        row = cursor.fetchone()

        if row:
            return row[0]

        cursor.execute("INSERT INTO reading_cycles (user_id, book_id, status, started_at) VALUES (?, ?, 'READING', ?)",
                       (user_id, book_id, wunsch_datum or _heute()))
        neue_id = cursor.lastrowid
        _status_synchronisieren(cursor, user_id, book_id)
        conn.commit()
        return neue_id

def hole_letzte_seite_aus_logs(cycle_id):
    """Ermittelt den letzten bekannten Seitenstand dieses Durchgangs."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT progress_page FROM reading_logs 
            WHERE cycle_id = ? 
            ORDER BY log_date DESC, id DESC LIMIT 1
        """, (cycle_id,))
        row = cursor.fetchone()
        return row[0] if row else 0

def hole_aktuelle_lesezeiten(user_id, book_id):
    """Daten des neuesten Durchgangs: (started_at, finished_at, status) oder (None, None, None)."""
    with get_connection() as conn:
        zyklus = _neuester_zyklus(conn.cursor(), user_id, book_id)
        if not zyklus:
            return None, None, None
        return zyklus['started_at'], zyklus['finished_at'], zyklus['status']

def schliesse_aktiven_zyklus_ab(user_id, book_id, end_datum=None):
    """Schließt den offenen Durchgang als gelesen ab (Buchstatus wird READ)."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE reading_cycles
            SET status = 'READ', finished_at = ?
            WHERE user_id = ? AND book_id = ? AND status = 'READING'
        """, (end_datum or _heute(), user_id, book_id))
        _status_synchronisieren(cursor, user_id, book_id)
        conn.commit()

def initialisiere_reread_status(user_id, book_id):
    """Beginnt einen neuen Durchgang ab heute (frühere Durchgänge bleiben in der Historie)."""
    heute = _heute()
    with get_connection() as conn:
        cursor = conn.cursor()
        # Sicherheitsnetz: ein noch offener Durchgang wird zuerst abgeschlossen
        cursor.execute("""
            UPDATE reading_cycles
            SET status = 'READ', finished_at = ?
            WHERE user_id = ? AND book_id = ? AND status = 'READING'
        """, (heute, user_id, book_id))
        cursor.execute("INSERT INTO reading_cycles (user_id, book_id, status, started_at) VALUES (?, ?, 'READING', ?)",
                       (user_id, book_id, heute))
        _status_synchronisieren(cursor, user_id, book_id)
        conn.commit()

def trage_lese_log_ein(user_id, book_id, neue_seite, datum_str=None):
    """Trägt eine Lese-Etappe ein und reicht das korrekte Datum an den Zyklus weiter."""
    if not datum_str:
        datum_str = datetime.now().strftime('%Y-%m-%d')

    # Sicherheitsnetz für alle Eingabewege: nicht über die letzte Seite hinaus (Vertipper wie 2634
    # statt 263). Geprüft, BEVOR ein Durchgang angelegt oder das Startdatum verändert wird.
    with get_connection() as conn:
        buch = conn.execute("SELECT pages FROM books WHERE id = ?", (book_id,)).fetchone()
    if buch and buch['pages'] and neue_seite > buch['pages']:
        return False, f"Das Buch hat nur {buch['pages']} Seiten."

    # --- FIX: Hier übergeben wir das datum_str an die Zyklus-Erstellung! ---
    cycle_id = hole_oder_erstelle_aktiven_zyklus(user_id, book_id, wunsch_datum=datum_str)
    alte_seite = hole_letzte_seite_aus_logs(cycle_id)
    
    # Check, ob der User das Startdatum des Zyklus manuell unterbieten will (Sicherheitsnetz)
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT started_at FROM reading_cycles WHERE id = ?", (cycle_id,))
        cycle_row = cursor.fetchone()
        if cycle_row and (not cycle_row[0] or cycle_row[0] > datum_str):
            # Falls ein älteres Log nachgetragen wird, korrigieren wir das Startdatum des Zyklus nach vorne!
            cursor.execute("UPDATE reading_cycles SET started_at = ? WHERE id = ?", (datum_str, cycle_id))
            _status_synchronisieren(cursor, user_id, book_id)
            conn.commit()
    
    gelesene_seiten = neue_seite - alte_seite
    if gelesene_seiten <= 0:
        return False, "Die Seitenzahl muss höher sein als der letzte Stand!"

    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO reading_logs (cycle_id, log_date, progress_page, pages_read) 
            VALUES (?, ?, ?, ?)
        """, (cycle_id, datum_str, neue_seite, gelesene_seiten))
        conn.commit()
        return True, gelesene_seiten

def hole_kalender_daten_fuer_user(user_id):
    """Holt alle Tage, an denen der User gelesen hat, inklusive Buch-Details und IDs."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT rl.log_date, b.title, rl.pages_read, b.id AS book_id, rc.id AS cycle_id, rl.progress_page
            FROM reading_logs rl
            JOIN reading_cycles rc ON rl.cycle_id = rc.id
            JOIN books b ON rc.book_id = b.id
            WHERE rc.user_id = ?
            ORDER BY rl.log_date DESC
        """, (user_id,))
        return cursor.fetchall()

def lade_logs_fuer_zyklus(cycle_id):
    """Holt alle Lese-Einträge eines spezifischen Lesezyklus, neueste zuerst."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT log_date, progress_page, pages_read 
            FROM reading_logs 
            WHERE cycle_id = ? 
            ORDER BY log_date DESC, id DESC
        """, (cycle_id,))
        return cursor.fetchall()

def loesche_reading_log_aus_db(log_date, cycle_id, progress_page):
    """Löscht einen spezifischen Lese-Eintrag aus den Logs."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("""
                DELETE FROM reading_logs 
                WHERE log_date = ? AND cycle_id = ? AND progress_page = ?
            """, (log_date, cycle_id, progress_page))
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Löschen des Logs: {e}")
            return False

def lade_beendete_zyklen(user_id, book_id):
    """Alle beendeten Durchgänge (gelesen oder abgebrochen) eines Buches – älteste zuerst.
    -> (id, started_at, finished_at, rating, status)"""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, started_at, finished_at, rating, status
            FROM reading_cycles
            WHERE user_id = ? AND book_id = ? AND status IN ('READ', 'ABANDONED')
            ORDER BY COALESCE(started_at, finished_at, '') ASC, id ASC
        """, (user_id, book_id))
        return cursor.fetchall()

def lade_durchgaenge_fuer_user(user_id, nur_gelesen=False):
    """Alle Durchgänge eines Nutzers mit Buchdaten – Grundlage für Statistik, Zeitstrahl, Export und API.
    Ein zweimal gelesenes Buch erscheint hier zweimal."""
    with get_connection() as conn:
        conn.row_factory = sqlite3.Row
        filter_sql = "AND rc.status = 'READ'" if nur_gelesen else ""
        rows = conn.execute(f"""
            SELECT rc.id AS cycle_id, rc.book_id, rc.status, rc.started_at, rc.finished_at,
                   b.title, b.author, b.pages
            FROM reading_cycles rc
            JOIN books b ON b.id = rc.book_id
            WHERE rc.user_id = ? {filter_sql}
            ORDER BY COALESCE(rc.finished_at, rc.started_at, '') ASC, rc.id ASC
        """, (user_id,)).fetchall()
        return [dict(r) for r in rows]

def lade_lese_logs_fuer_user(user_id):
    """Alle Lese-Einträge eines Nutzers (Datum + gelesene Seiten) – für Seiten im tatsächlichen Monat."""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT rl.cycle_id, rl.log_date, rl.pages_read, b.pages AS book_pages
            FROM reading_logs rl
            JOIN reading_cycles rc ON rc.id = rl.cycle_id
            JOIN books b ON b.id = rc.book_id
            WHERE rc.user_id = ?
            ORDER BY rl.log_date, rl.progress_page
        """, (user_id,)).fetchall()
        return [dict(r) for r in rows]

def lade_globales_logbuch_fuer_buch(book_id, user_id):
    """Holt alle Leseprotokolle eines Buchs für das globale Logbuch."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT rl.log_date, rl.progress_page, rl.pages_read, rc.status
            FROM reading_logs rl
            JOIN reading_cycles rc ON rl.cycle_id = rc.id
            WHERE rc.book_id = ? AND rc.user_id = ?
            ORDER BY rl.log_date DESC, rl.progress_page DESC
        """, (book_id, user_id))
        return cursor.fetchall()

def loesche_reading_cycle_aus_db(cycle_id):
    """Löscht einen kompletten Lesezyklus. (Kaskadiert automatisch zu den Logs)."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            row = cursor.execute("SELECT user_id, book_id FROM reading_cycles WHERE id = ?", (cycle_id,)).fetchone()
            # Gekoppelte Logs fliegen dank FOREIGN KEY (ON DELETE CASCADE) automatisch raus
            cursor.execute("DELETE FROM reading_cycles WHERE id = ?", (cycle_id,))
            if row:
                _status_synchronisieren(cursor, row['user_id'], row['book_id'])  # Buchstatus folgt dem nun neuesten Durchgang
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Löschen des Lesezyklus: {e}")
            return False

def lade_alle_user():
    """Holt alle registrierten Benutzer aus der Datenbank für das Auswahlmenü."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM users ORDER BY id ASC;")
        return cursor.fetchall()


# =========================================================================
# HAUSHALTE
# =========================================================================
# Ein Haushalt ist eine eigene Bücherei: Bücher und Standorte gehören einem Haushalt,
# jeder Nutzer genau einem. Bewusst ohne Rechteverwaltung – wer die App nutzt, darf
# Haushalte anlegen und Personen zuordnen (Vertrauensmodell: Erwachsene im Heimnetz).

def haushalt_von(user_id):
    """ID des Haushalts, zu dem der Nutzer gehört (None bei unbekanntem Nutzer)."""
    with get_connection() as conn:
        row = conn.execute("SELECT household_id FROM users WHERE id = ?", (user_id,)).fetchone()
        return row[0] if row else None


def lade_haushalte():
    """Alle Haushalte mit Anzahl Personen und Bücher, nach Name sortiert."""
    with get_connection() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT h.id, h.name, h.shared,
                   (SELECT COUNT(*) FROM users u WHERE u.household_id = h.id) AS personen,
                   (SELECT COUNT(*) FROM books b WHERE b.household_id = h.id) AS buecher
            FROM households h
            ORDER BY LOWER(h.name)
        """).fetchall()]


def lade_user_mit_haushalt():
    """Alle Nutzer mit ihrem Haushalt: [{id, name, household_id, household_name}], nach ID."""
    with get_connection() as conn:
        return [dict(r) for r in conn.execute("""
            SELECT u.id, u.name, u.household_id, h.name AS household_name
            FROM users u JOIN households h ON h.id = u.household_id
            ORDER BY u.id
        """).fetchall()]


def lege_haushalt_an(name):
    """Neuer Haushalt -> ID, oder None wenn der Name leer oder schon vergeben ist."""
    name = (name or '').strip()
    if not name:
        return None
    with get_connection() as conn:
        try:
            cursor = conn.execute("INSERT INTO households (name) VALUES (?)", (name,))
            conn.commit()
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            return None


def benenne_haushalt_um(household_id, name):
    name = (name or '').strip()
    if not name:
        return False
    with get_connection() as conn:
        try:
            geaendert = conn.execute("UPDATE households SET name = ? WHERE id = ?", (name, household_id)).rowcount
            conn.commit()
            return geaendert == 1
        except sqlite3.IntegrityError:
            return False


def setze_haushalt_von_user(user_id, household_id):
    """Ordnet einen Nutzer einem anderen Haushalt zu. Seine Lesedaten bleiben bei ihm."""
    with get_connection() as conn:
        if not conn.execute("SELECT 1 FROM households WHERE id = ?", (household_id,)).fetchone():
            return False
        geaendert = conn.execute("UPDATE users SET household_id = ? WHERE id = ?", (household_id, user_id)).rowcount
        conn.commit()
        return geaendert == 1


def setze_haushalt_freigabe(household_id, freigegeben):
    """Macht die Bücher eines Haushalts für andere Haushalte sichtbar (oder wieder privat)."""
    with get_connection() as conn:
        geaendert = conn.execute("UPDATE households SET shared = ? WHERE id = ?",
                                 (int(bool(freigegeben)), household_id)).rowcount
        conn.commit()
        return geaendert == 1


def lade_freigegebene_haushalte(user_id):
    """Fremde Haushalte, die ihre Bücher freigegeben haben: [{id, name, buecher}]."""
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(f"""
            SELECT h.id, h.name,
                   (SELECT COUNT(*) FROM books b WHERE b.household_id = h.id AND COALESCE(b.ownership, 'OWNED') != 'GIVEN_AWAY') AS buecher
            FROM households h
            WHERE h.shared = 1 AND h.id != {_HAUSHALT_VON}
            ORDER BY LOWER(h.name)
        """, (user_id,)).fetchall()]


def lade_fremde_buecherei(user_id, household_id):
    """Bücher eines freigegebenen fremden Haushalts – nur Buchdaten, nichts über die Bewohner
    (kein Lesestatus, keine Bewertung, kein Standort). Weggegebene Bücher fehlen.
    -> (name, [bücher]) oder None, wenn der Haushalt nicht freigegeben oder der eigene ist."""
    with get_connection() as conn:
        haushalt = conn.execute(f"""
            SELECT name FROM households WHERE id = ? AND shared = 1 AND id != {_HAUSHALT_VON}
        """, (household_id, user_id)).fetchone()
        if haushalt is None:
            return None
        buecher = conn.execute("""
            SELECT id, title, subtitle, author, isbn_13, pages, publisher, published_date, description,
                   is_series, series_name, series_number, format, ownership
            FROM books
            WHERE household_id = ? AND COALESCE(ownership, 'OWNED') != 'GIVEN_AWAY'
            ORDER BY LOWER(title)
        """, (household_id,)).fetchall()
        return haushalt['name'], [dict(b) for b in buecher]


# =========================================================================
# WUNSCHLISTE
# =========================================================================

def _wunsch_cover_pfad(wunsch_id):
    return os.path.join(COVER_DIR, f"wunsch_{int(wunsch_id)}.jpg")


def lade_sichtbare_wuensche(user_id):
    """Wünsche, die der Nutzer sehen darf: aus dem eigenen Haushalt und aus freigegebenen
    Haushalten, neueste zuerst. Zusätzlich je Wunsch:
    - owner_id/owner_name/owner_household(_id), eigener_haushalt (1/0)
    - bei_haushalt(_id): Wunsch stammt aus einer fremden Bücherei ("ausleihen")
    - im_regal_id: gleiches Buch (ISBN) steht schon im Haushalt des Nutzers"""
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(f"""
            SELECT w.id, w.title, w.author, w.isbn_13, w.note, w.source_book_id, w.created_at,
                   u.id AS owner_id, u.name AS owner_name,
                   oh.id AS owner_household_id, oh.name AS owner_household,
                   (oh.id = {_HAUSHALT_VON}) AS eigener_haushalt,
                   h.name AS bei_haushalt, h.id AS bei_haushalt_id,
                   (SELECT r.id FROM books r
                     WHERE w.isbn_13 IS NOT NULL AND r.isbn_13 = w.isbn_13
                       AND r.household_id = {_HAUSHALT_VON}
                       AND COALESCE(r.ownership, 'OWNED') != 'GIVEN_AWAY'
                     LIMIT 1) AS im_regal_id
            FROM wishlist w
            JOIN users u ON u.id = w.user_id
            JOIN households oh ON oh.id = u.household_id
            LEFT JOIN books b ON b.id = w.source_book_id
            LEFT JOIN households h ON h.id = b.household_id
            WHERE oh.id = {_HAUSHALT_VON} OR oh.shared = 1
            ORDER BY w.created_at DESC, w.id DESC
        """, (user_id, user_id, user_id)).fetchall()]


def lade_wunsch(user_id, wunsch_id):
    """Ein Wunsch aus dem eigenen Haushalt (auch von anderen Personen dort) – für "Gekauft – ins Regal"."""
    with get_connection() as conn:
        row = conn.execute(f"""
            SELECT w.id, w.title, w.author, w.isbn_13, w.note, w.source_book_id, w.user_id
            FROM wishlist w JOIN users u ON u.id = w.user_id
            WHERE w.id = ? AND u.household_id = {_HAUSHALT_VON}
        """, (wunsch_id, user_id)).fetchone()
        return dict(row) if row else None


def erfuelle_wunsch(user_id, wunsch_id):
    """Wunsch ist erfüllt (Buch steht jetzt im Regal): darf jede Person im selben Haushalt."""
    wunsch = lade_wunsch(user_id, wunsch_id)
    return bool(wunsch) and loesche_wunsch(wunsch['user_id'], wunsch_id)


def speichere_wunsch(user_id, title, author='', isbn='', note='', source_book_id=None, cover_bytes=None):
    """Neuer Wunsch -> ID (None ohne Titel). Cover-Bytes (aus der ISBN-Suche) werden lokal abgelegt."""
    title = (title or '').strip()
    if not title:
        return None
    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO wishlist (user_id, title, author, isbn_13, note, source_book_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, title, (author or '').strip(), _isbn_oder_none(isbn), (note or '').strip(),
              source_book_id, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        conn.commit()
        wunsch_id = cursor.lastrowid
    if cover_bytes:
        os.makedirs(COVER_DIR, exist_ok=True)
        with open(_wunsch_cover_pfad(wunsch_id), 'wb') as f:
            f.write(cover_bytes)
    return wunsch_id


def wunsch_aus_buecherei(user_id, book_id):
    """Buch aus einer freigegebenen fremden Bücherei auf die Wunschliste ("ausleihen").
    -> ('ok', id) | ('schon_da', id) | ('nicht_erlaubt', None)"""
    with get_connection() as conn:
        buch = conn.execute(f"""
            SELECT b.id, b.title, b.author, b.isbn_13
            FROM books b JOIN households h ON h.id = b.household_id
            WHERE b.id = ? AND h.shared = 1 AND h.id != {_HAUSHALT_VON}
              AND COALESCE(b.ownership, 'OWNED') != 'GIVEN_AWAY'
        """, (book_id, user_id)).fetchone()
        if buch is None:
            return 'nicht_erlaubt', None
        vorhanden = conn.execute("SELECT id FROM wishlist WHERE user_id = ? AND source_book_id = ?",
                                 (user_id, book_id)).fetchone()
        if vorhanden:
            return 'schon_da', vorhanden['id']
    return 'ok', speichere_wunsch(user_id, buch['title'], buch['author'], buch['isbn_13'], source_book_id=buch['id'])


def wunsch_cover_url(wunsch):
    """Cover eines Wunsches: aus der fremden Bücherei, sonst das bei der ISBN-Suche geladene; sonst None."""
    if wunsch.get('source_book_id'):
        url = hole_cover_url(wunsch['source_book_id'])
        return None if url == "/covers/placeholder.jpg" else url
    try:
        mtime = os.stat(_wunsch_cover_pfad(wunsch['id'])).st_mtime_ns
    except OSError:
        return None
    return f"/covers/wunsch_{int(wunsch['id'])}.jpg?v={mtime}"


def loesche_wunsch(user_id, wunsch_id):
    with get_connection() as conn:
        geloescht = conn.execute("DELETE FROM wishlist WHERE id = ? AND user_id = ?", (wunsch_id, user_id)).rowcount
        conn.commit()
    if geloescht:
        try:
            os.remove(_wunsch_cover_pfad(wunsch_id))
        except OSError:
            pass
    return geloescht == 1


def loesche_haushalt(household_id):
    """Löscht einen Haushalt – nur wenn er leer ist (keine Personen, keine Bücher).
    Seine Standorte werden mitgelöscht. -> True/False"""
    with get_connection() as conn:
        belegt = conn.execute("""
            SELECT EXISTS(SELECT 1 FROM users WHERE household_id = ?)
                OR EXISTS(SELECT 1 FROM books WHERE household_id = ?)
        """, (household_id, household_id)).fetchone()[0]
        if belegt:
            return False
        conn.execute("DELETE FROM locations WHERE household_id = ?", (household_id,))
        geloescht = conn.execute("DELETE FROM households WHERE id = ?", (household_id,)).rowcount
        conn.commit()
        return geloescht == 1


COVER_DIR = os.path.join('data', 'covers')

COVER_MAX_BYTES = 10 * 1024 * 1024


def lade_cover_bytes(url: str):
    """Lädt ein Cover-Bild herunter und gibt die Bytes zurück (None bei Fehler oder Nicht-Bild)."""
    if not url:
        return None
    try:
        with httpx.Client(timeout=10, follow_redirects=True) as client:
            response = client.get(url)
        daten = response.content
        if response.status_code != 200 or not daten or len(daten) > COVER_MAX_BYTES:
            return None
        # Signatur statt Content-Type prüfen: manche Quellen liefern Bilder als octet-stream
        ist_bild = (daten[:3] == b'\xff\xd8\xff' or daten[:8] == b'\x89PNG\r\n\x1a\n'
                    or daten[:6] in (b'GIF87a', b'GIF89a') or (daten[:4] == b'RIFF' and daten[8:12] == b'WEBP'))
        return daten if ist_bild else None
    except Exception as e:
        print(f"Fehler beim Cover-Download ({url}): {e}")
        return None


def speichere_cover_bytes(book_id: int, daten: bytes) -> bool:
    """Speichert Cover-Bytes als {book_id}.jpg."""
    if not daten:
        return False
    os.makedirs(COVER_DIR, exist_ok=True)
    with open(os.path.join(COVER_DIR, f"{book_id}.jpg"), 'wb') as f:
        f.write(daten)
    return True


def lade_und_speichere_cover(book_id: int, url: str) -> bool:
    """Lädt ein Bild von einer URL und speichert es lokal als {book_id}.jpg ab."""
    return speichere_cover_bytes(book_id, lade_cover_bytes(url))


def cover_url_aus_datei(book_id, mtime_ns) -> str:
    """Cover-Adresse mit Versionsnummer: Ändert sich die Datei, ändert sich die Adresse.
    Dadurch darf der Browser Cover dauerhaft zwischenspeichern (siehe main.py)."""
    return f"/covers/{book_id}.jpg?v={mtime_ns}"


def hole_cover_url(book_id: int) -> str:
    """Gibt den URL-Pfad für das Cover zurück. Falls nicht existent, ein Platzhalter."""
    try:
        return cover_url_aus_datei(book_id, os.stat(os.path.join(COVER_DIR, f"{book_id}.jpg")).st_mtime_ns)
    except OSError:
        # Wenn kein Cover da ist, steuern das die Aufrufer in der UI aus
        return "/covers/placeholder.jpg"


def alle_cover_versionen() -> dict:
    """{dateiname: mtime_ns} aller Cover – ein Verzeichnisdurchlauf statt einer Prüfung pro Buch."""
    try:
        with os.scandir(COVER_DIR) as eintraege:
            return {e.name: e.stat().st_mtime_ns for e in eintraege if e.is_file()}
    except OSError:
        return {}

def aktualisiere_buch_metadaten(book_id, metadaten):
    """
    Aktualisiert gezielt die Metadaten eines bereits existierenden Buches,
    inklusive der Reiheninformationen, wenn diese noch leer sind.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE books
            SET description = COALESCE(NULLIF(description, ''), ?),
                publisher = COALESCE(NULLIF(publisher, ''), ?),
                published_date = COALESCE(NULLIF(published_date, ''), ?),
                pages = CASE WHEN pages IS NULL OR pages <= 1 THEN ? ELSE pages END,
                is_series = CASE WHEN (series_name IS NULL OR series_name = '') AND ? != '' THEN 1 ELSE is_series END,
                series_name = COALESCE(NULLIF(series_name, ''), ?),
                series_number = CASE WHEN series_number IS NULL OR series_number = 0 THEN ? ELSE series_number END
            WHERE id = ?
        """, (
            metadaten.get('description', ''),
            metadaten.get('publisher', ''),
            metadaten.get('published_date', ''),
            metadaten.get('pages', 1),
            metadaten.get('series_name', ''), # Für die Aktivierung des 'is_series' Flags
            metadaten.get('series_name', ''),
            metadaten.get('series_number', 0),
            book_id
        ))
        conn.commit()

def lade_user_settings(user_id):
    """Lädt die UI-Einstellungen des Benutzers und sichert sie gegen ungültige IDs ab."""
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            
            # CRITICAL REPAIR: Prüfen, ob der User überhaupt in der Haupttabelle existiert
            cursor.execute("SELECT id FROM users WHERE id = ?", (user_id,))
            user_existiert = cursor.fetchone()
            
            # Falls nicht (z.B. nach Löschung oder bei leerem RAM-Startwert 1),
            # legen wir keine fälschlichen Settings an, sondern fangen das ab.
            if not user_existiert:
                # Wir holen uns stattdessen die erste echte ID, die existiert
                cursor.execute("SELECT id FROM users LIMIT 1")
                erster_user = cursor.fetchone()
                if erster_user:
                    user_id = erster_user[0]
                else:
                    # Totale Absicherung: Wenn die DB komplett leer ist, geben wir Standard-Dummy-Settings zurück
                    return {
                        'dark_mode': False, 
                        'view_mode': 'PAGINATED', 
                        'api_priority': 'isbn_de,google_books'  # Fallback
                    }

            abfrage = """
                SELECT dark_mode, view_mode, api_priority
                FROM user_settings WHERE user_id = ?
            """
            row = cursor.execute(abfrage, (user_id,)).fetchone()
            if row is None:
                # Nur beim allerersten Mal anlegen (Tabellen-Standardwerte) – vorher wurde bei
                # JEDEM Lesen geschrieben, und das passiert mehrmals pro Seitenaufbau
                cursor.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
                conn.commit()
                row = cursor.execute(abfrage, (user_id,)).fetchone()
            
            # Mapping für die Rückgabe
            return {
                'dark_mode': bool(row['dark_mode']) if row else False,
                'view_mode': row['view_mode'] if row and row['view_mode'] else 'PAGINATED',
                'api_priority': row['api_priority'] if row and row['api_priority'] else 'isbn_de,google_books'
            }
    except Exception as e:
        print(f"Fehler in lade_user_settings für User {user_id}: {str(e)}")
        return {
            'dark_mode': False, 
            'view_mode': 'PAGINATED', 
            'api_priority': 'isbn_de,google_books'
        }

_USER_SETTINGS_SPALTEN = {'view_mode', 'dark_mode', 'api_priority'}


def aktualisiere_user_settings(user_id, **werte):
    """Ändert nur die übergebenen Einstellungen (view_mode, dark_mode, api_priority).

    Früher wurde immer die ganze Zeile ersetzt: Wer z.B. den Dark Mode umschaltete, setzte
    damit die Reihenfolge der Buch-Quellen auf den Standard zurück.
    """
    unbekannt = set(werte) - _USER_SETTINGS_SPALTEN
    if unbekannt:
        raise ValueError(f"Unbekannte Einstellung(en): {', '.join(sorted(unbekannt))}")
    if 'dark_mode' in werte:
        werte['dark_mode'] = int(bool(werte['dark_mode']))
    with get_connection() as conn:
        conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
        if werte:
            spalten = ', '.join(f"{k} = ?" for k in werte)
            conn.execute(f"UPDATE user_settings SET {spalten} WHERE user_id = ?", (*werte.values(), user_id))
        conn.commit()


def lade_user_features(user_id):
    """Vom Nutzer umgestellte Funktionen: {feature: bool}. Der Rest gilt mit Standardwert (features.py)."""
    with get_connection() as conn:
        rows = conn.execute("SELECT feature, aktiv FROM user_features WHERE user_id = ?", (user_id,)).fetchall()
        return {r['feature']: bool(r['aktiv']) for r in rows}


def speichere_user_feature(user_id, feature, aktiv):
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO user_features (user_id, feature, aktiv) VALUES (?, ?, ?)
            ON CONFLICT(user_id, feature) DO UPDATE SET aktiv = excluded.aktiv
        """, (user_id, feature, int(bool(aktiv))))
        conn.commit()


def datenbank_strukturen_leeren():
    """Löscht den Inhalt aller Tabellen, falls die Datei zur Laufzeit gesperrt ist."""
    import sqlite3
    # Nutzt direkt dein Path-Objekt und macht einen String daraus
    db_pfad = str(DB_PATH)
    if not os.path.exists(db_pfad):
        return
        
    conn = sqlite3.connect(db_pfad)
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tabellen = cursor.fetchall()
        for tabelle in tabellen:
            tabelle_name = tabelle[0]
            if tabelle_name != 'sqlite_sequence':
                cursor.execute(f"DROP TABLE IF EXISTS {tabelle_name};")
        conn.commit()
    except Exception as e:
        print(f"Fehler beim SQL-Leeren: {e}")
    finally:
        conn.close()

def lade_alle_genres(user_id):
    """Holt alle für den User definierten Genres sortiert aus der DB (für Einstellungen & Dropdowns)."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, name FROM genres WHERE user_id = ? ORDER BY name ASC", (user_id,))
        return cursor.fetchall()

def speichere_genre_in_db(user_id, name):
    """Speichert ein neues Genre global in der Liste, wenn es nicht doppelt ist."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("INSERT INTO genres (user_id, name) VALUES (?, ?)", (user_id, name))
            conn.commit()
            return True
        except:
            return False  # Doppelter Eintrag (Unique-Constraint) abgefangen

def loesche_genre_aus_db(genre_id):
    """Löscht ein Genre vollständig aus der globalen Liste. 
    
    Durch ON DELETE CASCADE in der Koppeltabelle 'book_genres' werden alle 
    Verbindungen zu den Büchern automatisch und sauber von SQLite mitgelöscht.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM genres WHERE id = ?", (genre_id,))
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Löschen des Genres: {e}")
            return False

def lade_genres_eines_buches(book_id, user_id):
    """Holt alle zugeordneten Genres für ein bestimmtes Buch, die dem jeweiligen User gehören."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT g.name 
            FROM genres g
            JOIN book_genres bg ON g.id = bg.genre_id
            WHERE bg.book_id = ? AND g.user_id = ?
            ORDER BY g.name ASC
        """, (book_id, user_id))
        return [row[0] for row in cursor.fetchall()]

def lade_genres_aller_buecher(user_id):
    """Alle Genre-Zuordnungen des Nutzers in EINER Abfrage: {book_id: [genre, ...]} (alphabetisch).
    Für Listen wie das Regal – statt lade_genres_eines_buches pro Buch aufzurufen."""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT bg.book_id, g.name
            FROM genres g
            JOIN book_genres bg ON g.id = bg.genre_id
            WHERE g.user_id = ?
            ORDER BY g.name ASC
        """, (user_id,)).fetchall()
    ergebnis = {}
    for row in rows:
        ergebnis.setdefault(row['book_id'], []).append(row['name'])
    return ergebnis

def lade_andere_user_mit_genres(aktuelle_user_id):
    """Holt alle User, die nicht der aktuelle User sind und Genres besitzen."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT u.id, u.name 
            FROM users u
            JOIN genres g ON u.id = g.user_id
            WHERE u.id != ?
        """, (aktuelle_user_id,))
        return cursor.fetchall()

def kopiere_genres_von_user(von_user_id, zu_user_id):
    """Kopiert alle Genres eines Users zu einem anderen User direkt auf der Datenbank."""
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # SQL-Direktimport: Holt die Namen vom Quell-User und schiebt sie beim Ziel-User rein.
        # Falls das Genre beim Ziel-User existiert, greift das OR IGNORE.
        cursor.execute("""
            INSERT OR IGNORE INTO genres (user_id, name)
            SELECT ?, name 
            FROM genres 
            WHERE user_id = ?
        """, (zu_user_id, von_user_id))
        
        conn.commit()

def aktualisiere_buch_genres(book_id, genre_namen_liste, user_id):
    """Löscht nur die alten Zuordnungen des Buches für den aktuellen User und setzt die neuen Genres."""
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            # 1. NUR die Verbindungen für dieses Buch kappen, die dem aktuellen User gehören!
            # Ein Subselect sorgt dafür, dass nur Genre-IDs gelöscht werden, die mit der user_id verknüpft sind.
            cursor.execute("""
                DELETE FROM book_genres 
                WHERE book_id = ? 
                  AND genre_id IN (SELECT id FROM genres WHERE user_id = ?)
            """, (book_id, user_id))
            
            # 2. Die IDs der ausgewählten Genres holen und neu verknüpfen
            for g_name in genre_namen_liste:
                cursor.execute("SELECT id FROM genres WHERE user_id = ? AND name = ?", (user_id, g_name))
                row = cursor.fetchone()
                if row:
                    genre_id = row[0]
                    cursor.execute("INSERT OR IGNORE INTO book_genres (book_id, genre_id) VALUES (?, ?)", (book_id, genre_id))
            
            conn.commit()
            return True
        except Exception as e:
            print(f"Fehler beim Zuordnen der Genres: {e}")
            return False
        
def hole_genre_verteilung_stats(user_id):
    """Holt die Anzahl der Bücher pro Genre für die Statistik-Charts.

    Genres gehören einem Nutzer, Bücher dem ganzen Haushalt. Deshalb KEIN Join auf
    user_books – der hätte Bücher ausgeblendet, die ein anderer Nutzer angelegt hat.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"""
            SELECT g.name, COUNT(bg.book_id) as anzahl
            FROM genres g
            JOIN book_genres bg ON g.id = bg.genre_id
            JOIN books b ON b.id = bg.book_id
            WHERE g.user_id = ? AND b.household_id = {_HAUSHALT_VON}
            GROUP BY g.id
            ORDER BY anzahl DESC
        """, (user_id, user_id))
        return cursor.fetchall()
        
def hole_zufaelliges_buch_vorschlag(user_id, genre_name=None):
    """
    Holt ein zufälliges Buch (OWNED oder BORROWED) des Benutzers, das noch GAR NICHT gelesen wurde (UNREAD).
    Falls das gezogene Buch Teil einer Reihe ist, wird automatisch das ERSTE 
    noch nicht gelesene Buch dieser Reihe zurückgegeben.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # 1. BASIS-QUERY: Wir holen NUR strikt UNGELESENE Bücher.
        # LEFT JOIN: Bücher, die ein anderer Nutzer angelegt hat, haben für diesen Nutzer
        # (noch) keinen user_books-Eintrag – sie gelten als ungelesen und dürfen gezogen werden.
        query = """
            SELECT b.id, b.title, b.is_series, b.series_name
            FROM books b
            LEFT JOIN user_books ub ON b.id = ub.book_id AND ub.user_id = ?
        """
        params = [user_id]

        if genre_name and genre_name != 'ALL':
            query += """
                JOIN book_genres bg ON b.id = bg.book_id
                JOIN genres g ON bg.genre_id = g.id AND g.user_id = ?
                WHERE COALESCE(ub.status, 'UNREAD') = 'UNREAD'
                  AND b.ownership IN ('OWNED', 'BORROWED')
                  AND g.name = ?
            """
            params.extend([user_id, genre_name])
        else:
            query += """
                WHERE COALESCE(ub.status, 'UNREAD') = 'UNREAD'
                  AND b.ownership IN ('OWNED', 'BORROWED')
            """
        query += f" AND b.household_id = {_HAUSHALT_VON}"
        params.append(user_id)

        cursor.execute(query, params)
        alle_buecher = cursor.fetchall()
        
        if not alle_buecher:
            return None
            
        # 2. ZUFALLS-POOL: Ein garantiert ungelesenes Buch blind ziehen
        zufalls_buch = random.choice(alle_buecher)
        b_id, b_title, is_series, series_name = zufalls_buch
        
        # 3. REIHEN-LOGIK: Wenn das Buch zu einer Reihe gehört, prüfen wir die Reihenfolge
        if is_series and series_name:
            cursor.execute(f"""
                SELECT b.id, b.title, b.series_number, COALESCE(ub.status, 'UNREAD')
                FROM books b
                LEFT JOIN user_books ub ON b.id = ub.book_id AND ub.user_id = ?
                WHERE b.series_name = ? AND b.household_id = {_HAUSHALT_VON}
                ORDER BY CAST(b.series_number AS REAL) ASC, b.series_number ASC
            """, (user_id, series_name, user_id))
            reihen_buecher = cursor.fetchall()
            
            for rb in reihen_buecher:
                rb_id, rb_title, _, rb_status = rb
                # Bei der Reihe lassen wir 'READING' als ungelesen durchgehen, 
                # falls du Band 1 angefangen, aber Band 2 gelost hast.
                if rb_status != 'READ':
                    return {
                        'id': rb_id, 
                        'title': rb_title, 
                        'is_series': True, 
                        'series_name': series_name,
                        'genres': lade_genres_eines_buches(rb_id, user_id)
                    }
                    
        return {
            'id': b_id, 
            'title': b_title, 
            'is_series': False, 
            'series_name': None,
            'genres': lade_genres_eines_buches(b_id, user_id)
        }
 
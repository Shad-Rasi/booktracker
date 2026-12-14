"""Backup einspielen: manipulierte ZIP-Dateien dürfen nichts außerhalb von data/ schreiben."""
import io
import os
import zipfile


class _Datei:
    def __init__(self, daten):
        self.daten = daten

    async def read(self):
        return self.daten


class _Upload:
    def __init__(self, daten):
        self.file = _Datei(daten)


def _zip(eintraege):
    puffer = io.BytesIO()
    with zipfile.ZipFile(puffer, 'w') as z:
        for name, inhalt in eintraege.items():
            z.writestr(name, inhalt)
    return puffer.getvalue()


async def test_backup_import_ist_sicher(db, monkeypatch):
    import settings
    meldungen = []
    monkeypatch.setattr(settings.ui, 'notify', lambda msg, **kw: meldungen.append(msg))

    os.makedirs('data/covers', exist_ok=True)
    open('data/covers/1.jpg', 'wb').write(b'altes cover')
    db_vorher = open('data/database.db', 'rb').read()

    # 1. Pfad nach außerhalb (Zip-Slip) -> komplett abgewiesen, nichts verändert
    await settings.backup_einspielen(_Upload(_zip({'database.db': b'kaputt', 'media/covers/2.jpg': b'x',
                                                   'media/../../boese.py': b'print(1)'})))
    assert not os.path.exists('boese.py') and not os.path.exists('../boese.py')
    assert os.path.exists('data/covers/1.jpg')
    assert open('data/database.db', 'rb').read() == db_vorher
    assert meldungen, "Nutzer bekommt eine Fehlermeldung"

    # 2. Dateien außerhalb von covers/ und authors/ -> abgewiesen
    await settings.backup_einspielen(_Upload(_zip({'database.db': b'kaputt', 'media/settings.py': b'x'})))
    assert not os.path.exists('data/settings.py')

    # 3. Gültiges Backup wird eingespielt
    meldungen.clear()
    await settings.backup_einspielen(_Upload(_zip({'database.db': db_vorher, 'media/covers/7.jpg': b'neu',
                                                   'media/authors/author_1.jpg': b'foto'})))
    assert open('data/covers/7.jpg', 'rb').read() == b'neu'
    assert os.path.exists('data/authors/author_1.jpg')
    assert not os.path.exists('data/covers/1.jpg'), "alte Cover werden durch das Backup ersetzt"

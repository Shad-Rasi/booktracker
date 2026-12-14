"""Paket 2: zuschaltbare Funktionen pro Nutzer."""


def test_standardwerte_ohne_gespeicherte_einstellung(db, nutzer):
    import features
    uid = nutzer('Neu')
    aktiv = features.aktive(uid)
    assert set(aktiv) == {f.schluessel for f in features.FUNKTIONEN}
    assert aktiv['statistics'] is True
    assert aktiv['suggestion'] is False


def test_schalter_wirkt_nur_fuer_einen_nutzer(db, nutzer):
    import features
    a, b = nutzer('A'), nutzer('B')
    features.setzen(a, 'calendar', False)
    features.setzen(a, 'suggestion', True)
    assert features.ist_aktiv('calendar', a) is False
    assert features.ist_aktiv('suggestion', a) is True
    assert features.ist_aktiv('calendar', b) is True
    assert features.ist_aktiv('suggestion', b) is False
    # zurückschalten überschreibt (kein zweiter Eintrag)
    features.setzen(a, 'calendar', True)
    assert features.ist_aktiv('calendar', a) is True


def test_route_ohne_schalter_bleibt_sichtbar(db, nutzer):
    import features
    aktiv = features.aktive(nutzer('C'))
    aktiv['genres'] = False
    assert features.route_aktiv('/', aktiv)
    assert not features.route_aktiv('/genres', aktiv)


def test_teilweises_speichern_behaelt_andere_einstellungen(db, nutzer):
    """Früher setzte das Umschalten von Dunkelmodus/Ansicht die Quellen-Reihenfolge zurück."""
    uid = nutzer('D')
    db.aktualisiere_user_settings(uid, api_priority='openlibrary,google')
    db.aktualisiere_user_settings(uid, dark_mode=True)
    db.aktualisiere_user_settings(uid, view_mode='INFINITE')
    einstellungen = db.lade_user_settings(uid)
    assert einstellungen['api_priority'] == 'openlibrary,google'
    assert einstellungen['dark_mode']
    assert einstellungen['view_mode'] == 'INFINITE'


def test_migration_uebernimmt_alten_vorschlag_schalter(db, nutzer):
    """Datenbank im Stand 2: der alte Schalter buch_vorschlag_aktiv wird zur Funktion 'suggestion'."""
    import features
    an, aus = nutzer('Mit Vorschlag'), nutzer('Ohne Vorschlag')
    with db.get_connection() as conn:
        conn.execute("DROP TABLE user_features")
        conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?), (?)", (an, aus))
        conn.execute("UPDATE user_settings SET buch_vorschlag_aktiv = 1 WHERE user_id = ?", (an,))
        conn.execute("PRAGMA user_version = 2")
    db.init_db()
    assert features.ist_aktiv('suggestion', an) is True
    assert features.ist_aktiv('suggestion', aus) is False

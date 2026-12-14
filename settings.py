import csv
import io
import asyncio
import os
import shutil
import zipfile
from collections import Counter
from io import BytesIO
from nicegui import ui, context
import database
import features
import layout
import book_api
import translations
from layout import basis_layout
from translations import t
from logger import ui_log_lang, UI_LOG_BUFFER
import api

# Helper-Funktionen (bleiben funktional exakt gleich)
def status_uebersetzen(goodreads_shelf):
    mapping = {'read': 'READ', 'currently-reading': 'READING', 'to-read': 'UNREAD'}
    return mapping.get(goodreads_shelf.lower().strip(), 'UNREAD')

def isbn_normalisieren(isbn_raw):
    """Entfernt Formatierung (Goodreads-="...", Bindestriche, Leerzeichen), prüft aber nicht auf Gültigkeit."""
    if not isbn_raw:
        return ''
    return ''.join(str(isbn_raw).replace('=', '').replace('"', '').replace('-', '').replace('.', '').split())


def isbn_bereinigen(isbn_raw):
    if not isbn_raw:
        return None
    cleaned = isbn_normalisieren(isbn_raw)
    if cleaned.isdigit() and len(cleaned) in [10, 13]:
        return cleaned
    if len(cleaned) == 10 and cleaned[:9].isdigit() and cleaned[9].upper() == 'X':
        return cleaned.upper()
    return None

def _titel_schluessel(titel, autor):
    autor = (autor or '').strip()
    if autor == t('unknown_author'):  # der Export schreibt diesen Platzhalter für Bücher ohne Autor
        autor = ''
    return ((titel or '').strip().casefold(), autor.casefold())


class ImportLogAnzeige:
    """Kapselt das Log-Label des Imports: Setzen von .value aktualisiert den Text und scrollt nach oben.

    Ersetzt den früheren Monkeypatch `type(label).value = property(...)`, der die Klasse
    ui.label für die GESAMTE App verändert hat.
    """
    def __init__(self, label, scroll):
        self._label = label
        self._scroll = scroll

    @property
    def value(self):
        return self._label.text

    @value.setter
    def value(self, neuer_text):
        self._label.text = neuer_text
        self._scroll.scroll_to(percent=0, duration=0.1)


async def import_queue_verarbeiten(buecher_liste, fortschritt_label, fortschritt_balken, log_view, aktueller_client):
    gesamtzahl = len(buecher_liste)
    erfolgreich, uebersprungen, fehler = 0, 0, 0
    
    alle_user_buecher = database.lade_buecher_aus_db(layout.aktiver_user_id())
    # Auch eigene, ungültige ISBN-Werte (z.B. Box-ISBN + Bandnummer) zählen für den Duplikat-Abgleich
    existierende_isbns = {isbn_normalisieren(b['isbn_13']) for b in alle_user_buecher if isbn_normalisieren(b['isbn_13'])}
    # Bücher ohne ISBN erkennt man nur an Titel + Autor – verglichen nur mit anderen Büchern ohne ISBN,
    # damit z.B. eine Sonderausgabe ohne ISBN neben der normalen Ausgabe mit ISBN importiert wird
    existierende_titel = {_titel_schluessel(b['title'], b['author'])
                          for b in alle_user_buecher if not isbn_normalisieren(b['isbn_13'])}

    with aktueller_client:
        log_view.value = f"🚀 === {t('import_log_start')} ===\n\n"
    
    for index, import_buch in enumerate(buecher_liste):
        isbn = import_buch['isbn']
        aktuelle_nummer = index + 1
        prozent = int((aktuelle_nummer / gesamtzahl) * 100)
        
        with aktueller_client:
            fortschritt_balken.set_value(aktuelle_nummer / gesamtzahl)
            fortschritt_balken.update()
        
        isbn_roh = import_buch.get('isbn_roh', '') or (isbn or '')
        titel_schluessel = _titel_schluessel(import_buch['title'], import_buch['author'])
        if isbn_roh:
            ist_duplikat = isbn_roh in existierende_isbns
        else:
            ist_duplikat = titel_schluessel in existierende_titel
        if ist_duplikat:
            uebersprungen += 1
            kennung = f"ISBN {isbn_roh}" if isbn_roh else import_buch['title'][:50]
            with aktueller_client:
                fortschritt_label.set_text(f"{t('import_processing')} {aktuelle_nummer}/{gesamtzahl} ({prozent}%)")
                log_view.value = f"🔵 [{aktuelle_nummer}/{gesamtzahl}] {kennung}: {t('import_log_skipped')}\n" + log_view.value
            continue
            
        with aktueller_client:
            fortschritt_label.set_text(f"{t('import_processing')} {aktuelle_nummer}/{gesamtzahl} ({prozent}%)")
        
        book_data = {
            'title': import_buch['title'], 'subtitle': '', 'author': import_buch['author'],
            'translator': '', 'narrator': '', 'illustrator': '', 'editor': '',
            'isbn': isbn_roh, 'isbn_10': '', 'publisher': '', 'published_date': '',
            'language': translations.hole_sprache(), 'description': '', 'pages': 0,
            'special': False, 'is_series': False, 'series_name': '', 'series_number': 0, 'location_id': None
        }
        
        user_data = {
            'status': import_buch['status'], 'rating': import_buch['rating'],
            'format': 'PHYSICAL', 'ownership': 'OWNED', 'quantity': 1, 'started_at': '', 'finished_at': ''
        }
        
        cover_url_to_download = None
        quelle = t('import_source_local')

        # NACHHER: Die neue kaskadierende Suche nutzen
        if isbn:
            try:
                # 1. Bevorzugte API-Reihenfolge aus den User-Settings laden
                user_settings = database.lade_user_settings(layout.aktiver_user_id())
                # Falls noch nichts gespeichert ist, nehmen wir deine Standard-Reihenfolge
                api_order_str = user_settings.get('api_priority', 'isbn_de,google_books')
                provider_reihenfolge = api_order_str.split(',')

                # 2. Den kaskadierenden Master-Router aufrufen
                scraped_daten = await book_api.hole_buch_details_kaskadierend(isbn, provider_reihenfolge)

                if scraped_daten:
                    if scraped_daten.get('title'): book_data['title'] = scraped_daten['title']
                    if scraped_daten.get('author'): book_data['author'] = scraped_daten['author']
                    if scraped_daten.get('description'): book_data['description'] = scraped_daten['description']
                    if scraped_daten.get('publisher'): book_data['publisher'] = scraped_daten['publisher']
                    if scraped_daten.get('published_date'): book_data['published_date'] = scraped_daten['published_date']
                    if scraped_daten.get('pages') and scraped_daten['pages'] > 1: book_data['pages'] = scraped_daten['pages']
                    
                    # Reihen-Logik (wird von isbn_de geliefert, von google_books ignoriert)
                    if scraped_daten.get('is_series'):
                        book_data['is_series'] = True
                        book_data['series_name'] = scraped_daten['series_name']
                        book_data['series_number'] = scraped_daten['series_number']
                        
                    cover_url_to_download = scraped_daten.get('cover_url')
                    quelle = scraped_daten.get('quelle', 'Unbekannt')
                    
                    ui_log_lang(t('logs_import_success').format(quelle=quelle, title=book_data['title']))
            except Exception as api_err:
                ui_log_lang(t('logs_import_error').format(isbn=isbn, error=str(api_err)))

        try:
            neue_id = database.speichere_buch_in_db(None, layout.aktiver_user_id(), book_data, user_data)
            # Duplikate innerhalb derselben Datei abfangen
            if isbn_roh:
                existierende_isbns.add(isbn_roh)
            else:
                existierende_titel.add(titel_schluessel)
            if neue_id and cover_url_to_download:
                # Download im Thread, damit der Server während des Imports nicht blockiert
                await asyncio.to_thread(database.lade_und_speichere_cover, neue_id, cover_url_to_download)
            erfolgreich += 1
            with aktueller_client:
                log_view.value = f"🟢 [{aktuelle_nummer}/{gesamtzahl}] {book_data['title'][:50]}... ({quelle})\n" + log_view.value
        except database.BuchExistiertBereits:
            uebersprungen += 1
            with aktueller_client:
                log_view.value = f"🔵 [{aktuelle_nummer}/{gesamtzahl}] ISBN {isbn}: {t('import_log_skipped')}\n" + log_view.value
        except Exception as db_ex:
            fehler += 1
            with aktueller_client:
                log_view.value = f"🔴 [{aktuelle_nummer}/{gesamtzahl}] {t('error')}: {str(db_ex)}\n" + log_view.value
        await asyncio.sleep(1.5)
        
    with aktueller_client:
        meldung = f"{t('ready')}! {erfolgreich} {t('import_msg_success')}, {uebersprungen} {t('import_msg_duplicates')}, {fehler} {t('import_msg_errors')}."
        fortschritt_label.set_text(meldung)
        log_view.value = f"🏁 === {t('import_log_end')} ===\n{meldung}\n\n" + log_view.value
        ui.notify(meldung, type='positive' if erfolgreich > 0 else 'info')

def import_datei_lesen(content):
    """Goodreads-CSV oder reine ISBN-Liste in eine Liste von Import-Einträgen umwandeln.

    'isbn' ist nur bei gültiger ISBN gesetzt (für die Online-Suche), 'isbn_roh' enthält auch
    eigene Werte wie Box-ISBN + Bandnummer (für Duplikat-Abgleich und Speichern).
    """
    buecher_liste = []
    if 'ISBN13' in content or 'Title' in content:
        reader = csv.DictReader(io.StringIO(content))
        for row in reader:
            title, author, isbn13, shelf, rating = row.get('Title'), row.get('Author'), isbn_bereinigen(row.get('ISBN13')), row.get('Exclusive Shelf'), row.get('My Rating')
            isbn_roh = isbn13 or isbn_normalisieren(row.get('ISBN13'))
            if not title and not isbn_roh: continue
            buecher_liste.append({
                'title': title if title else f"ISBN: {isbn_roh}", 'author': author if author else t('unknown_author'),
                'isbn': isbn13, 'isbn_roh': isbn_roh, 'status': status_uebersetzen(shelf) if shelf else 'UNREAD', 'rating': int(rating) if rating and rating.isdigit() else 0
            })
    else:
        for zeile in content.splitlines():
            isbn_rein = isbn_bereinigen(zeile)
            if isbn_rein: buecher_liste.append({'title': f"ISBN: {isbn_rein}", 'author': t('unknown_author'), 'isbn': isbn_rein, 'status': 'UNREAD', 'rating': 0})
    return buecher_liste


async def handle_upload(e, status_container, upload_element):
    try:
        content = (await e.file.read()).decode('utf-8')
        buecher_liste = import_datei_lesen(content)

        if not buecher_liste:
            ui.notify(t('import_error_no_data'), type='warning')
            return
            
        ui.notify(f"{len(buecher_liste)} {t('import_notify_loaded')}", type='info')
        upload_element.set_visibility(False)
        
        with status_container:
            lbl = ui.label(t('import_preparing')).classes('text-sm text-slate-600 dark:text-slate-300 mt-2')
            progress = ui.linear_progress(value=0.0, show_value=False, color='blue').classes('w-full mt-1')
            ui.label(t('import_live_protocol')).classes('text-xs font-bold mt-4 text-slate-500 dark:text-slate-400')
            with ui.scroll_area().classes('w-full h-64 p-3 bg-slate-950 dark:bg-black rounded-lg border border-slate-700/50 mt-1') as scroll:
                log_label = ui.label('').classes('font-mono text-[11px] text-emerald-400 whitespace-pre-line leading-relaxed')
            log_box = ImportLogAnzeige(log_label, scroll)

        # REPARIERT: Wir merken uns den Client fest, BEVOR der Task in den Hintergrund verschwindet
        aktueller_client = context.client

        async def queue_trigger():
             await import_queue_verarbeiten(buecher_liste, lbl, progress, log_box, aktueller_client)
        
        asyncio.create_task(queue_trigger())
    except Exception as ex:
        ui.notify(f"{t('import_error_read')}: {str(ex)}", type='negative')
        ui_log_lang('log_upload_no_data', error=str(ex))


def exportiere_buecher():
    try:
        buecher_daten = database.lade_buecher_aus_db(layout.aktiver_user_id())
        if not buecher_daten:
            ui.notify(t('export_empty_library'), type='warning')
            return
        goodreads_fields = [
            'Book Id', 'Title', 'Author', 'Author l-f', 'Additional Authors', 
            'ISBN', 'ISBN13', 'My Rating', 'Average Rating', 'Publisher', 
            'Binding', 'Number of Pages', 'Year Published', 'Original Publication Year', 
            'Date Read', 'Date Added', 'Bookshelves', 'Bookshelves with positions', 
            'Exclusive Shelf', 'My Review', 'Spoiler', 'Private Notes', 
            'Read Count', 'Owned Copies', 'Owned Status', 'Owned Date', 
            'Owned Notes', 'Condition', 'Condition Description', 'BCID', 'Year Read'
        ]
        output = io.StringIO()
        writer = csv.writer(output, delimiter=',', quoting=csv.QUOTE_MINIMAL)
        writer.writerow(goodreads_fields)
        from datetime import datetime
        heute_slash = datetime.now().strftime('%Y/%m/%d')

        # Read Count / Date Read aus den abgeschlossenen Durchgängen (zweimal gelesen = 2)
        anzahl_gelesen, letztes_ende = Counter(), {}
        for d in database.lade_durchgaenge_fuer_user(layout.aktiver_user_id(), nur_gelesen=True):
            anzahl_gelesen[d['book_id']] += 1
            if d['finished_at']:
                letztes_ende[d['book_id']] = max(d['finished_at'], letztes_ende.get(d['book_id'], ''))

        for b in buecher_daten:
            b_id = b['id']
            db_end = letztes_ende.get(b_id, "")
            date_read = db_end.replace('-', '/') if db_end else ""
            status_db = b['status'] or 'UNREAD'
            # Goodreads kennt kein "abgebrochen": dann zählt, ob es schon einmal gelesen wurde
            if status_db == 'ABANDONED':
                status_db = 'READ' if anzahl_gelesen[b_id] else 'UNREAD'
            status_mapping = {'READ': 'read', 'READING': 'currently-reading', 'UNREAD': 'to-read'}
            exclusive_shelf = status_mapping.get(status_db, 'to-read')
            fmt_db = b['format'] or 'PHYSICAL'
            fmt_mapping = {'PHYSICAL': 'Paperback', 'EBOOK': 'ebook', 'AUDIOBOOK': 'Audiobook'}
            binding = fmt_mapping.get(fmt_db, 'Paperback')
            isbn13_raw = str(b['isbn_13']).strip() if b['isbn_13'] else ""
            isbn13_formatted = f'="{isbn13_raw}"' if isbn13_raw else ""
            erscheinungsjahr = b['published_date'][:4] if b['published_date'] else ""

            ownership_db = b['ownership'] or 'OWNED'
            
            owned_status = "0" if ownership_db == 'GIVEN_AWAY' else "1"
            owned_notes = t('ownership_given_away') if ownership_db == 'GIVEN_AWAY' else ""
            
            if ownership_db == 'LENT':
                owned_notes = t('LENT')

            row = [
                b_id, b['title'], b['author'] or t('unknown_author'), "", "", b['isbn_10'] or "", isbn13_formatted,
                b['rating'] if b['rating'] is not None else 0, "0.0", b['publisher'] or "", binding, b['pages'] or 0,
                erscheinungsjahr, erscheinungsjahr, date_read, heute_slash, "", "", exclusive_shelf,
                b['description'] or "", "", "", str(anzahl_gelesen[b_id]),
                b['quantity'] if b['quantity'] is not None else 1,
                owned_status,
                "", 
                owned_notes,
                "", "", "", date_read[:4] if date_read else ""
            ]
            writer.writerow(["" if x is None else str(x) for x in row])

        csv_bytes = output.getvalue().encode('utf-8')
        output.close()
        ui.download(csv_bytes, filename="goodreads_library_export.csv")
        ui.notify(t('export_success'), type='positive')
        ui_log_lang('log_export_data_successful')
    except Exception as ex:
        ui.notify(f"{t('export_failed')}: {str(ex)}", type='negative')
        ui_log_lang('log_export_data_error', error=str(ex))

def backup_zip_bauen(fortschritt):
    """Baut das Backup-ZIP (läuft in einem Hintergrund-Thread, blockiert den Server nicht).

    fortschritt: dict, das laufend mit 'fertig' und 'gesamt' (Dateien) aktualisiert wird.
    """
    medien = []
    for ordner in ('covers', 'authors'):
        pfad = os.path.join('data', ordner)
        if os.path.exists(pfad):
            for root, _, files in os.walk(pfad):
                medien.extend(os.path.join(root, f) for f in files)
    fortschritt['gesamt'] = len(medien) + 1
    fortschritt['fertig'] = 0

    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        if os.path.exists(database.DB_PATH):
            zip_file.writestr(os.path.basename(database.DB_PATH), database.datenbank_als_bytes())
        fortschritt['fertig'] = 1
        for datei in medien:
            arcname = os.path.join('media', os.path.relpath(datei, start='data'))
            # Bilder sind schon komprimiert: nur speichern, nicht noch einmal packen (schneller)
            zip_file.write(datei, arcname=arcname, compress_type=zipfile.ZIP_STORED)
            fortschritt['fertig'] += 1
    return zip_buffer.getvalue()


async def backup_erstellen(knopf, status_label, balken):
    fortschritt = {'fertig': 0, 'gesamt': 1}

    def anzeigen():
        gesamt = max(1, fortschritt['gesamt'])
        balken.set_value(fortschritt['fertig'] / gesamt)
        status_label.set_text(t('backup_progress').format(fertig=fortschritt['fertig'], gesamt=gesamt))

    knopf.disable()
    status_label.set_visibility(True)
    balken.set_visibility(True)
    anzeige_timer = ui.timer(0.2, anzeigen)
    try:
        daten = await asyncio.to_thread(backup_zip_bauen, fortschritt)
        anzeigen()
        ui.download(daten, filename="buecherregal_backup.zip")
        ui.notify(t('notify_backup_created'), type='positive')
        ui_log_lang('log_creating_backup_data_successful')
    except Exception as e:
        ui.notify(t('notify_backup_create_error').format(error=e), type='negative')
        ui_log_lang('log_creating_backup_data_error', error=str(e))
    finally:
        anzeige_timer.cancel()
        knopf.enable()
        status_label.set_visibility(False)
        balken.set_visibility(False)

async def backup_einspielen(e):
    try:
        if hasattr(e, 'file') and e.file:
            zip_content = await e.file.read()
        else:
            raise AttributeError("NiceGUI 'e.file' nicht gefunden.")
        zip_buffer = BytesIO(zip_content)
        db_datei = str(database.DB_PATH)
        data_dir = 'data'
        # Nur in diese Ordner dürfen Mediendateien aus dem Backup geschrieben werden
        erlaubte_ordner = [os.path.realpath(os.path.join(data_dir, o)) for o in ('covers', 'authors')]

        def sicherer_zielpfad(rel_path):
            """Liefert den absoluten Zielpfad oder None, falls er aus covers/ bzw. authors/ ausbricht (Zip-Slip)."""
            ziel = os.path.realpath(os.path.join(data_dir, rel_path))
            for ordner in erlaubte_ordner:
                try:
                    if ziel != ordner and os.path.commonpath([ordner, ziel]) == ordner:
                        return ziel
                except ValueError:  # z.B. anderes Laufwerk unter Windows
                    pass
            return None

        with zipfile.ZipFile(zip_buffer, 'r') as zip_file:
            dateien_im_zip = zip_file.namelist()
            if not any(f.endswith('.db') for f in dateien_im_zip):
                ui.notify(t('notify_backup_no_db'), type='negative')
                ui_log_lang('log_wrong_backup_data')
                return

            # 1. ERST alle Einträge prüfen, BEVOR irgendetwas gelöscht oder geschrieben wird
            medien_dateien = []  # (zip_member, zielpfad)
            for member in zip_file.infolist():
                if not member.filename.startswith('media/') or member.is_dir():
                    continue
                rel_path = member.filename.replace('media/', '', 1)
                ziel = sicherer_zielpfad(rel_path)
                if ziel is None:
                    ui.notify(t('backup_unsafe_paths'), type='negative')
                    ui_log_lang('log_wrong_backup_data')
                    return
                medien_dateien.append((member, ziel))

            # 2. Jetzt ist das Backup geprüft: alte Medien entfernen und alles einspielen
            for ordner in ['covers', 'authors']:
                pfad = os.path.join(data_dir, ordner)
                if os.path.exists(pfad): shutil.rmtree(pfad)
                os.makedirs(pfad, exist_ok=True)

            db_member = next(m for m in zip_file.infolist() if m.filename.endswith('.db'))
            with open(db_datei, 'wb') as f: f.write(zip_file.read(db_member.filename))

            for member, ziel in medien_dateien:
                os.makedirs(os.path.dirname(ziel), exist_ok=True)
                with open(ziel, 'wb') as f: f.write(zip_file.read(member.filename))

        # Ältere Backups auf den aktuellen Tabellenstand bringen (z.B. neue Tabelle app_settings)
        database.init_db()
        ui.notify(t('notify_backup_restored'), type='positive', duration=5)
        ui_log_lang('log_import_backup_data_successful')
    except Exception as ex:
        ui.notify(t('notify_backup_restore_error').format(error=ex), type='negative')
        ui_log_lang('log_import_backup_data_error', error=str(ex))

def werksreset_ausfuehren():
    try:
        db_datei = str(database.DB_PATH)
        covers_dir, autoren_dir = os.path.join('data', 'covers'), os.path.join('data', 'authors')
        if os.path.exists(db_datei):
            try: os.remove(db_datei)
            except PermissionError: database.datenbank_strukturen_leeren()
        for ordner_pfad in [covers_dir, autoren_dir]:
            if os.path.exists(ordner_pfad): shutil.rmtree(ordner_pfad)
            os.makedirs(ordner_pfad, exist_ok=True)
        database.init_db()
        ui.notify(t('notify_reset_done'), type='warning', duration=5)
        ui_log_lang('log_reset_success')
    except Exception as e:
        ui.notify(t('notify_reset_error').format(error=e), type='negative')
        ui_log_lang('log_reset_error', error=str(e))



@ui.page('/settings')
def einstellungen_seite():
    
    
    bg_card = 'bg-slate-50 border-slate-200 text-slate-700 dark:bg-slate-800 dark:border-slate-700 dark:text-slate-100'
    bg_pill = 'bg-slate-200 text-slate-700 dark:bg-slate-900 dark:text-slate-200'
    text_main = 'text-slate-700 dark:text-slate-100'
    text_sub = 'text-slate-500 dark:text-slate-400'

    with basis_layout('settings'):
        ui.label(t('settings_title')).classes(f'text-2xl font-bold mb-2 {text_main}')
        ui.label(t('settings_subtitle')).classes(f'text-sm mb-6 {text_sub}')
        
        # ==========================================
        # NEU: UNTERNAVIGATION (TAB-LEISTE)
        # ==========================================
        with ui.tabs().classes('w-full border-b border-slate-200 dark:border-slate-700 mb-6') as einstellung_tabs:
            tab_allgemein = ui.tab(t('settings_tab_general'), icon='tune')
            tab_daten = ui.tab(t('settings_tab_data'), icon='cloud_sync')
            tab_logs = ui.tab(t('settings_tab_logs'), icon='terminal')

        with ui.tab_panels(einstellung_tabs, value=tab_allgemein).classes('w-full bg-transparent p-0 no-scrollbar'):
            
            # ------------------------------------------
            # REITER 1: ALLGEMEINE EINSTELLUNGEN
            # ------------------------------------------
            with ui.tab_panel(tab_allgemein).classes('p-0 gap-6 grid grid-cols-1 md:grid-cols-2 items-start'):
                
                # SEKTION 1: UI & DESIGN
                with ui.card().classes(f'w-full p-6 border shadow-sm col-span-full {bg_card}'):
                    ui.label(t('ui_design_title')).classes(f'text-lg font-bold {text_main} mb-2')
                    ui.label(t('ui_design_subtitle')).classes(f'text-xs {text_sub} -mt-2 mb-4')
                    
                    current_settings = database.lade_user_settings(layout.aktiver_user_id())
                    
                    async def ui_einstellungen_speichern():
                        database.aktualisiere_user_settings(
                            layout.aktiver_user_id(),
                            view_mode=ansicht_select.value,
                            dark_mode=dark_switch.value,
                        )
                        if dark_switch.value:
                            ui.dark_mode().enable()
                        else:
                            ui.dark_mode().disable()
                        ui.notify(t('notify_saved'), type='positive', duration=1)
                        await asyncio.sleep(0.2)
                        ui.navigate.to('/settings')

                    with ui.row().classes('w-full items-center justify-between gap-4 flex-wrap mb-4'):
                        view_opts = {
                            'PAGINATED': f"📄 {t('view_paginated')}", 
                            'INFINITE': f"📜 {t('view_infinite')}"
                        }
                        ansicht_select = ui.select(
                            options=view_opts, 
                            value=current_settings['view_mode'],
                            label=t('shelf_view_mode'),
                            on_change=ui_einstellungen_speichern
                        ).classes('w-64 px-1').props('outlined dense')
                        
                        dark_switch = ui.switch(
                            t('activate_darkmode'), 
                            value=current_settings['dark_mode'],
                            on_change=ui_einstellungen_speichern
                        ).classes(f'font-medium {text_main}')

                # ==========================================
                # SEKTION 1a: FUNKTIONEN AN/AUS
                # ==========================================
                with ui.card().classes(f'w-full p-6 border shadow-sm col-span-full {bg_card}'):
                    ui.label(t('features_title')).classes(f'text-lg font-bold {text_main} mb-2')
                    ui.label(t('features_subtitle')).classes(f'text-xs {text_sub} -mt-2 mb-4')

                    aktive_funktionen = features.aktive(layout.aktiver_user_id())

                    async def funktion_umschalten(schluessel, wert):
                        features.setzen(layout.aktiver_user_id(), schluessel, wert)
                        ui.notify(t('notify_saved'), type='positive', duration=1)
                        await asyncio.sleep(0.2)
                        ui.navigate.to('/settings')  # Menü neu aufbauen

                    with ui.element('div').classes('w-full grid grid-cols-1 md:grid-cols-2 gap-3'):
                        for funktion in features.FUNKTIONEN:
                            with ui.row().classes('w-full items-center justify-between gap-3 no-wrap p-3 rounded-xl '
                                                  'border border-slate-200 dark:border-slate-700/50 bg-slate-900/5 dark:bg-slate-900/40'):
                                with ui.row().classes('items-center gap-3 no-wrap'):
                                    ui.icon(funktion.icon, size='sm').classes('text-blue-500 dark:text-blue-400')
                                    with ui.column().classes('gap-0'):
                                        ui.label(t(f'feature_{funktion.schluessel}_title')).classes(f'font-bold text-sm {text_main}')
                                        ui.label(t(f'feature_{funktion.schluessel}_desc')).classes(f'text-xs {text_sub} leading-tight')
                                ui.switch(value=aktive_funktionen[funktion.schluessel],
                                          on_change=lambda e, k=funktion.schluessel: funktion_umschalten(k, e.value)) \
                                    .props('color="blue"')

                # ==========================================
                # SEKTION 1b: BUCH-QUELLEN (PROVIDER)
                # ==========================================
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[300px] {bg_card}'):
                    ui.label(t('metadata_sources_title')).classes(f'text-lg font-bold {text_main} mb-1')
                    ui.label(t('metadata_sources_subtitle')).classes(f'text-xs {text_sub} mb-4 leading-tight')

                    # 1. Wir laden die Priorität direkt aus den echten User-Settings
                    current_settings = database.lade_user_settings(layout.aktiver_user_id())
                    aktueller_pool = current_settings.get('api_priority', 'isbn_de,google_books').split(',')

                    @ui.refreshable
                    def provider_liste_render():
                        with ui.column().classes('w-full gap-2'):
                            for index, p_key in enumerate(aktueller_pool):
                                # Sub-Card Styling passend zu den Pills der anderen Sektionen
                                with ui.card().classes(f'w-full p-3 flex flex-row items-center justify-between bg-slate-900/10 dark:bg-slate-900/40 shadow-none border border-slate-200 dark:border-slate-700/50 rounded-xl'):
                                    with ui.row().classes('items-center gap-3'):
                                        ui.icon('cloud' if p_key == 'google_books' else 'language', size='sm').classes('text-blue-500 dark:text-blue-400')
                                        ui.label(t(f'provider_{p_key}')).classes(f'text-sm font-semibold {text_main}') 
                                    
                                    with ui.row().classes('items-center gap-1'):
                                        # Nach oben schieben
                                        ui.button(icon='arrow_upward', on_click=lambda idx=index: provider_verschieben(idx, -1)) \
                                            .props('flat round dense size=sm').classes('text-slate-400 hover:bg-slate-500/10') \
                                            .set_visibility(index > 0)
                                        
                                        # Nach unten schieben
                                        ui.button(icon='arrow_downward', on_click=lambda idx=index: provider_verschieben(idx, 1)) \
                                            .props('flat round dense size=sm').classes('text-slate-400 hover:bg-slate-500/10') \
                                            .set_visibility(index < len(aktueller_pool) - 1)

                    def provider_verschieben(index, richtung):
                        ziel = index + richtung
                        
                        # Plätze im Array tauschen
                        aktueller_pool[index], aktueller_pool[ziel] = aktueller_pool[ziel], aktueller_pool[index]
                        api_order_str = ",".join(aktueller_pool)
                        
                        # In der DB abspeichern (nur die Reihenfolge, die übrigen Einstellungen bleiben)
                        database.aktualisiere_user_settings(layout.aktiver_user_id(), api_priority=api_order_str)
                        
                        # In dein neues Live-Terminal loggen!
                        ui_log_lang(f"[Settings] API-Reihenfolge geändert: {api_order_str}")
                        provider_liste_render.refresh()

                    # Initiales Rendern der Liste triggern
                    provider_liste_render()

                # SEKTION 2: BENUTZERVERWALTUNG
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[300px] {bg_card}'):
                    ui.label(t('user_management')).classes(f'text-lg font-bold {text_main} mb-2')
                    
                    with ui.row().classes('w-full items-center gap-3 no-wrap mb-4'):
                        neuer_user_input = ui.input(label=t('new_username')).classes('flex-1 px-1').props('outlined dense')
                        async def user_speichern():
                            name = neuer_user_input.value.strip()
                            if not name:
                                ui.notify(t('error_empty_name'), type='warning')
                                return
                            
                            if database.speichere_user_in_db(name, database.haushalt_von(layout.aktiver_user_id())):
                                ui.notify(f'{t("user")} "{name}" {t("notify_user_added")}', type='positive')
                                ui_log_lang('log_create_user_success', name=name)
                                
                                neuer_user_input.value = ''
                                user_liste_refresh.refresh()
                            else:
                                ui.notify(t('error_user_exists'), type='negative')
                                ui_log_lang('log_create_user_error', name=name)
                        ui.button(icon='person_add', on_click=user_speichern).classes('bg-slate-700 text-white p-2.5 rounded shadow-sm')
                    
                    ui.separator().classes('my-4 dark:bg-slate-700')
                    ui.label(t('existing_users')).classes(f'text-sm font-bold mb-2 {text_sub}')
                    
                    @ui.refreshable
                    def user_liste_refresh():
                        user_liste = database.lade_alle_user()
                        with ui.element('div').classes('flex flex-wrap gap-2'):
                            for u_id, u_name in user_liste:
                                with ui.element('div').classes(f'flex items-center rounded-full pl-3 pr-1 py-1 gap-2 shadow-sm {bg_pill}'):
                                    ui.label(u_name).classes('text-sm font-medium')
                                    if u_id == layout.aktiver_user_id():
                                        ui.badge(t('active'), color='blue').classes('text-[10px]')
                                    else:
                                        async def user_loeschen_klick(id_zu_loeschen=u_id, name_zu_loeschen=u_name):
                                            with ui.dialog() as dialog, ui.card().classes('p-4 w-full max-w-sm flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                                                ui.label(f'{t("confirm_delete_user_text")} "{name_zu_loeschen}"?').classes('text-sm mb-4')
                                                with ui.row().classes('w-full justify-end gap-3'):
                                                    ui.button(t('cancel'), on_click=dialog.close).classes('text-slate-500').props('flat')
                                                    async def definitiv_loeschen():
                                                        if database.loesche_user_aus_db(id_zu_loeschen):
                                                            ui.notify(f'"{name_zu_loeschen}" {t("notify_user_deleted")}', type='info')
                                                            ui_log_lang('log_delete_user_success', name=name_zu_loeschen)
                                                            user_liste_refresh.refresh()
                                                        dialog.close()
                                                    ui.button(t('delete'), on_click=definitiv_loeschen).classes('bg-red-500 text-white')
                                            dialog.open()
                                        ui.button(icon='close', on_click=user_loeschen_klick).props('round dense flat size=sm').classes('text-red-500 hover:bg-red-900/30')
                    user_liste_refresh()

                # SEKTION 2a: HAUSHALTE (getrennte Büchereien)
                with ui.card().classes(f'w-full p-6 border shadow-sm {bg_card}'):
                    ui.label(t('households_title')).classes(f'text-lg font-bold {text_main}')
                    ui.label(t('households_subtitle')).classes(f'text-xs {text_sub} mb-3')

                    def neu_laden(meldung):
                        # Haushalte ändern Nutzerauswahl, Regal und Standorte -> ganze Seite neu aufbauen
                        ui.notify(meldung, type='positive')
                        ui.navigate.to('/settings')

                    with ui.row().classes('w-full items-center gap-3 no-wrap mb-4'):
                        neuer_haushalt_input = ui.input(label=t('household_name')).classes('flex-1 px-1').props('outlined dense')

                        def haushalt_anlegen():
                            name = (neuer_haushalt_input.value or '').strip()
                            if not name:
                                ui.notify(t('error_empty_name'), type='warning')
                                return
                            if database.lege_haushalt_an(name) is None:
                                ui.notify(t('error_household_exists'), type='negative')
                                return
                            ui_log_lang(f"[Settings] Haushalt angelegt: {name}")
                            neu_laden(f'"{name}" {t("notify_household_added")}')
                        ui.button(icon='add_home', on_click=haushalt_anlegen).classes('bg-slate-700 text-white p-2.5 rounded shadow-sm')

                    ui.separator().classes('my-2 dark:bg-slate-700')

                    def umbenennen_dialog(haushalt):
                        with ui.dialog() as dialog, ui.card().classes('p-4 w-full max-w-sm flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                            ui.label(t('household_rename')).classes('text-sm font-bold')
                            name_input = ui.input(label=t('household_name'), value=haushalt['name']).classes('w-full').props('outlined dense autofocus')

                            def speichern():
                                name = (name_input.value or '').strip()
                                if not name:
                                    ui.notify(t('error_empty_name'), type='warning')
                                elif not database.benenne_haushalt_um(haushalt['id'], name):
                                    ui.notify(t('error_household_exists'), type='negative')
                                else:
                                    dialog.close()
                                    neu_laden(t('notify_household_renamed'))
                            with ui.row().classes('w-full justify-end gap-2'):
                                ui.button(t('cancel'), on_click=dialog.close).classes('text-slate-500').props('flat')
                                ui.button(t('save'), on_click=speichern).classes('bg-slate-700 text-white')
                        dialog.open()

                    def haushalt_loeschen(haushalt):
                        if database.loesche_haushalt(haushalt['id']):
                            ui_log_lang(f"[Settings] Haushalt gelöscht: {haushalt['name']}")
                            neu_laden(f'"{haushalt["name"]}" {t("notify_household_deleted")}')
                        else:
                            ui.notify(t('household_delete_hint'), type='warning')

                    def person_holen(user, haushalt):
                        if database.setze_haushalt_von_user(user['id'], haushalt['id']):
                            ui_log_lang(f"[Settings] {user['name']} -> Haushalt {haushalt['name']}")
                            neu_laden(t('notify_person_moved').format(name=user['name'], household=haushalt['name']))

                    haushalte = database.lade_haushalte()
                    personen = database.lade_user_mit_haushalt()
                    mein_haushalt = database.haushalt_von(layout.aktiver_user_id())
                    with ui.column().classes('w-full gap-3'):
                        for h in haushalte:
                            mitglieder = [p for p in personen if p['household_id'] == h['id']]
                            andere = {p['id']: f"{p['name']} ({p['household_name']})" for p in personen if p['household_id'] != h['id']}
                            with ui.element('div').classes('w-full rounded-lg border border-slate-200 dark:border-slate-700 p-3 flex flex-col gap-2'):
                                with ui.row().classes('w-full items-center gap-2 no-wrap'):
                                    ui.icon('home', size='sm').classes('text-slate-500 dark:text-slate-400')
                                    ui.label(h['name']).classes(f'font-bold {text_main} truncate')
                                    if h['id'] == mein_haushalt:
                                        ui.badge(t('household_yours'), color='blue').classes('text-[10px]')
                                    if h['shared']:
                                        ui.badge(t('household_shared_badge'), color='green').classes('text-[10px]')
                                    ui.space()
                                    ui.label(f"{h['buecher']} {t('household_books')}").classes(f'text-xs {text_sub} whitespace-nowrap')
                                    ui.button(icon='edit', on_click=lambda h=h: umbenennen_dialog(h)) \
                                        .props('round dense flat size=sm').classes('text-slate-500').tooltip(t('household_rename'))
                                    leer = h['personen'] == 0 and h['buecher'] == 0
                                    loeschen = ui.button(icon='delete', on_click=lambda h=h: haushalt_loeschen(h)) \
                                        .props('round dense flat size=sm').classes('text-red-500' if leer else 'text-slate-300 dark:text-slate-600')
                                    loeschen.tooltip(t('delete') if leer else t('household_delete_hint'))

                                with ui.element('div').classes('flex flex-wrap gap-2'):
                                    if not mitglieder:
                                        ui.label(t('household_no_persons')).classes(f'text-xs italic {text_sub}')
                                    for p in mitglieder:
                                        with ui.element('div').classes(f'flex items-center rounded-full px-3 py-1 gap-1 shadow-sm {bg_pill}'):
                                            ui.icon('person', size='xs')
                                            ui.label(p['name']).classes('text-sm font-medium')

                                # Freigeben entscheidet der Haushalt selbst -> Schalter nur beim eigenen
                                if h['id'] == mein_haushalt:
                                    def freigabe_umschalten(e, h=h):
                                        database.setze_haushalt_freigabe(h['id'], e.value)
                                        ui_log_lang(f"[Settings] Haushalt {h['name']} freigegeben: {e.value}")
                                        neu_laden(t('household_shared_on') if e.value else t('household_shared_off'))
                                    with ui.row().classes('w-full items-center gap-2 no-wrap'):
                                        ui.switch(t('household_share'), value=bool(h['shared']), on_change=freigabe_umschalten)
                                        ui.icon('info_outline', size='xs').classes(f'{text_sub}').tooltip(t('household_share_desc'))

                                if andere:
                                    ui.select(options=andere, label=t('household_add_person'),
                                              on_change=lambda e, h=h: person_holen(next(p for p in personen if p['id'] == e.value), h)) \
                                        .classes('w-full').props('outlined dense options-dense')

                # SEKTION 3: STANDORTVERWALTUNG
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[300px] {bg_card}'):
                    ui.label(t('manage_locations')).classes(f'text-lg font-bold {text_main} mb-2')
                    
                    with ui.row().classes('w-full items-center gap-3 no-wrap mb-4'):
                        neues_regal_input = ui.input(label=t('location_name')).classes('flex-1 px-1').props('outlined dense')
                        async def regal_speichern():
                            name = neues_regal_input.value.strip()
                            if not name:
                                ui.notify(t('error_empty_name'), type='warning')
                                return
                            if database.speichere_regal_in_db(layout.aktiver_user_id(), name):
                                ui.notify(f'"{name}" {t("notify_location_added")}', type='positive')
                                ui_log_lang('log_create_shelf_success', name=name)
                                neues_regal_input.value = ''
                                regal_liste_refresh.refresh()
                            else:
                                ui.notify(t('error_location_exists'), type='negative')
                                ui_log_lang('log_create_shelf_error', name=name)
                        ui.button(icon='add', on_click=regal_speichern).classes('bg-slate-700 text-white p-2.5 rounded shadow-sm')

                    ui.separator().classes('my-4 dark:bg-slate-700')
                    ui.label(t('existing_locations')).classes(f'text-sm font-bold mb-2 {text_sub}')
                    
                    @ui.refreshable
                    def regal_liste_refresh():
                        regale = database.lade_alle_regale(layout.aktiver_user_id())
                        with ui.element('div').classes('flex flex-wrap gap-2'):
                            for r_id, r_name in regale:
                                with ui.element('div').classes(f'flex items-center rounded-full pl-3 pr-1 py-1 gap-2 shadow-sm {bg_pill}'):
                                    ui.label(r_name).classes('text-sm font-medium')
                                    async def regal_loeschen_klick(id_zu_loeschen=r_id, name_zu_loeschen=r_name):
                                        with ui.dialog() as dialog, ui.card().classes('p-4 w-full max-w-sm flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                                            ui.label(f'"{name_zu_loeschen}" {t("confirm_delete_location_text")}').classes('text-sm mb-4')
                                            with ui.row().classes('w-full justify-end gap-2'):
                                                ui.button(t('cancel'), on_click=dialog.close).classes('text-slate-500').props('flat')
                                                async def definitiv_loeschen():
                                                    if database.loesche_regal_aus_db(id_zu_loeschen):
                                                        ui.notify(f'"{name_zu_loeschen}" {t("notify_location_deleted")}', type='info')
                                                        ui_log_lang('log_delete_shelf_success', name=name_zu_loeschen)
                                                        regal_liste_refresh.refresh()
                                                    dialog.close()
                                                ui.button(t('delete'), on_click=definitiv_loeschen).classes('bg-red-500 text-white')
                                        dialog.open()
                                    ui.button(icon='close', on_click=regal_loeschen_klick).props('round dense flat size=sm').classes('text-red-500 hover:bg-red-900/30')
                    regal_liste_refresh()

                # SEKTION 4: GENRE-VERWALTUNG
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[300px] {bg_card}'):
                    ui.label(t('manage_genres')).classes(f'text-lg font-bold {text_main} mb-2')
                    
                    with ui.row().classes('w-full items-center gap-3 no-wrap mb-4'):
                        neues_genre_input = ui.input(label=t('genre_name')).classes('flex-1 px-1').props('outlined dense')
                        async def genre_speichern():
                            name = neues_genre_input.value.strip()
                            if not name:
                                ui.notify(t('error_empty_name'), type='warning')
                                return
                            if database.speichere_genre_in_db(layout.aktiver_user_id(), name):
                                ui.notify(f'"{name}" {t("notify_genre_added")}', type='positive')
                                ui_log_lang('log_create_genre_success', name=name)
                                neues_genre_input.value = ''
                                genre_liste_refresh.refresh()
                            else:
                                ui.notify(t('error_genre_exists'), type='negative')
                                ui_log_lang('log_create_genre_error', name=name)
                        ui.button(icon='add', on_click=genre_speichern).classes('bg-slate-700 text-white p-2.5 rounded shadow-sm')

                    andere_user = database.lade_andere_user_mit_genres(layout.aktiver_user_id())
                    if andere_user:
                        with ui.element('div').classes('w-full p-3 rounded border border-dashed border-slate-300 dark:border-slate-700 mb-4 bg-slate-50/50 dark:bg-slate-900/50 flex flex-col gap-2'):
                            ui.label(t('profile_copy:')).classes(f'text-xs font-bold uppercase tracking-wider {text_sub}')
                            
                            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                                user_opts = {u_id: u_name for u_id, u_name in andere_user}
                                user_auswahl = ui.select(options=user_opts, label=t('choose_user')).classes('flex-1 max-w-xs px-1').props('outlined dense')
                                
                                async def import_starten():
                                    if not user_auswahl.value:
                                        ui.notify(t('choose_user_first'), type='warning')
                                        return
                                    database.kopiere_genres_von_user(user_auswahl.value, layout.aktiver_user_id())
                                    ui.notify(t('genre_copy_successful'), type='positive')
                                    ui_log_lang('log_copy_genre_success', name=user_auswahl)
                                    user_auswahl.value = None
                                    genre_liste_refresh.refresh()
                                
                                ui.button(icon='download', on_click=import_starten).classes('bg-blue-600 text-white p-2.5 rounded shadow-sm').tooltip(t('import_genre'))

                    ui.separator().classes('my-4 dark:bg-slate-700')
                    ui.label(t('existing_genres')).classes(f'text-sm font-bold mb-2 {text_sub}')
                    
                    @ui.refreshable
                    def genre_liste_refresh():
                        genres = database.lade_alle_genres(layout.aktiver_user_id())
                        with ui.element('div').classes('flex flex-wrap gap-2'):
                            if not genres:
                                ui.label(t('no_genres_hint')).classes('text-xs italic text-slate-400')
                            for g_id, g_name in genres:
                                with ui.element('div').classes(f'flex items-center rounded-full pl-3 pr-1 py-1 gap-2 shadow-sm {bg_pill}'):
                                    ui.label(g_name).classes('text-sm font-medium')
                                    async def genre_loeschen_klick(id_zu_loeschen=g_id, name_zu_loeschen=g_name):
                                        with ui.dialog() as dialog, ui.card().classes('p-4 w-full max-w-sm flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                                            ui.label(f'"{name_zu_loeschen}" {t("confirm_delete_genre_text")}').classes('text-sm mb-4')
                                            with ui.row().classes('w-full justify-end gap-2'):
                                                ui.button(t('cancel'), on_click=dialog.close).classes('text-slate-500').props('flat')
                                                async def definitiv_loeschen():
                                                    if database.loesche_genre_aus_db(id_zu_loeschen):
                                                        ui.notify(f'"{name_zu_loeschen}" {t("notify_genre_deleted")}', type='info')
                                                        ui_log_lang('log_delete_genre_success', name=name_zu_loeschen)
                                                        genre_liste_refresh.refresh()
                                                    dialog.close()
                                                ui.button(t('delete'), on_click=definitiv_loeschen).classes('bg-red-500 text-white')
                                        dialog.open()
                                    ui.button(icon='close', on_click=genre_loeschen_klick).props('round dense flat size=sm').classes('text-red-500 hover:bg-red-900/30')
                    genre_liste_refresh()

            # ------------------------------------------
            # REITER 2: DATENVERWALTUNG (IMPORT/EXPORT)
            # ------------------------------------------
            with ui.tab_panel(tab_daten).classes('p-0 gap-6 grid grid-cols-1 md:grid-cols-2 items-start'):
                
                ui.label(t('settings_importexport_title')).classes(f'text-lg font-bold col-span-full {text_main} uppercase tracking-wide -mb-2')

                # DATEI-IMPORT
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[250px] flex flex-col justify-between {bg_card}'):
                    with ui.element('div'):
                        ui.label(t('import_file_title')).classes(f'text-lg font-bold {text_main}')
                        ui.label(t('import_file_subtitle')).classes(f'text-xs {text_sub} mb-4')
                    
                    status_container = ui.element('div').classes('w-full flex flex-col gap-1')
                    
                    upload_field = ui.upload(auto_upload=True).props(
                        f'accept=.csv,.txt label="{t("import_select_file")}" hide-upload-btn label-slot outlined dense'
                    ).classes('w-full h-[40px]')
                    upload_field.on_upload(lambda e: handle_upload(e, status_container, upload_field))

                # DATEI-EXPORT
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[250px] flex flex-col justify-between {bg_card}'):
                    with ui.element('div'):
                        ui.label(t('export_file_title')).classes(f'text-lg font-bold {text_main}')
                        ui.label(t('export_file_subtitle')).classes(f'text-xs {text_sub} mb-4')
                    
                    ui.button(t('export_btn_text'), icon='download', on_click=exportiere_buecher).classes('bg-slate-700 hover:bg-slate-600 text-white h-[40px] w-full shadow-sm rounded text-sm py-0')

                # ==========================================
                # NEU: GLOBALER HOME ASSISTANT API SCHALTER
                # ==========================================
                ui.label(t('settings_api_title')).classes(f'text-lg font-bold col-span-full {text_main} uppercase tracking-wide -mb-2')
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[250px] flex flex-col justify-between {bg_card}'):
                    with ui.element('div'):
                        ui.label(t('api_integration')).classes(f'text-lg font-bold {text_main}')
                        ui.label(t('api_main_desc')).classes(f'text-xs {text_sub} mb-4')
                    
                    async def api_umschalten():
                        # Dauerhaft in der DB speichern (übersteht Neustarts/Updates)
                        api.setze_api_aktiv(api_switch.value)
                        ui.notify(t('api_status'), type='positive', duration=1)
                        ui_log_lang('log_api_status')
                    
                    with ui.row().classes('w-full items-center justify-between p-3 rounded-xl bg-slate-900/10 dark:bg-slate-900/40 border border-slate-200 dark:border-slate-700/50'):
                        with ui.column().classes('gap-0 flex-1 pr-2'):
                            ui.label(t('api_activate')).classes('font-bold text-sm text-slate-800 dark:text-slate-100')
                            ui.label(t('api_desc')).classes('text-[11px] text-slate-400 leading-tight mt-0.5')
                        
                        api_switch = ui.switch(
                            value=api.ist_api_aktiv(),
                            on_change=api_umschalten
                        ).props('color="blue"')


                ui.label(t('settings_backup_title')).classes(f'text-lg font-bold col-span-full {text_main} uppercase tracking-wide mt-2 -mb-2')
                # DATENSICHERUNG
                with ui.card().classes(f'w-full p-6 border shadow-sm min-h-[250px] flex flex-col justify-between {bg_card}'):
                    with ui.element('div'):
                        ui.label(t('settings_backup_subtitle')).classes(f'text-md font-bold {text_main} mb-1')
                        ui.label(t('settings_backup_desc')).classes(f'text-xs {text_sub} mb-4')
                    
                    with ui.row().classes('w-full items-stretch gap-3 no-wrap mt-2'):
                        backup_knopf = ui.button(t('settings_backup_download'), icon='download').classes('flex-1 bg-slate-700 hover:bg-slate-600 text-white rounded shadow-sm text-sm py-0')
                        
                        ui.upload(auto_upload=True, max_files=1).props(
                            f'accept=.zip label="{t("settings_backup_restore")}" hide-upload-btn label-slot outlined dense'
                        ).classes('flex-1 h-[40px]').on_upload(lambda e: backup_einspielen(e))

                    backup_balken = ui.linear_progress(value=0, show_value=False, color='blue').classes('w-full mt-3')
                    backup_status = ui.label('').classes(f'text-xs {text_sub} mt-1')
                    backup_balken.set_visibility(False)
                    backup_status.set_visibility(False)
                    backup_knopf.on_click(lambda: backup_erstellen(backup_knopf, backup_status, backup_balken))

                # GEFAHRENZONE
                with ui.card().classes(f'w-full p-6 border border-red-300 dark:border-red-900/40 bg-red-50/50 dark:bg-red-950/10 min-h-[250px] flex flex-col justify-between shadow-sm'):
                    with ui.element('div'):
                        ui.label(t('settings_reset_title')).classes('text-md font-bold text-red-700 dark:text-red-400 mb-1')
                        ui.label(t('settings_reset_desc')).classes('text-xs text-red-900/80 dark:text-red-300/80 mb-4')
                    
                    with ui.dialog() as reset_dialog, ui.card().classes('p-6 w-full max-w-md flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                        ui.label(t('settings_reset_confirm_title')).classes('text-lg font-bold text-red-600 dark:text-red-400')
                        ui.label(t('settings_reset_confirm_desc')).classes(f'text-sm {text_sub}')
                        with ui.row().classes('w-full justify-end gap-3 mt-2'):
                            ui.button(t('cancel'), on_click=reset_dialog.close).classes('text-slate-500').props('flat')
                            ui.button(t('settings_reset_execute'), on_click=lambda: [reset_dialog.close(), werksreset_ausfuehren()]).classes('bg-red-600 text-white')

                    ui.button(t('settings_reset_btn'), icon='delete_forever', on_click=reset_dialog.open).classes('bg-red-600 hover:bg-red-700 text-white h-[40px] w-full rounded shadow-sm text-sm py-0')

            # ------------------------------------------
            # REITER 3: NEU - LIVE CONTAINER LOGS
            # ------------------------------------------
            with ui.tab_panel(tab_logs).classes('p-0 gap-4 flex flex-col w-full'):
                with ui.card().classes(f'w-full p-6 border shadow-sm {bg_card}'):
                    ui.label(t('logs_live_title')).classes(f'text-lg font-bold {text_main} mb-1')
                    ui.label(t('logs_live_subtitle')).classes(f'text-xs {text_sub} mb-4')
                    
                    with ui.scroll_area().classes('w-full h-96 p-4 bg-slate-950 dark:bg-black rounded-xl border border-slate-700/60 shadow-inner') as log_scroll:
                        live_log_box = ui.label(t('logs_loading_hint')).classes('font-mono text-[11px] text-emerald-400 whitespace-pre leading-relaxed')
                
                # ui.timer ist an diesen Browser-Client gebunden und stoppt automatisch,
                # sobald der Tab geschlossen wird (früher: unendliche while-Schleife pro Besuch).
                def logs_aktualisieren():
                    neuer_text = "\n".join(UI_LOG_BUFFER)
                    if live_log_box.text != neuer_text:
                        live_log_box.text = neuer_text
                        log_scroll.scroll_to(percent=100, duration=0.2)

                ui.timer(1.0, logs_aktualisieren)

        # ==========================================
        # FOOTER (VERSION & ENTWICKLER)
        # ==========================================
        with ui.element('div').classes('col-span-full w-full flex flex-col items-center justify-center gap-1 mt-12 mb-4 text-[11px] font-mono tracking-wide text-slate-400 dark:text-slate-500'):
            ui.separator().classes('w-16 mb-2 opacity-50 dark:opacity-30')
            with ui.row().classes('items-center gap-1.5'):
                ui.icon('code', size='xs')
                ui.label('Booktracker v0.9.1')
            with ui.row().classes('items-center gap-1.5'):
                ui.icon('copyright', size='xs')
                ui.label('Developed by Shad-Rasi')
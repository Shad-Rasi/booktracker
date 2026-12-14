import os
import asyncio
import base64
from datetime import datetime
from nicegui import ui
import database
import book_api
import scanner
import layout
from layout import basis_layout 
import translations
from translations import t
from logger import ui_log_lang

GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")

@ui.page('/add')
def buch_hinzufuegen(wunsch: str = ''):
    # /add?wunsch=<id>: Wunsch von der Wunschliste übernehmen ("Gekauft – ins Regal")
    vorlage = None
    if wunsch.isdigit():
        vorlage = database.lade_wunsch(layout.aktiver_user_id(), int(wunsch))
    formular_rendern(vorlage=vorlage)

@ui.page('/edit/{book_id}')
def buch_bearbeiten(book_id: int):
    aktuelles_buch = database.lade_buch(layout.aktiver_user_id(), book_id)
    
    if not aktuelles_buch:
        with basis_layout('edit_book'):
            ui.label(t('book_loading')).classes('italic text-slate-400')
            ui.navigate.to('/') 
        return
        
    formular_rendern(edit_id=book_id, daten=aktuelles_buch)


def formular_rendern(edit_id=None, daten=None, vorlage=None):
    ist_edit = edit_id is not None
    regale = database.lade_alle_regale(layout.aktiver_user_id())
    
    globale_genres = database.lade_alle_genres(layout.aktiver_user_id())
    genre_liste_auswahl = [g[1] for g in globale_genres]
    bereits_zugeordnete_genres = database.lade_genres_eines_buches(edit_id, layout.aktiver_user_id()) if ist_edit else []
    
    
    
    bg_card = 'bg-slate-50 border-slate-200 dark:bg-slate-800 dark:border-slate-700'
    bg_sub_section = 'bg-[#fff] border-slate-200/60 dark:bg-slate-900/40 dark:border-slate-700/50'
    text_main = 'text-slate-800 dark:text-slate-100'
    text_sub = 'text-slate-500 dark:text-slate-400'
    text_switch = 'text-slate-700 dark:text-slate-200'
    
    def feld(spalte, standard="", leer_ersetzen=False, none_ersetzen=False):
        """Wert aus der Buchzeile; ohne Buch (Neuanlage) der Standardwert.
        leer_ersetzen: leere Werte ('' / 0 / None) durch den Standard ersetzen.
        none_ersetzen: nur None durch den Standard ersetzen (0 bleibt 0)."""
        if not daten:
            return standard
        wert = daten[spalte]
        if (leer_ersetzen and not wert) or (none_ersetzen and wert is None):
            return standard
        return wert

    db_titel = feld('title')
    db_autor = feld('author')
    db_isbn = feld('isbn_13', "", leer_ersetzen=True)
    db_seiten = feld('pages', 0, none_ersetzen=True)
    db_status = feld('status', "UNREAD", leer_ersetzen=True)
    db_rating = feld('rating', 0, none_ersetzen=True)
    db_special = bool(feld('special', False))
    db_is_series = bool(feld('is_series', False))
    db_s_name = feld('series_name')
    db_s_num = feld('series_number', 0, none_ersetzen=True)
    db_start = feld('started_at')
    db_end = feld('finished_at')
    db_subtitle = feld('subtitle')
    db_translator = feld('translator')
    db_narrator = feld('narrator')
    db_illustrator = feld('illustrator')
    db_editor = feld('editor')
    db_isbn_10 = feld('isbn_10')
    db_publisher = feld('publisher')
    db_published_date = feld('published_date')
    db_language = feld('language', "de")
    db_description = feld('description')

    db_format = feld('format', "PHYSICAL", leer_ersetzen=True)
    db_ownership = feld('ownership', "OWNED", leer_ersetzen=True)
    db_quantity = feld('quantity', 1, none_ersetzen=True)
    db_location_id = feld('location_id', None)

    genre_checkboxes = {}

    # Cover-URL aus der ISBN-Suche – lokal pro Formular (NICHT als Funktions-Attribut,
    # das wäre global und würde zwischen allen Browsern geteilt).
    # Das Bild wird schon bei der Suche vom Server geladen: als Vorschau (direkt im Browser
    # würden http-Adressen von Google Books auf der HTTPS-Seite blockiert) und zum Speichern.
    gefundenes_cover = {'daten': None}

    def duplikat_dialog_zeigen(book_id, buch_titel):
        """Dialog statt ui.notify: Eine Benachrichtigung würde beim Seitenwechsel verschluckt."""
        with ui.dialog() as dialog, ui.card().classes('p-5 w-full max-w-sm flex flex-col gap-3 dark:bg-slate-800 dark:text-slate-50'):
            ui.label(t('book_exists_title')).classes('text-lg font-bold text-amber-600 dark:text-amber-400')
            ui.label(f'"{buch_titel}" {t("book_exists_text")}').classes('text-sm')
            with ui.row().classes('w-full justify-end gap-2 mt-2'):
                ui.button(t('cancel'), on_click=dialog.close).props('flat').classes('text-slate-500')
                ui.button(t('book_exists_open'), on_click=lambda: [dialog.close(), ui.navigate.to(f'/book/{book_id}')]) \
                    .classes('bg-blue-600 text-white')
        dialog.open()

    def formatiere_erscheinungsdatum(datum_str, sprache):
        if not datum_str:
            return ""
        try:
            dt = datetime.strptime(datum_str[:10], '%Y-%m-%d')
            if sprache == 'de':
                return dt.strftime('%d.%m.%Y')
            return dt.strftime('%Y-%m-%d')
        except ValueError:
            return datum_str

    async def speichern():
        title = titel_input.value.strip() if titel_input.value else ""
        if not title:
            ui.notify(t('title_missing'), type='warning')
            ui_log_lang('log_title_missing')
            return

        book_data = {
            'title': title, 
            'subtitle': subtitle_input.value.strip() if subtitle_input.value else "", 
            'author': autor_input.value.strip() if autor_input.value else "",
            'translator': translator_input.value.strip() if translator_input.value else "", 
            'narrator': narrator_input.value.strip() if narrator_input.value else "",
            'illustrator': illustrator_input.value.strip() if illustrator_input.value else "", 
            'editor': editor_input.value.strip() if editor_input.value else "",
            'isbn': isbn_input.value.strip().replace("-", "") if isbn_input.value else "", 
            'isbn_10': isbn_10_input.value.strip() if isbn_10_input.value else "",
            'publisher': publisher_input.value.strip() if publisher_input.value else "", 
            'published_date': pub_date_input.value.strip() if pub_date_input.value else "",
            'language': lang_input.value, 
            'description': desc_input.value.strip() if desc_input.value else "",
            'pages': int(seiten_input.value) if seiten_input.value is not None else 0, 
            'special': bool(special_checkbox.value), 
            'is_series': bool(series_checkbox.value),
            'series_name':  reihenname_input.value.strip() if (series_checkbox.value and reihenname_input.value) else "",
            'series_number': int(band_input.value) if (series_checkbox.value and band_input.value) else 0, 
            'location_id': location_input.value
        }
        
        user_data = {
            'status': status_input.value if status_input.value else 'UNREAD', 
            'rating': int(rating_input.value) if rating_input.value is not None else 0, 
            'format': format_input.value if format_input.value else 'PHYSICAL',
            'ownership': ownership_input.value if ownership_input.value else 'OWNED', 
            'quantity': int(quantity_input.value) if quantity_input.value is not None else 1,
            'started_at': start_date_input.value if start_date_input.value else "", 
            'finished_at': end_date_input.value if end_date_input.value else ""
        }
        
        try:
            ziel_id = database.speichere_buch_in_db(edit_id, layout.aktiver_user_id(), book_data, user_data)
        except database.BuchExistiertBereits as ex:
            vorhandenes = database.hole_buch_durch_isbn(layout.aktiver_user_id(), book_data['isbn'])
            duplikat_dialog_zeigen(ex.book_id, vorhandenes['title'] if vorhandenes else title)
            return

        aktive_book_id = edit_id if ist_edit else ziel_id
        ausgewaehlte_genres = [name for name, cb in genre_checkboxes.items() if cb.value]
        database.aktualisiere_buch_genres(aktive_book_id, ausgewaehlte_genres, layout.aktiver_user_id())

        # Cover aus der ISBN-Suche speichern (nur bei neuen Büchern; schon bei der Suche geladen)
        if not ist_edit and gefundenes_cover['daten']:
            await asyncio.to_thread(database.speichere_cover_bytes, aktive_book_id, gefundenes_cover['daten'])

        # Aus der Wunschliste übernommen: Wunsch ist erfüllt
        if vorlage and not ist_edit:
            database.erfuelle_wunsch(layout.aktiver_user_id(), vorlage['id'])

        ui.notify(t('notify_saved'), type='positive')
        ui_log_lang('log_book_saved', title = title)
        ui.navigate.to(f'/book/{aktive_book_id}')

    titel_key = 'edit_book' if ist_edit else 'add_book'
    
    with basis_layout(titel_key):
        with ui.element('div').classes('w-full max-w-4xl mx-auto mb-20 px-4 flex flex-col gap-6 content-safe'):
            ui.label(t(titel_key)).classes(f'text-2xl font-bold {text_main}')
            
            # =========================================================================
            # BLOCK 1: HARTE BUCHFAKTEN & INFORMATIONEN
            # =========================================================================
            with ui.card().classes(f'w-full p-4 sm:p-6 border shadow-xs flex flex-col gap-4 {bg_card}'):
                ui.label(t('section_book_info')).classes(f'text-sm font-bold uppercase tracking-wider {text_sub} mb-1')
                
                # ISBN-Suche + Cover-Vorschau
                with ui.row().classes('w-full items-center gap-3 flex-nowrap'):
                    with ui.row().classes('flex-1 items-center gap-2 flex-col sm:flex-row flex-nowrap'):
                        if not ist_edit:
                            isbn_input = ui.input(label=t('isbn_label'), value=db_isbn).classes('w-full sm:w-64 dark:bg-slate-900').props('outlined dense')
                            search_btn = ui.button(t('search')).classes('w-full sm:w-auto bg-blue-600 hover:bg-blue-500 text-white px-4 h-[40px] rounded')
                            # Barcode scannen: ISBN eintragen und gleich online suchen
                            scanner.scan_knopf(isbn_input, lambda: isbn_suchen()).classes('w-full sm:w-auto rounded')
                        else:
                            isbn_input = ui.input(label='ISBN 13', value=db_isbn).classes('w-full sm:w-64 dark:bg-slate-900').props('outlined dense readonly')

                    with ui.element('div').classes('relative shrink-0') as cover_box:
                        cover_vorschau = ui.image().classes('w-20 aspect-[2/3] rounded shadow object-cover')
                        if not ist_edit:
                            def cover_verwerfen():
                                gefundenes_cover['daten'] = None
                                cover_box.set_visibility(False)
                            ui.button(icon='close', on_click=cover_verwerfen) \
                                .props('round dense size=xs color=negative') \
                                .classes('absolute -top-2 -right-2').tooltip(t('cover_discard'))
                    vorhandenes_cover = database.hole_cover_url(edit_id) if ist_edit else ''
                    if ist_edit and vorhandenes_cover != '/covers/placeholder.jpg':
                        cover_vorschau.set_source(vorhandenes_cover)
                    else:
                        cover_box.set_visibility(False)

                # Titel & Untertitel
                with ui.row().classes('w-full gap-4 flex-col md:flex-row md:flex-nowrap'):
                    titel_input = ui.input(label=t('title'), value=db_titel).classes('w-full md:flex-1 dark:bg-slate-900').props('outlined dense')
                    subtitle_input = ui.input(label=t('subtitle'), value=db_subtitle).classes('w-full md:flex-1 dark:bg-slate-900').props('outlined dense')
                
                # Autor & Verlag
                with ui.row().classes('w-full gap-4 flex-col md:flex-row md:flex-nowrap'):
                    autor_input = ui.input(label=t('author'), value=db_autor).classes('w-full md:flex-1 dark:bg-slate-900').props('outlined dense')
                    publisher_input = ui.input(label=t('publisher'), value=db_publisher).classes('w-full md:flex-1 dark:bg-slate-900').props('outlined dense')

                # Kennzahlen
                with ui.row().classes('w-full items-center gap-3 mt-1 flex-wrap'):
                    seiten_input = ui.number(label=t('pages'), value=db_seiten, format='%d').classes('flex-1 min-w-[80px] sm:w-24 dark:bg-slate-900').props('outlined dense')
                    isbn_10_input = ui.input(label='ISBN 10', value=db_isbn_10).classes('flex-1 min-w-[130px] sm:w-36 dark:bg-slate-900').props('outlined dense')
                    pub_date_input = ui.input(label=t('published_date'), value=db_published_date).classes('flex-1 min-w-[130px] sm:w-36 dark:bg-slate-900').props('outlined dense')
                    
                    sprach_optionen = {'de': t('lang_de'), 'en': t('lang_en'), 'fr': 'Français', 'es': 'Español', 'it': 'Italiano'}
                    lang_input = ui.select(options=sprach_optionen, value=db_language, label=t('language')).classes('flex-1 min-w-[130px] sm:w-36 dark:bg-slate-900').props('outlined dense')
                    
                    with ui.expansion(t('manage_genres'), icon='local_offer').classes('w-full border rounded-lg bg-slate-100/50 dark:bg-slate-900/30 dark:border-slate-700/50'):
                        with ui.element('div').classes('p-4 w-full'):
                            with ui.grid().classes('w-full grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3'):
                                genre_checkboxes = {}
                                for g_name in genre_liste_auswahl:
                                    ist_gehakt = g_name in bereits_zugeordnete_genres
                                    cb = ui.checkbox(g_name, value=ist_gehakt).classes('text-sm font-medium')
                                    genre_checkboxes[g_name] = cb
                    
                    special_checkbox = ui.checkbox(t('special'), value=db_special).classes(f'w-full sm:w-auto ml-2 {text_switch}')

                # Format, Besitzstatus, Menge & Lagerort
                with ui.row().classes('w-full items-center gap-3 flex-wrap mt-1'):
                    format_options = {'PHYSICAL': t('PHYSICAL'), 'AUDIOBOOK': t('AUDIOBOOK'), 'EBOOK': t('EBOOK')}
                    format_input = ui.select(options=format_options, value=db_format, label=t('format')).classes('flex-1 min-w-[140px] sm:w-40 dark:bg-slate-900').props('outlined dense')
                    
                    ownership_options = {'OWNED': t('OWNED'), 'BORROWED': t('BORROWED'), 'LENT': t('LENT'), 'GIVEN_AWAY': t('ownership_given_away')}
                    ownership_input = ui.select(options=ownership_options, value=db_ownership, label=t('ownership')).classes('flex-1 min-w-[140px] sm:w-36 dark:bg-slate-900').props('outlined dense')
                    
                    quantity_input = ui.number(label=t('quantity'), value=db_quantity, format='%d').classes('w-20 dark:bg-slate-900').props('outlined dense')
                    
                    regale_options = {r[0]: r[1] for r in regale}
                    location_input = ui.select(options=regale_options, value=db_location_id, label=t('location')).classes('flex-1 min-w-[200px] sm:w-56 dark:bg-slate-900').props('outlined dense')

                # Mitwirkende Expandable
                with ui.row().classes('w-full'):
                    with ui.expansion(t('contributors'), icon='people').classes(f'w-full border rounded-lg bg-slate-100/50 dark:bg-slate-900/30 dark:border-slate-700/50'):
                        with ui.column().classes('w-full p-4 gap-4'):
                            with ui.row().classes('w-full gap-4 flex-col sm:flex-row sm:flex-nowrap'):
                                translator_input = ui.input(label=t('translator'), value=db_translator).classes('w-full sm:flex-1 dark:bg-slate-900').props('outlined dense')
                                narrator_input = ui.input(label=t('narrator'), value=db_narrator).classes('w-full sm:flex-1 dark:bg-slate-900').props('outlined dense')
                            with ui.row().classes('w-full gap-4 flex-col sm:flex-row sm:flex-nowrap'):
                                illustrator_input = ui.input(label=t('illustrator'), value=db_illustrator).classes('w-full sm:flex-1 dark:bg-slate-900').props('outlined dense')
                                editor_input = ui.input(label=t('editor'), value=db_editor).classes('w-full sm:flex-1 dark:bg-slate-900').props('outlined dense')

                # Buchreihe
                with ui.row().classes(f'w-full items-center gap-3 mt-1 p-3 rounded-lg border flex-wrap {bg_sub_section}'):
                    series_checkbox = ui.checkbox(t('series'), value=db_is_series).classes(f'w-full sm:w-auto {text_switch}')
                    
                    existierende_reihen = sorted(list({b['series_name'].strip() for b in database.lade_buecher_aus_db(layout.aktiver_user_id()) if b['is_series'] and b['series_name'] and b['series_name'].strip()}))
                    reihenname_input = ui.select(
                        options=existierende_reihen, 
                        value=db_s_name.strip() if db_s_name else None, 
                        label=t('series_name')
                    ).classes('flex-1 min-w-[200px] sm:w-72 dark:bg-slate-900') \
                    .props('outlined dense use-input hide-selected fill-input input-debounce="0" new-value-mode="add"') \
                    .bind_visibility_from(series_checkbox, 'value')

                    def filter_reihen(e):
                        val = e.args[0].lower() if (e.args and e.args[0]) else ""
                        reihenname_input.options = [r for r in existierende_reihen if val in r.lower()]
                        if val and not any(r.lower() == val for r in reihenname_input.options):
                            reihenname_input.value = e.args[0]

                    reihenname_input.on('filter', filter_reihen)                                              
                    band_input = ui.number(label=t('series_num'), value=db_s_num, format='%d').classes('w-24 dark:bg-slate-900').props('outlined dense').bind_visibility_from(series_checkbox, 'value')

                # Beschreibung
                desc_input = ui.textarea(label=t('description'), value=db_description).classes('w-full dark:bg-slate-900').props('outlined rows=4')
            
            # =========================================================================
            # BLOCK 2: PERSÖNLICHE NUTZER-STEUERUNG
            # =========================================================================
            with ui.card().classes(f'w-full p-4 sm:p-6 border shadow-xs flex flex-col gap-4 {bg_card}'):
                ui.label(t('section_personal_info')).classes(f'text-sm font-bold uppercase tracking-wider {text_sub} mb-1')

                # Status, Rating, Daten
                with ui.row().classes('w-full items-center gap-3 flex-wrap'):
                    status_options = {'UNREAD': t('unread'), 'READING': t('reading'), 'READ': t('read'), 'ABANDONED': t('abandoned')}
                    status_input = ui.select(options=status_options, value=db_status, label=t('status')).classes('flex-1 min-w-[140px] sm:w-44 dark:bg-slate-900').props('outlined dense')
                    
                    rating_options = {i: (t('none') if i == 0 else f'{i} {t("stars" if i > 1 else "star")}') for i in range(6)}
                    rating_input = ui.select(options=rating_options, value=db_rating, label=t('rating')).classes('flex-1 min-w-[140px] sm:w-40 dark:bg-slate-900').props('outlined dense')
                    
                    start_date_input = ui.input(label=t('start'), value=db_start).classes('flex-1 min-w-[140px] sm:w-44 dark:bg-slate-900').props('type=date outlined dense')
                    end_date_input = ui.input(label=t('end'), value=db_end).classes('flex-1 min-w-[140px] sm:w-44 dark:bg-slate-900').props('type=date outlined dense')

            # --- FOOTER BUTTONS ---
            with ui.row().classes('w-full gap-3 mt-2 flex-col-reverse sm:flex-row sm:justify-end pb-12 sm:pb-0'):
                abbruch_ziel = f'/book/{edit_id}' if ist_edit else '/'
                ui.button(t('cancel'), on_click=lambda: ui.navigate.to(abbruch_ziel)).classes('w-full sm:w-auto bg-slate-400 hover:bg-slate-500 text-white px-4 py-2.5 rounded')
                
                btn_color = 'bg-orange-600 hover:bg-orange-500' if ist_edit else 'bg-green-600 hover:bg-green-500'
                btn_text = t('save_changes') if ist_edit else t('save_in_shelf')
                ui.button(btn_text, on_click=speichern).classes(f'w-full sm:w-auto {btn_color} text-white px-6 py-2.5 rounded shadow text-base font-semibold')

    # =========================================================================
    # REPARIERT & DYNAMISIERT: DIE NEUE KASKADIERENDE SUCHE
    # =========================================================================
    async def isbn_suchen():
        isbn_wert = isbn_input.value.strip().replace("-", "") if isbn_input.value else ""
        if not isbn_wert:
            ui.notify(t('notify_isbn_warn'), type='warning')
            return

        # Cover einer vorherigen Suche verwerfen
        gefundenes_cover['daten'] = None
        cover_box.set_visibility(False)

        # Schon VOR der Online-Suche prüfen, ob das Buch bereits im Regal steht
        vorhandenes = database.hole_buch_durch_isbn(layout.aktiver_user_id(), isbn_wert)
        if vorhandenes:
            duplikat_dialog_zeigen(vorhandenes['id'], vorhandenes['title'])
            return

        ui.notify(t('import_preparing'), type='info')
        
        # 1. Bevorzugte Prioritätenliste des Nutzers aus der DB laden
        user_settings = database.lade_user_settings(layout.aktiver_user_id())
        provider_reihenfolge = user_settings.get('api_priority', 'isbn_de,google_books').split(',')
        
        # 2. Den kaskadierenden Master-Router triggern
        vereinte_daten = await book_api.hole_buch_details_kaskadierend(isbn_wert, provider_reihenfolge)
        
        if vereinte_daten and (vereinte_daten.get('title') or vereinte_daten.get('series_name')):
            # Felder im UI befüllen
            titel_input.value = vereinte_daten.get('title') or t('unknown_title')
            autor_input.value = vereinte_daten.get('author') or t('unknown_author')
            subtitle_input.value = vereinte_daten.get('subtitle', '')
            publisher_input.value = vereinte_daten.get('publisher', '')
            desc_input.value = vereinte_daten.get('description', '')
            seiten_input.value = int(vereinte_daten.get('pages', 0))
            lang_input.value = vereinte_daten.get('language', 'de')
            isbn_10_input.value = vereinte_daten.get('isbn_10', '')
            
            rohes_datum = vereinte_daten.get('published_date', '')
            pub_date_input.value = formatiere_erscheinungsdatum(rohes_datum, translations.hole_sprache())
            
            # Reihen-Logik automatisch mappen (wenn der Provider sie geliefert hat)
            if vereinte_daten.get('is_series'):
                series_checkbox.value = True
                reihenname_input.value = vereinte_daten.get('series_name', '')
                band_input.value = vereinte_daten.get('series_number', 0)
            
            # Cover laden und als Vorschau zeigen
            cover_daten = await asyncio.to_thread(database.lade_cover_bytes, vereinte_daten.get('cover_url') or '')
            if cover_daten:
                gefundenes_cover['daten'] = cover_daten
                cover_vorschau.set_source('data:image/jpeg;base64,' + base64.b64encode(cover_daten).decode())
                cover_box.set_visibility(True)
            elif vereinte_daten.get('cover_url'):
                ui.notify(t('notify_cover_download_failed'), type='warning')
            
            # Erfolg im Logfenster protokollieren!
            ui_log_lang('log_api_success', quelle=vereinte_daten.get('quelle', 'Unknown'), title=vereinte_daten.get('title', ''))
            ui.notify(t('notify_api_success'), type='positive')
        else:
            ui_log_lang('log_api_fail', isbn=isbn_wert)
            ui.notify(t('notify_api_fail'), type='negative')

    if not ist_edit:
        search_btn.on('click', isbn_suchen)

    # Vorlage aus der Wunschliste: Felder vorbelegen, mit ISBN gleich online suchen
    if vorlage and not ist_edit:
        titel_input.value = vorlage['title']
        autor_input.value = vorlage['author'] or ''
        if vorlage['isbn_13']:
            isbn_input.value = vorlage['isbn_13']
            ui.timer(0.1, isbn_suchen, once=True)
import os
import asyncio
from datetime import datetime
from nicegui import ui
import database
import layout
import kacheln
from layout import basis_layout
import translations
from translations import t
import book_api
from logger import ui_log_lang

@ui.page('/authors')
def autoren_uebersicht():
    # REPARIERT: Nutzt jetzt den eindeutigen Key 'authors_title' für den Tab ("Autoren & Schriftsteller")
    with basis_layout('authors_title'):
        ui.label(t('authors_title')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100 mb-2')
        ui.label(t('authors_subtitle')).classes('text-sm text-slate-500 dark:text-slate-400 mb-6')
        
        alle_autoren = database.lade_alle_autoren_aus_db(layout.aktiver_user_id())
        
        if not alle_autoren:
            with ui.card().classes('w-full p-6 text-center bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 border border-slate-200 dark:border-slate-700'):
                ui.icon('people', size='lg').classes('mx-auto mb-2')
                ui.label(t('no_authors_found'))
            return

        # --- SUCHLEISTE ---
        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-6 flex flex-col gap-3'):
            with ui.row().classes('w-full items-center gap-4'):
                suchfeld = ui.input(
                    placeholder=t('search'), 
                    on_change=lambda: autoren_raster_refresh.refresh()
                ).classes('flex-1 px-3 text-slate-800 dark:text-slate-100') \
                 .props('clearable icon=search outlined')

        # --- DYNAMISCHER KACHEL-CONTAINER ---
        @ui.refreshable
        def autoren_raster_refresh():
            suchbegriff = suchfeld.value.strip().lower() if suchfeld.value else ""
            gefilterte_autoren = [a for a in alle_autoren if suchbegriff in a['name'].lower()]
            
            if not gefilterte_autoren:
                kacheln.leer_hinweis(t('no_search_results'))
                return

            with ui.element('div').classes(kacheln.RASTER_KLASSEN):
                for a_id, a_name, a_bio, a_img, a_local_img in gefilterte_autoren:
                    with ui.card().classes('p-4 cursor-pointer hover:shadow-lg transition-shadow duration-200 items-center text-center h-full flex flex-col justify-between '
                                           'bg-[#fff] dark:bg-slate-800 border border-slate-200 dark:border-slate-700') \
                            .on('click', lambda _, current_id=a_id: ui.navigate.to(f'/author/{current_id}')):
                        
                        with ui.element('div').classes('flex flex-col items-center w-full'):
                            if a_local_img:
                                ui.image(a_local_img).classes('w-20 h-20 rounded-full object-cover shadow-sm mb-3')
                            else:
                                with ui.element('div').classes('w-20 h-20 rounded-full bg-slate-300 dark:bg-slate-700 text-slate-600 dark:text-slate-300 flex items-center justify-center text-2xl font-bold mb-3 shadow-inner'):
                                    ui.label(a_name[0] if a_name else '?')
                            
                            ui.label(a_name).classes('font-bold text-sm md:text-base line-clamp-2 leading-snug text-slate-700 dark:text-slate-100')
                        
                        ui.label(t('view_profile')).classes('text-[11px] text-blue-500 dark:text-blue-400 mt-3 uppercase tracking-wider font-semibold block')

        autoren_raster_refresh()


@ui.page('/author/{author_id}')
def autor_detailseite(author_id: int):
    autor_details = database.lade_autor_details(author_id)
    autor_name = autor_details['name'] if autor_details else t('unknown_author')
    
    # REPARIERT: Übergibt dem Layout den echten Autorennamen als Titel. Da dieser Name kein Key 
    # in der translations.py ist, schreibt das Layout ihn stur als Text oben in den Browsertab!
    with basis_layout(autor_name):
        
        ui.button(t('back_to_authors'), icon='arrow_back', on_click=lambda: ui.navigate.to('/authors')) \
            .props('flat dense').classes('text-slate-500 dark:text-slate-400 mb-4')

        autor_name_fuer_buecher = autor_details['name'] if autor_details else ""
        buecher = database.lade_buecher_von_autor(layout.aktiver_user_id(), autor_name_fuer_buecher)
        autoren_isbns = [b['isbn_13'] for b in buecher if b['isbn_13'] and str(b['isbn_13']).strip()]

        def formatiere_lebensdatum(datum_str, sprache):
            if not datum_str:
                return ""
            try:
                dt = datetime.strptime(datum_str.strip()[:10], '%Y-%m-%d')
                if sprache == 'de':
                    return dt.strftime('%d.%m.%Y')
                return dt.strftime('%Y-%m-%d')
            except ValueError:
                return datum_str

        def hole_sortier_datum(b):
            d_str = b['published_date']
            if not d_str:
                return "0000-00-00"
            return str(d_str).strip()
            
        buecher.sort(key=hole_sortier_datum)

        @ui.refreshable
        def profil_kopf_refresh():
            autor = database.lade_autor_details(author_id)
            if not autor:
                ui.label(t('not_found')).classes('text-red-500 font-bold text-lg')
                return
                
            a_id, a_name, a_bio, a_birth, a_death, a_img, a_local_img = autor
            
            with ui.card().classes('w-full p-6 shadow-sm mb-6 border bg-slate-50 dark:bg-slate-800 border-slate-200 dark:border-slate-700 text-slate-700 dark:text-slate-200'):
                with ui.row().classes('w-full items-center gap-6 no-wrap flex-col sm:flex-row'):
                    
                    if a_local_img:
                        ui.image(a_local_img).classes('w-32 h-32 rounded-full object-cover shadow-md')
                    else:
                        with ui.element('div').classes('w-32 h-32 rounded-full bg-slate-300 dark:bg-slate-700 text-slate-600 dark:text-slate-300 flex items-center justify-center text-4xl font-bold shadow-inner flex-shrink-0'):
                            ui.label(a_name[0] if a_name else '?')
                    
                    with ui.element('div').classes('flex-1 text-center sm:text-left'):
                        with ui.row().classes('w-full items-center justify-between sm:justify-start gap-2'):
                            ui.label(a_name).classes('text-3xl font-black text-slate-800 dark:text-slate-100')
                            
                            with ui.row().classes('gap-1 items-center'):
                                async def api_abruf_starten():
                                    ui.notify(t('author_notify_searching').format(name=a_name), type='info')
                                    api_data = await book_api.hole_autoren_metadaten_async(a_name, isbn_liste=autoren_isbns)
                                    
                                    if api_data:
                                        # Im Thread, da hier synchron ein Autorenbild heruntergeladen wird
                                        await asyncio.to_thread(
                                            database.aktualisiere_autor_in_db,
                                            a_id, api_data['bio'], api_data['birth_date'],
                                            api_data['death_date'], api_data['image_url']
                                        )
                                        ui.notify(t('author_notify_updated'), type='positive')
                                        ui_log_lang('log_author_data_saved', author=a_name)
                                        profil_kopf_refresh.refresh()
                                    else:
                                        ui.notify(t('author_notify_not_found'), type='warning')
                                        ui_log_lang('log_author_data_save_error', author=a_name)

                                ui.button(icon='auto_fix_high', on_click=api_abruf_starten) \
                                    .props('round flat dense').classes('text-blue-500 dark:text-blue-400')
                                
                                def manuelles_editieren():
                                    with ui.dialog() as edit_dialog, ui.card().classes('w-full max-w-lg p-6 flex flex-col gap-4 dark:bg-slate-800 dark:text-slate-50'):
                                        ui.label(f'"{a_name}" {t("edit_author_title")}').classes('text-lg font-bold text-slate-700 dark:text-slate-100')
                                        
                                        birth_input = ui.input(label=t('author_birth'), value=a_birth or '').classes('w-full')
                                        death_input = ui.input(label=t('author_death'), value=a_death or '').classes('w-full')
                                        img_input = ui.input(label=t('author_img_url'), value=a_img or '').classes('w-full')
                                        bio_input = ui.textarea(label=t('author_bio'), value=a_bio or '').classes('w-full').props('rows=5')
                                        
                                        async def daten_speichern():
                                            await asyncio.to_thread(
                                                database.aktualisiere_autor_in_db,
                                                a_id,
                                                bio_input.value.strip(), 
                                                birth_input.value.strip(), 
                                                death_input.value.strip(), 
                                                img_input.value.strip() if img_input.value else None
                                            )
                                            ui.notify(t('notify_author_updated'), type='positive')
                                            ui_log_lang('log_author_data_updated', author=a_name)
                                            edit_dialog.close()
                                            profil_kopf_refresh.refresh()

                                        with ui.row().classes('w-full justify-end gap-2 mt-2'):
                                            ui.button(t('cancel'), on_click=edit_dialog.close).classes('text-slate-500 dark:text-slate-400').props('flat')
                                            ui.button(t('save'), on_click=daten_speichern).classes('bg-slate-700 dark:bg-slate-600 text-white px-4')
                                    
                                    edit_dialog.open()

                                ui.button(icon='edit', on_click=manuelles_editieren) \
                                    .props('round flat dense').classes('text-slate-500 dark:text-slate-400')
                        
                        sprache = translations.hole_sprache()
                        f_birth = formatiere_lebensdatum(a_birth, sprache)
                        f_death = formatiere_lebensdatum(a_death, sprache)
                        
                        if f_birth:
                            lebensdaten = f"*{f_birth}"
                            if f_death: lebensdaten += f"  †{f_death}"
                            ui.label(lebensdaten).classes('text-xs text-slate-400 dark:text-slate-500 font-mono mt-1')
                            
                        ui.label(a_bio if a_bio else t('no_bio_available')).classes('text-sm mt-3 italic max-w-2xl block whitespace-pre-line text-slate-600 dark:text-slate-300')

        profil_kopf_refresh()

        # --- BÜCHER DIESES AUTORS ---
        ui.label(t('books_by_author')).classes('text-xl font-bold text-slate-700 dark:text-slate-100 mb-4')
        
        with ui.element('div').classes(kacheln.RASTER_KLASSEN):
            for b in buecher:
                kacheln.buch_kachel(b)

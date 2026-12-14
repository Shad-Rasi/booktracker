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

@ui.page('/series')
def reihen_uebersicht():
    # REPARIERT: Nutzt jetzt den eindeutigen Key 'series_title' für den Tab ("Buchreihen")
    with basis_layout('series_title'):
        ui.label(t('series_title')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100 mb-2')
        ui.label(t('series_subtitle')).classes('text-sm text-slate-500 dark:text-slate-400 mb-6')
        
        alle_buecher = database.lade_buecher_aus_db(layout.aktiver_user_id())
        
        reihen_dict = {}
        for b in alle_buecher:
            b_id = b['id']
            is_series = bool(b['is_series'])
            s_name = b['series_name']
            author = b['author'] or t('unknown_author')
            s_num = b['series_number'] if b['series_number'] is not None else 999
            
            if is_series and s_name and s_name.strip():
                s_name_clean = s_name.strip()
                if s_name_clean not in reihen_dict:
                    reihen_dict[s_name_clean] = {
                        'count': 0, 
                        'author': author,
                        'first_book_id': b_id,
                        'lowest_num': s_num
                    }
                
                reihen_dict[s_name_clean]['count'] += 1
                
                if s_num < reihen_dict[s_name_clean]['lowest_num']:
                    reihen_dict[s_name_clean]['lowest_num'] = s_num
                    reihen_dict[s_name_clean]['first_book_id'] = b_id

        if not reihen_dict:
            with ui.card().classes('w-full p-6 text-center bg-slate-50 dark:bg-slate-800 text-slate-500 dark:text-slate-400 border border-slate-200 dark:border-slate-700'):
                ui.icon('layers', size='lg').classes('mx-auto mb-2')
                ui.label(t('no_series_found'))
            return

        # --- SUCHLEISTE ---
        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-6 flex flex-col gap-3'):
            with ui.row().classes('w-full items-center gap-4'):
                suchfeld = ui.input(
                    placeholder=t('search'), 
                    on_change=lambda: reihen_raster_refresh.refresh()
                ).classes('flex-1 px-3 text-slate-800 dark:text-slate-100') \
                 .props('clearable icon=search outlined')

        # --- DYNAMISCHER KACHEL-CONTAINER ---
        @ui.refreshable
        def reihen_raster_refresh():
            suchbegriff = suchfeld.value.strip().lower() if suchfeld.value else ""
            
            gefilterte_reihen = sorted(
                [(name, data) for name, data in reihen_dict.items() if suchbegriff in name.lower()],
                key=lambda x: x[0].lower()
            )
            
            if not gefilterte_reihen:
                kacheln.leer_hinweis(t('no_search_results'))
                return

            with ui.element('div').classes(kacheln.RASTER_KLASSEN):
                for r_name, r_data in gefilterte_reihen:
                    kacheln.sammel_kachel(r_name, f'/series/{r_name}', r_data['count'],
                                          cover_url=database.hole_cover_url(r_data['first_book_id']),
                                          icon='layers', untertitel=r_data['author'])

        reihen_raster_refresh()


@ui.page('/series/{series_name}')
def reihen_detailseite(series_name: str):
    # REPARIERT: Schreibt den Namen der Reihe starr oben in den Browsertab
    with basis_layout(series_name):
        ui.button(t('back_to_series'), icon='arrow_back', on_click=lambda: ui.navigate.to('/series')) \
            .props('flat dense').classes('text-slate-500 dark:text-slate-400 mb-4')
            
        alle_buecher = database.lade_buecher_aus_db(layout.aktiver_user_id())
        reihen_buecher = []
        
        for b in alle_buecher:
            if bool(b['is_series']) and b['series_name'] and b['series_name'].strip().lower() == series_name.strip().lower():
                reihen_buecher.append(b)

        reihen_buecher.sort(key=lambda x: x['series_number'] if x['series_number'] is not None else 999)

        # --- HEADER ---
        ui.label(series_name).classes('text-3xl font-black mb-1 text-slate-700 dark:text-slate-100')
        
        if reihen_buecher:
            autor_name = reihen_buecher[0]['author'] or t('unknown_author')
            autor_id = database.hole_autoren_id_durch_name(layout.aktiver_user_id(), autor_name)
            
            if autor_id:
                ui.label(autor_name) \
                    .classes('text-base text-slate-500 dark:text-slate-400 italic mb-6 w-fit cursor-pointer hover:text-blue-600 dark:hover:text-blue-400 hover:underline transition-colors') \
                    .on('click', lambda: ui.navigate.to(f'/author/{autor_id}')) \
                    .tooltip(t('view_profile'))
            else:
                ui.label(autor_name).classes('text-base mb-6 text-slate-500 dark:text-slate-400 italic w-fit')
        
        with ui.element('div').classes(kacheln.RASTER_KLASSEN):
            for b in reihen_buecher:
                kacheln.buch_kachel(b, band_nummer=b['series_number'] or '?', zeige_reihe=False)

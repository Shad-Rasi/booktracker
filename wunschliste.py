"""Wunschliste: Bücher, die man haben oder ausleihen möchte.

Eigene Tabelle (wishlist) – Wünsche tauchen nie im Regal oder in der Statistik auf.
Wünsche gehören einer Person. Sichtbar sind die Wünsche des eigenen Haushalts und der
freigegebenen Haushalte (wie die Bücherei). "Gekauft – ins Regal" darf jede Person im
Haushalt des Wunsches, "Entfernen" nur, wem der Wunsch gehört.
Aus einer freigegebenen fremden Bücherei lässt sich ein Buch zum Ausleihen vormerken
(siehe buecherei.py); der Wunsch zeigt dann, wo es steht.
"""
import asyncio
import base64

from nicegui import ui

import book_api
import database
import layout
import scanner
from layout import basis_layout
from logger import ui_log_lang
from translations import t

_KARTE = ('w-full p-3 flex flex-row gap-3 items-start no-wrap bg-[#fff] dark:bg-slate-800 '
          'border border-slate-200 dark:border-slate-700 shadow-sm')


@ui.page('/wishlist')
def wunschliste_seite(von: str = 'ALL'):
    user_id = layout.aktiver_user_id()
    gefundenes_cover = {'daten': None}
    # Filter "Wünsche von": ALL oder eine Nutzer-ID (steht in der URL, wie beim Regal)
    zustand = {'von': von}

    with basis_layout('wishlist'):
        ui.label(t('wishlist')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100')
        ui.label(t('wishlist_subtitle')).classes('text-sm text-slate-500 dark:text-slate-400 mb-4')

        # ------------------------------------------------------------ Wunsch anlegen
        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 '
                               'dark:border-slate-700 mb-6 flex flex-col gap-3'):
            ui.label(t('wishlist_add')).classes('text-sm font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400')
            with ui.row().classes('w-full items-center gap-2 no-wrap'):
                isbn_input = ui.input(label=t('isbn_label')).classes('flex-1 sm:flex-none sm:w-64').props('outlined dense')
                such_knopf = ui.button(icon='search').classes('bg-blue-600 text-white h-[40px]').tooltip(t('search'))
                scanner.scan_knopf(isbn_input, lambda: isbn_suchen())
                cover_vorschau = ui.image().classes('w-10 aspect-[2/3] rounded shadow object-cover')
                cover_vorschau.set_visibility(False)
            with ui.row().classes('w-full gap-2 flex-col sm:flex-row'):
                titel_input = ui.input(label=t('title')).classes('w-full sm:flex-1').props('outlined dense')
                autor_input = ui.input(label=t('author')).classes('w-full sm:flex-1').props('outlined dense')
            notiz_input = ui.input(label=t('wishlist_note')).classes('w-full').props('outlined dense')

            async def isbn_suchen():
                isbn = (isbn_input.value or '').strip().replace('-', '')
                if not isbn:
                    ui.notify(t('notify_isbn_warn'), type='warning')
                    return
                such_knopf.props('loading')
                try:
                    reihenfolge = database.lade_user_settings(user_id).get('api_priority', 'isbn_de,google_books').split(',')
                    daten = await book_api.hole_buch_details_kaskadierend(isbn, reihenfolge)
                    if not daten:
                        ui.notify(t('notify_api_fail'), type='negative')
                        return
                    titel_input.value = daten.get('title') or ''
                    autor_input.value = daten.get('author') or ''
                    gefundenes_cover['daten'] = await asyncio.to_thread(database.lade_cover_bytes, daten.get('cover_url') or '')
                    if gefundenes_cover['daten']:
                        cover_vorschau.set_source('data:image/jpeg;base64,' + base64.b64encode(gefundenes_cover['daten']).decode())
                    cover_vorschau.set_visibility(bool(gefundenes_cover['daten']))
                finally:
                    such_knopf.props(remove='loading')
            such_knopf.on('click', isbn_suchen)

            def hinzufuegen():
                wunsch_id = database.speichere_wunsch(user_id, titel_input.value, autor_input.value, isbn_input.value,
                                                      notiz_input.value, cover_bytes=gefundenes_cover['daten'])
                if wunsch_id is None:
                    ui.notify(t('title_missing'), type='warning')
                    return
                ui_log_lang(f"[Wunschliste] Wunsch hinzugefügt: {titel_input.value}")
                for feld in (isbn_input, titel_input, autor_input, notiz_input):
                    feld.value = ''
                gefundenes_cover['daten'] = None
                cover_vorschau.set_visibility(False)
                ui.notify(t('wishlist_added'), type='positive')
                liste.refresh()

            with ui.row().classes('w-full justify-end'):
                ui.button(t('wishlist_add_button'), icon='favorite_border', on_click=hinzufuegen) \
                    .classes('bg-pink-600 text-white')

        # ------------------------------------------------------------ Liste
        @ui.refreshable
        def liste():
            alle = database.lade_sichtbare_wuensche(user_id)

            # Auswahl: Alle, ich, dann jede weitere Person mit Wünschen (Haushalt dahinter, wenn fremd)
            personen = {'ALL': t('wishlist_from_all'), str(user_id): t('wishlist_from_me')}
            for w in alle:
                if w['owner_id'] != user_id and str(w['owner_id']) not in personen:
                    personen[str(w['owner_id'])] = w['owner_name'] if w['eigener_haushalt'] \
                        else f"{w['owner_name']} ({w['owner_household']})"
            if zustand['von'] not in personen:
                zustand['von'] = 'ALL'

            def filter_wechseln(e):
                zustand['von'] = e.value
                ui.navigate.history.replace('/wishlist' + ('' if e.value == 'ALL' else f'?von={e.value}'))
                liste.refresh()

            ui.select(options=personen, value=zustand['von'], label=t('wishlist_from'), on_change=filter_wechseln) \
                .classes('w-full sm:w-72 mb-3').props('outlined dense options-dense')

            wuensche = alle if zustand['von'] == 'ALL' else [w for w in alle if str(w['owner_id']) == zustand['von']]
            if not wuensche:
                with ui.card().classes('w-full p-8 text-center bg-slate-50 dark:bg-slate-900 border border-dashed '
                                       'border-slate-200 dark:border-slate-700'):
                    ui.label(t('wishlist_empty')).classes('text-slate-500 dark:text-slate-400 text-lg')
                return
            with ui.element('div').classes('w-full grid grid-cols-1 md:grid-cols-2 gap-3'):
                for w in wuensche:
                    wunsch_karte(w)

        def wunsch_karte(w):
            with ui.card().classes(_KARTE):
                cover = database.wunsch_cover_url(w)
                with ui.element('div').classes('w-16 aspect-[2/3] shrink-0 rounded overflow-hidden bg-slate-200 '
                                               'dark:bg-slate-900 flex items-center justify-center'):
                    if cover:
                        ui.image(cover).classes('w-full h-full object-cover')
                    else:
                        ui.icon('favorite_border', size='md').classes('text-pink-400')
                with ui.column().classes('flex-1 min-w-0 gap-0.5'):
                    ui.label(w['title']).classes('font-bold text-slate-800 dark:text-slate-100 leading-tight line-clamp-2')
                    ui.label(w['author'] or t('unknown_author')).classes('text-sm text-slate-500 dark:text-slate-300 line-clamp-1')
                    eigener = w['owner_id'] == user_id
                    if not eigener:
                        wer = w['owner_name'] if w['eigener_haushalt'] else f"{w['owner_name']} ({w['owner_household']})"
                        with ui.row().classes('items-center gap-1'):
                            ui.icon('favorite', size='xs').classes('text-pink-500')
                            ui.label(wer).classes('text-xs font-medium text-pink-600 dark:text-pink-400')
                    if w['im_regal_id']:
                        # Gleiches Buch steht bei uns: im eigenen Haushalt schon vorhanden, sonst verleihbar
                        hinweis = t('wishlist_in_shelf') if w['eigener_haushalt'] else t('wishlist_we_have_it')
                        ui.link(hinweis, f"/book/{w['im_regal_id']}") \
                            .classes('text-xs text-amber-600 dark:text-amber-400 font-medium no-underline')
                    if w['bei_haushalt']:
                        ui.link(t('wishlist_borrow_from').format(name=w['bei_haushalt']),
                                f"/buecherei/{w['bei_haushalt_id']}") \
                            .classes('text-xs text-emerald-600 dark:text-emerald-400 font-medium no-underline')
                    if w['note']:
                        ui.label(w['note']).classes('text-xs italic text-slate-500 dark:text-slate-400 line-clamp-2')
                    with ui.row().classes('gap-1 mt-1'):
                        # Ins (gemeinsame) Regal: jede Person im Haushalt des Wunsches
                        if w['eigener_haushalt']:
                            ui.button(t('wishlist_bought'), icon='add_shopping_cart',
                                      on_click=lambda w=w: ui.navigate.to(f"/add?wunsch={w['id']}")) \
                                .props('flat dense size=sm no-caps').classes('text-green-600 dark:text-green-400')

                        if eigener:
                            def entfernen(w=w):
                                database.loesche_wunsch(user_id, w['id'])
                                ui_log_lang(f"[Wunschliste] Wunsch entfernt: {w['title']}")
                                liste.refresh()
                            ui.button(t('wishlist_remove'), icon='delete_outline', on_click=entfernen) \
                                .props('flat dense size=sm no-caps').classes('text-red-500')

        liste()

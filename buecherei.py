"""Fremde Büchereien ansehen: Bücher eines Haushalts, der sie freigegeben hat.

Nur ansehen – keine Bearbeitung, keine Lese-Einträge. Gezeigt werden ausschließlich
Buchdaten; Lesestatus, Bewertungen und Standorte der Bewohner bleiben privat.
"""
from nicegui import ui

import database
import features
import kacheln
import layout
from layout import basis_layout
from translations import t

BLOCK = 48  # Kacheln je "Mehr anzeigen"


def buch_info_dialog(buch):
    """Info-Fenster zu einem Buch aus einer fremden Bücherei."""
    cover_url = database.hole_cover_url(buch['id'])
    with ui.dialog() as dialog, ui.card().classes(
            'w-full max-w-lg p-5 gap-3 bg-[#fff] text-slate-700 dark:bg-slate-800 dark:text-slate-100'):
        with ui.row().classes('w-full gap-4 no-wrap items-start'):
            if cover_url != '/covers/placeholder.jpg':
                ui.image(cover_url).classes('w-24 aspect-[2/3] rounded shadow object-cover shrink-0')
            with ui.column().classes('gap-1 min-w-0'):
                ui.label(buch['title']).classes('text-lg font-bold leading-tight')
                if buch['subtitle']:
                    ui.label(buch['subtitle']).classes('text-sm text-slate-500 dark:text-slate-400')
                ui.label(buch['author'] or t('unknown_author')).classes('text-sm')
                reihe = kacheln.reihen_text(buch)
                if reihe:
                    ui.label(reihe).classes('text-xs text-blue-600 dark:text-blue-400 font-medium')
                details = [t(buch['format'] or 'PHYSICAL')]
                if buch['pages']:
                    details.append(f"{buch['pages']} {t('pages')}")
                if buch['publisher']:
                    details.append(buch['publisher'])
                if buch['published_date']:
                    details.append(str(buch['published_date'])[:4])
                ui.label(' · '.join(details)).classes('text-xs text-slate-500 dark:text-slate-400')
                if buch['ownership'] == 'LENT':
                    ui.badge(t('LENT'), color='orange').classes('text-[10px] mt-1')
        if buch['description']:
            ui.label(buch['description']).classes(
                'text-sm whitespace-pre-line max-h-60 overflow-y-auto text-slate-600 dark:text-slate-300')
        with ui.row().classes('w-full justify-end gap-2'):
            ui.button(t('close'), on_click=dialog.close).props('flat').classes('text-slate-500')
            # Ausleihen vormerken – nur wenn die Wunschliste eingeschaltet ist
            user_id = layout.aktiver_user_id()
            if features.ist_aktiv('wishlist', user_id):
                def vormerken():
                    ergebnis, _ = database.wunsch_aus_buecherei(user_id, buch['id'])
                    if ergebnis == 'ok':
                        ui.notify(t('wishlist_borrow_added'), type='positive')
                    elif ergebnis == 'schon_da':
                        ui.notify(t('wishlist_borrow_exists'), type='info')
                    else:
                        ui.notify(t('library_not_shared'), type='warning')
                    dialog.close()
                ui.button(t('wishlist_borrow'), icon='favorite_border', on_click=vormerken).classes('bg-pink-600 text-white')
    dialog.open()


@ui.page('/buecherei/{household_id}')
def fremde_buecherei(household_id: int):
    ergebnis = database.lade_fremde_buecherei(layout.aktiver_user_id(), household_id)

    with basis_layout('other_libraries'):
        if ergebnis is None:
            ui.label(t('library_not_shared')).classes('text-xl text-slate-500 font-bold')
            ui.button(t('back_to_shelf'), on_click=lambda: ui.navigate.to('/')).classes('mt-4 bg-slate-600 text-white')
            return

        name, buecher = ergebnis
        zustand = {'gefiltert': buecher, 'angezeigt': 0}

        with ui.row().classes('w-full justify-between items-center mb-1'):
            with ui.row().classes('items-center gap-2'):
                ui.icon('home', size='md').classes('text-slate-500 dark:text-slate-400')
                ui.label(t('library_of').format(name=name)).classes('text-2xl font-bold text-slate-700 dark:text-slate-100')
            ui.button(t('back_to_shelf'), icon='arrow_back', on_click=lambda: ui.navigate.to('/')) \
                .props('flat').classes('text-slate-600 dark:text-slate-300')
        ui.label(t('library_readonly_hint')).classes('text-sm text-slate-500 dark:text-slate-400 mb-4')

        def filtern():
            such = (suchfeld.value or '').lower().strip()
            zustand['gefiltert'] = [
                b for b in buecher
                if not such or any(such in (wert or '').lower() for wert in
                                   (b['title'], b['subtitle'], b['author'], b['series_name'], b['isbn_13']))
            ]
            raster.clear()
            zustand['angezeigt'] = 0
            mehr_anzeigen()

        def mehr_anzeigen():
            naechste = zustand['gefiltert'][zustand['angezeigt']:zustand['angezeigt'] + BLOCK]
            with raster:
                if not zustand['gefiltert']:
                    kacheln.leer_hinweis(t('library_empty'))
                for b in naechste:
                    kacheln.buch_kachel(b, bei_klick=buch_info_dialog, zeige_status=False)
            zustand['angezeigt'] += len(naechste)
            mehr_knopf.set_visibility(zustand['angezeigt'] < len(zustand['gefiltert']))

        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-4'):
            suchfeld = ui.input(placeholder=t('search')).classes('w-full px-1') \
                .props('clearable icon=search outlined debounce=200').on_value_change(filtern)

        raster = ui.element('div').classes(kacheln.RASTER_KLASSEN)
        with ui.row().classes('w-full justify-center mt-6 mb-4'):
            mehr_knopf = ui.button(t('show_more'), on_click=mehr_anzeigen).props('outline').classes('text-slate-600')
        mehr_anzeigen()

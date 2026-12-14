"""Gemeinsame Kacheln für Regal, Reihen, Genres und Autoren.

Früher war die Buchkachel viermal leicht abgewandelt kopiert. Hier gibt es sie einmal;
Farben für den Dark Mode stehen als Tailwind-Klassen `dark:` direkt dran, dadurch
wechseln die Kacheln sofort mit, wenn der Modus umgeschaltet wird.
"""
from nicegui import ui

import database
from translations import t

# Gleiches Raster auf allen Seiten
RASTER_KLASSEN = 'w-full grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4 sm:gap-6'

STATUS_ICON = {'READING': 'menu_book', 'READ': 'check_circle', 'ABANDONED': 'pause_circle', 'UNREAD': 'bookmark_border'}
STATUS_FARBE = {'READING': 'text-amber-500', 'READ': 'text-green-500', 'ABANDONED': 'text-slate-500', 'UNREAD': 'text-slate-400'}
STATUS_TEXT_KEY = {'READING': 'reading', 'READ': 'read', 'ABANDONED': 'abandoned', 'UNREAD': 'unread'}

# Achtung: NICHT 'bg-white' verwenden. Quasar hat eine gleichnamige Klasse mit !important,
# die jedes 'dark:bg-…' überstimmt (weiße Kacheln im Dark Mode). 'bg-[#fff]' ist gleichwertig.
_KARTE = ('w-full h-auto p-0 overflow-hidden cursor-pointer flex flex-col relative '
          'bg-[#fff] dark:bg-slate-800 border border-slate-200 dark:border-slate-700 '
          'hover:shadow-lg transition-shadow duration-200')
_COVER_FLAECHE = ('relative w-full aspect-[2/3] bg-slate-200 dark:bg-slate-900 flex items-center '
                  'justify-center overflow-hidden')
_PLATZHALTER = '/covers/placeholder.jpg'


def _wert(buch, schluessel, standard=None):
    """Liest aus dict oder sqlite3.Row; fehlende Spalten ergeben den Standardwert."""
    try:
        wert = buch[schluessel]
    except (KeyError, IndexError):
        return standard
    return standard if wert is None else wert


def anzeige_titel(titel):
    """Ein Zusatz in Klammern am Ende (z.B. "(Band 2)") wird in der Kachel ausgeblendet."""
    titel = titel or ''
    return titel.split(' (')[0] if ' (' in titel and titel.endswith(')') else titel


def reihen_text(buch):
    if _wert(buch, 'is_series') and _wert(buch, 'series_name'):
        return f"{buch['series_name']} - {t('series_num')} {_wert(buch, 'series_number', '?')}"
    return None


def buch_kachel(buch, cover_url=None, band_nummer=None, zeige_reihe=True, bei_klick=None, zeige_status=True):
    """Eine Buchkachel. `buch` ist ein dict oder eine Datenbankzeile mit mindestens
    id, title, author, status, rating, ownership (Reihen-Spalten optional).

    cover_url: schon bekannte Cover-Adresse (Regal), sonst wird sie nachgeschlagen.
    band_nummer: zeigt "#n" oben links (Reihen-Seite).
    zeige_reihe: Reihenzeile unten (auf der Reihen-Seite überflüssig).
    bei_klick: statt zur Detailseite zu wechseln (z.B. Info-Fenster in fremden Büchereien).
    zeige_status: Lesestatus und Bewertung anzeigen (in fremden Büchereien privat).
    """
    b_id = buch['id']
    status = _wert(buch, 'status', 'UNREAD')
    bewertung = _wert(buch, 'rating', 0)
    weggegeben = _wert(buch, 'ownership', 'OWNED') == 'GIVEN_AWAY'
    if cover_url is None:
        cover_url = database.hole_cover_url(b_id)
    if cover_url == _PLATZHALTER:
        cover_url = None

    karte = ui.card().classes(_KARTE).on(
        'click', (lambda _: bei_klick(buch)) if bei_klick else (lambda _: ui.navigate.to(f'/book/{b_id}')))
    if weggegeben:
        karte.style('border: 1px dashed #ef4444;')
    with karte:
        with ui.element('div').classes(_COVER_FLAECHE):
            if cover_url:
                ui.image(cover_url).classes('w-full h-full object-cover transition-all'
                                            + (' opacity-40 grayscale' if weggegeben else ''))
            else:
                ui.icon('book', size='lg').classes('text-slate-400 dark:text-slate-500')

            if band_nummer is not None:
                ui.label(f"#{band_nummer}").classes(
                    'absolute top-2 left-2 bg-blue-600 text-white text-[9px] font-bold px-1.5 py-0.5 rounded shadow')

            if zeige_status:
                with ui.row().classes('absolute top-2 right-2 items-center gap-0.5 bg-white/90 dark:bg-slate-900/90 '
                                      'backdrop-blur-sm px-1.5 py-0.5 rounded shadow-sm'):
                    ui.icon(STATUS_ICON.get(status, 'bookmark_border')).classes(f'text-[10px] {STATUS_FARBE.get(status, "text-slate-400")}')
                    ui.label(t(STATUS_TEXT_KEY.get(status, 'unread'))).classes(
                        'text-[8px] font-bold text-slate-700 dark:text-slate-200 uppercase tracking-wider')

            if zeige_status and bewertung > 0:
                with ui.row().classes('absolute bottom-1.5 right-1.5 items-center gap-px bg-slate-900/70 '
                                      'backdrop-blur-sm px-1 py-0.5 rounded shadow-sm text-amber-400'):
                    for stern in range(1, 6):
                        ui.icon('star' if stern <= bewertung else 'star_border', size='11px')

        with ui.element('div').classes('w-full h-[106px] p-2 flex flex-col justify-between '
                                       'border-t border-slate-100 dark:border-slate-700'):
            with ui.element('div').classes('flex flex-col gap-0.5'):
                ui.label(anzeige_titel(buch['title'])).classes(
                    'text-xs font-bold line-clamp-2 text-slate-800 dark:text-slate-100 leading-tight')
                ui.label(_wert(buch, 'author') or t('unknown_author')).classes(
                    'text-[11px] text-slate-500 dark:text-slate-300 line-clamp-1')
            with ui.element('div').classes('w-full pt-1 border-t border-slate-100 dark:border-slate-700 '
                                           'flex flex-col justify-end min-h-[32px]'):
                reihe = reihen_text(buch) if zeige_reihe else None
                if reihe:
                    ui.label(reihe).classes('text-blue-600 dark:text-blue-400 font-medium line-clamp-1 text-[10px]')
                if weggegeben:
                    ui.label(t('ownership_given_away')).classes(
                        'text-[9px] text-red-500 dark:text-red-400 font-bold tracking-wide uppercase mt-0.5')
    return karte


def sammel_kachel(name, ziel_url, anzahl, cover_url=None, icon='layers', untertitel=None):
    """Kachel für eine Sammlung von Büchern (Reihe, Genre): Cover, Name, Anzahl."""
    if cover_url == _PLATZHALTER:
        cover_url = None
    with ui.card().classes(_KARTE).on('click', lambda _: ui.navigate.to(ziel_url)):
        with ui.element('div').classes(_COVER_FLAECHE):
            if cover_url:
                ui.image(cover_url).classes('w-full h-full object-cover')
            else:
                ui.icon(icon, size='lg').classes('text-slate-400 dark:text-slate-500')
            ui.label(f"{anzahl} {t('book') if anzahl == 1 else t('books_count')}").classes(
                'absolute top-2 right-2 bg-blue-600 text-white text-[9px] font-bold px-1.5 py-0.5 rounded shadow')
        with ui.element('div').classes('w-full p-2 flex flex-col gap-0.5 border-t border-slate-100 dark:border-slate-700'):
            ui.label(name).classes('text-xs md:text-sm font-bold line-clamp-2 text-slate-800 dark:text-slate-100 leading-tight')
            if untertitel:
                ui.label(untertitel).classes('text-[11px] italic text-slate-500 dark:text-slate-300 line-clamp-1')


def leer_hinweis(text):
    """Einheitlicher Hinweis, wenn eine Liste leer ist."""
    with ui.card().classes('w-full p-8 text-center col-span-full bg-slate-50 dark:bg-slate-900 '
                           'border border-dashed border-slate-200 dark:border-slate-700'):
        ui.label(text).classes('text-slate-500 dark:text-slate-400 text-lg')

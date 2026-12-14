import os
import math
import secrets
from urllib.parse import urlencode
from nicegui import app, ui
from starlette.staticfiles import StaticFiles

# 1. Ordner freigeben
COVER_DIR = os.path.join('data', 'covers')
os.makedirs(COVER_DIR, exist_ok=True)
AUTHOR_DIR = os.path.join('data', 'authors')
os.makedirs(AUTHOR_DIR, exist_ok=True)

app.add_static_files('/covers', COVER_DIR, follow_symlink=True)
app.add_static_files('/authors', AUTHOR_DIR, follow_symlink=True)
app.add_static_files('/static', 'static')
ui.add_head_html('<link rel="icon" type="image/png" href="/static/favicon.png">', shared=True)
ui.add_head_html('<link rel="manifest" href="/static/manifest.json">', shared=True)

ui.add_head_html('<link rel="apple-touch-icon" href="/static/app-icon.png">', shared=True)
ui.add_head_html('<meta name="apple-mobile-web-app-capable" content="yes">', shared=True)
ui.add_head_html('<meta name="apple-mobile-web-app-status-bar-style" content="default">', shared=True)

# =========================================================================
# SCROLL-POSITION PRO TAB MERKEN (für ALLE Seiten)
# =========================================================================
# Läuft komplett im Browser: Beim Verlassen einer Seite wird die Scroll-Position im
# sessionStorage (= pro Browser-Tab) gespeichert. Beim Zurückkehren über "Zurück" bzw.
# beim Neuladen wird sie wiederhergestellt – nicht aber, wenn die Seite über die
# Navigation frisch geöffnet wird. Der Server merkt sich dafür nichts mehr.
ui.add_head_html('''
<script>
(function () {
    if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
    function schluessel() { return 'bt-scroll:' + location.pathname + location.search; }
    window.addEventListener('pagehide', function () {
        try { sessionStorage.setItem(schluessel(), String(Math.round(window.scrollY))); } catch (e) {}
    });
    var nav = performance.getEntriesByType('navigation')[0];
    if (!nav || (nav.type !== 'back_forward' && nav.type !== 'reload')) return;
    var ziel = parseInt(sessionStorage.getItem(schluessel()) || '0', 10);
    if (!ziel) return;
    window.addEventListener('load', function () {
        var start = Date.now();
        (function versuch() {
            var genugInhalt = document.documentElement.scrollHeight - window.innerHeight >= ziel;
            if (genugInhalt || Date.now() - start > 1500) { window.scrollTo(0, ziel); return; }
            requestAnimationFrame(versuch);
        })();
    });
})();
</script>
''', shared=True)


for route in app.routes:
    if route.path in ['/covers', '/authors'] and isinstance(route.app, StaticFiles):
        route.app.headers = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}

import database
database.init_db()

import book
import add_book
import layout
from layout import basis_layout
import translations
from translations import t
import statistics
import authors
import reading_calendar
import settings
import series
import genres

BUECHER_PRO_SEITE = 24

# Standardwerte der Regal-Filter. Die Schlüssel sind gleichzeitig die URL-Parameter,
# z.B. /?status=READ&sort=rating_desc&seite=2
STANDARD_FILTER = {
    'q': '',
    'status': 'ALL',
    'fmt': 'ALL',
    'besitz': 'ALL',
    'ort': 'ALL',
    'genre': 'ALL',
    'sort': 'title_asc',
}
ERLAUBTE_STATUS = {'ALL', 'UNREAD', 'READING', 'READ', 'ABANDONED'}
STATUS_ICON = {'READING': 'menu_book', 'READ': 'check_circle', 'ABANDONED': 'pause_circle', 'UNREAD': 'bookmark_border'}
STATUS_FARBE = {'READING': 'text-amber-500', 'READ': 'text-green-500', 'ABANDONED': 'text-slate-500', 'UNREAD': 'text-slate-400'}
ERLAUBTE_FORMATE = {'ALL', 'PHYSICAL', 'AUDIOBOOK', 'EBOOK'}
ERLAUBTER_BESITZ = {'ALL', 'OWNED', 'BORROWED', 'LENT', 'GIVEN_AWAY'}
ERLAUBTE_SORTIERUNG = {'title_asc', 'author_asc', 'pages_desc', 'pages_asc', 'rating_desc'}


def sortiere_buecher_logik(buecher_liste, kriterium):
    if not buecher_liste: return []
    if kriterium == 'title_asc': return sorted(buecher_liste, key=lambda b: (b['title'] or "").lower())
    if kriterium == 'author_asc': return sorted(buecher_liste, key=lambda b: (b['author'] or "").lower())
    if kriterium == 'pages_desc': return sorted(buecher_liste, key=lambda b: b['pages'] or 0, reverse=True)
    if kriterium == 'pages_asc': return sorted(buecher_liste, key=lambda b: b['pages'] or 0)
    if kriterium == 'rating_desc': return sorted(buecher_liste, key=lambda b: b['rating'] or 0, reverse=True)
    return buecher_liste


def formatierte_daten_holen():
    rows = database.lade_buecher_aus_db(layout.aktiver_user_id())
    status_text_mapping = {'READING': t('reading'), 'READ': t('read'), 'UNREAD': t('unread'), 'ABANDONED': t('abandoned')}
    existierende_covers = set(os.listdir(COVER_DIR))
    genres_je_buch = database.lade_genres_aller_buecher(layout.aktiver_user_id())  # 1 Abfrage statt 1 pro Buch

    ergebnis = []
    for r in rows:
        b_id = r['id']
        cover_datei = f"{b_id}.jpg"
        cover_url = f"/covers/{cover_datei}" if cover_datei in existierende_covers else None
        genres_des_buches = genres_je_buch.get(b_id, [])

        ergebnis.append({
            'id': b_id,
            'title': r['title'],
            'author': r['author'] if r['author'] else t('unknown_author'),
            'isbn_13': r['isbn_13'],
            'pages': r['pages'],
            'status': r['status'] or 'UNREAD',
            'status_icon': STATUS_ICON.get(r['status'] or 'UNREAD', 'bookmark_border'),
            'status_color': STATUS_FARBE.get(r['status'] or 'UNREAD', 'text-slate-400'),
            'status_text': status_text_mapping.get(r['status'] or 'UNREAD', t('unread')),
            'rating': r['rating'] or 0,
            'special': bool(r['special']),
            'reihen_anzeige': f"{r['series_name']} - {t('series_num')} {r['series_number']}" if r['is_series'] and r['series_name'] else None,
            'subtitle': r['subtitle'],
            'format': r['format'] or 'PHYSICAL',
            'ownership': r['ownership'] or 'OWNED',
            'location_id': r['location_id'],
            'location_name': r['location_name'] or None,
            'genres': genres_des_buches,
            'cover_url': cover_url
        })
    return ergebnis


class RegalSeite:
    """Zustand und UI-Referenzen EINER Regal-Seite (ein Objekt pro Seitenaufruf).

    Früher lagen diese Werte in Modul-Variablen (und in memory.py) und wurden dadurch
    zwischen allen verbundenen Browsern geteilt: Ein Filter in Tab A wurde im Raster
    von Tab B neu gezeichnet. Jetzt hat jeder Aufruf sein eigenes Objekt, und der
    Filterstand steht in der URL – dadurch stellt "Zurück" ihn automatisch wieder her.
    """

    def __init__(self, filter_werte, seite):
        self.filter = dict(filter_werte)
        self.seite = seite
        self.alle_buecher = formatierte_daten_holen()
        self.gefilterte_buecher = []
        self.view_mode = database.lade_user_settings(layout.aktiver_user_id())['view_mode']
        self._zuruecksetzen_laeuft = False

        # UI-Elemente, werden in hauptseite() gesetzt
        self.suchfeld = None
        self.status_filter = None
        self.format_filter = None
        self.ownership_filter = None
        self.location_filter = None
        self.genre_filter = None
        self.sort_filter = None
        self.btn_reset = None
        self.kachel_container = None
        self.paginierungs_container = None

    # ---------------------------------------------------------------- Zustand
    def ist_ein_filter_aktiv(self):
        """Prüft, ob aktuell irgendein Filter oder eine Suche aktiv ist (Sortierung zählt nicht)."""
        return any(self.filter[k] != STANDARD_FILTER[k] for k in STANDARD_FILTER if k != 'sort')

    def _filter_aus_widgets_lesen(self):
        self.filter = {
            'q': self.suchfeld.value or '',
            'status': self.status_filter.value,
            'fmt': self.format_filter.value,
            'besitz': self.ownership_filter.value,
            'ort': self.location_filter.value,
            'genre': self.genre_filter.value,
            'sort': self.sort_filter.value,
        }

    def seiten_anzahl(self):
        return max(1, math.ceil(len(self.gefilterte_buecher) / BUECHER_PRO_SEITE))

    def url_aktualisieren(self):
        """Schreibt den aktuellen Filterstand in die Adresszeile (ohne neuen History-Eintrag)."""
        params = {k: v for k, v in self.filter.items() if v not in (None, '') and v != STANDARD_FILTER[k]}
        if self.seite > 1 and self.view_mode != 'INFINITE':
            params['seite'] = self.seite
        ui.navigate.history.replace('/' + ('?' + urlencode(params) if params else ''))

    # ---------------------------------------------------------------- Aktionen
    def filter_anwenden(self, seite_zuruecksetzen=True, url_schreiben=True):
        if self._zuruecksetzen_laeuft or self.suchfeld is None:
            return
        self._filter_aus_widgets_lesen()
        if seite_zuruecksetzen:
            self.seite = 1

        suchtext = self.filter['q'].lower().strip()
        f = self.filter
        gefiltert = []
        for b in self.alle_buecher:
            if suchtext and (suchtext not in b['title'].lower() and
                             suchtext not in (b['subtitle'] or '').lower() and
                             suchtext not in b['author'].lower() and
                             suchtext not in (b['reihen_anzeige'] or '').lower() and
                             suchtext not in (b['isbn_13'] or '').lower()):
                continue
            if f['status'] != 'ALL' and b['status'] != f['status']:
                continue
            if f['fmt'] != 'ALL' and b['format'] != f['fmt']:
                continue
            if f['besitz'] != 'ALL' and b['ownership'] != f['besitz']:
                continue
            if f['ort'] != 'ALL' and b['location_id'] != f['ort']:
                continue
            if f['genre'] != 'ALL' and f['genre'] not in b['genres']:
                continue
            gefiltert.append(b)

        self.gefilterte_buecher = sortiere_buecher_logik(gefiltert, f['sort'])
        self.seite = max(1, min(self.seite, self.seiten_anzahl()))
        self.kacheln_rendern()
        self.paginierung_rendern()
        if url_schreiben:
            self.url_aktualisieren()
        if self.btn_reset:
            self.btn_reset.set_visibility(self.ist_ein_filter_aktiv())

    def alle_filter_zuruecksetzen(self):
        # Während des Zurücksetzens löst jedes Widget ein on_change aus – erst am Ende einmal filtern
        self._zuruecksetzen_laeuft = True
        try:
            self.suchfeld.value = ''
            self.status_filter.value = 'ALL'
            self.format_filter.value = 'ALL'
            self.ownership_filter.value = 'ALL'
            self.location_filter.value = 'ALL'
            self.genre_filter.value = 'ALL'
            self.sort_filter.value = 'title_asc'
        finally:
            self._zuruecksetzen_laeuft = False
        self.filter_anwenden()

    def seite_wechseln(self, neue_seite):
        self.seite = neue_seite
        self.kacheln_rendern()
        self.paginierung_rendern()
        self.url_aktualisieren()
        ui.run_javascript('window.scrollTo({top: 0, behavior: "smooth"});')

    # ---------------------------------------------------------------- Rendern
    def kacheln_rendern(self):
        if self.kachel_container is None: return

        if self.view_mode == 'INFINITE':
            buecher_anzeige = self.gefilterte_buecher
        else:
            start_index = (self.seite - 1) * BUECHER_PRO_SEITE
            end_index = start_index + BUECHER_PRO_SEITE
            buecher_anzeige = self.gefilterte_buecher[start_index:end_index]

        self.kachel_container.clear()
        with self.kachel_container:
            if not buecher_anzeige:
                with ui.card().classes('w-full p-8 text-center bg-slate-50 dark:bg-slate-900 col-span-full border border-dashed border-slate-200 dark:border-slate-700'):
                    ui.label(t('empty_shelf')).classes('text-slate-500 text-lg')
                return

            for buch in buecher_anzeige:
                card_style = 'border: 1px dashed #ef4444;' if buch['ownership'] == 'GIVEN_AWAY' else ''
                cover_classes = 'w-full h-full object-cover opacity-40 grayscale transition-all' if buch['ownership'] == 'GIVEN_AWAY' else 'w-full h-full object-cover transition-all'

                # Filter, Seite und Scroll-Position stehen in URL bzw. Browser – einfach navigieren genügt
                with ui.card().classes('w-full h-auto p-0 overflow-hidden hover:shadow-lg transition-shadow duration-200 cursor-pointer flex flex-col relative').style(card_style) \
                        .on('click', lambda _, b_id=buch['id']: ui.navigate.to(f'/book/{b_id}')):
                    with ui.element('div').classes('relative w-full aspect-[2/3] bg-slate-200 dark:bg-slate-800 flex items-center justify-center overflow-hidden border-b border-slate-100 dark:border-slate-700'):
                        # REPARIERT: Nur rendern, wenn ein echtes Cover existiert
                        if buch['cover_url']:
                            ui.image(buch['cover_url']).classes(cover_classes)
                        else:
                            # Schickes Icon im exakt gleichen Raster, wenn kein Bild da ist
                            ui.icon('book', size='lg').classes('text-slate-400 dark:text-slate-500')

                        with ui.row().classes('absolute top-2 right-2 items-center gap-0.5 bg-white/90 backdrop-blur-sm px-1.5 py-0.5 rounded shadow-sm'):
                            ui.icon(buch['status_icon']).classes(f'text-[10px] {buch["status_color"]}')
                            ui.label(buch['status_text']).classes('text-[8px] font-bold text-slate-700 uppercase tracking-wider')

                        if buch['rating'] > 0:
                            with ui.row().classes('absolute bottom-1.5 right-1.5 items-center gap-px bg-slate-900/70 backdrop-blur-sm px-1 py-0.5 rounded shadow-sm text-amber-400'):
                                for star_idx in range(1, 6):
                                    ui.icon('star' if star_idx <= buch['rating'] else 'star_border', size='11px')

                    with ui.element('div').classes('w-full h-[106px] p-2 flex flex-col justify-between border-t border-slate-100 dark:border-slate-700'):
                        with ui.element('div').classes('flex flex-col gap-0.5'):
                            anzeige_titel = buch['title'].split(' (')[0] if ' (' in buch['title'] and buch['title'].endswith(')') else buch['title']
                            ui.label(anzeige_titel).classes('text-xs font-bold line-clamp-2 text-slate-800 dark:text-slate-100 leading-tight')
                            ui.label(buch['author']).classes('text-[11px] text-slate-500 dark:text-slate-300 line-clamp-1')
                        with ui.element('div').classes('w-full pt-1 border-t border-slate-100 dark:border-slate-700 flex flex-col justify-end min-h-[32px]'):
                            if buch['reihen_anzeige']:
                                ui.label(f" {buch['reihen_anzeige']}").classes('text-blue-600 dark:text-blue-400 font-medium line-clamp-1 text-[10px]')
                            if buch['ownership'] == 'GIVEN_AWAY':
                                ui.label(t('ownership_given_away')).classes('text-[9px] text-red-500 dark:text-red-400 font-bold tracking-wide uppercase mt-0.5')

    def paginierung_rendern(self):
        if self.paginierungs_container is None: return
        self.paginierungs_container.clear()
        if self.view_mode == 'INFINITE': return

        seiten_anzahl = self.seiten_anzahl()
        if seiten_anzahl <= 1: return

        with self.paginierungs_container:
            ui.button(icon='chevron_left', on_click=lambda: self.seite_wechseln(self.seite - 1)).props('flat dense').set_visibility(self.seite > 1)
            for i in range(1, seiten_anzahl + 1):
                ist_aktiv = (i == self.seite)
                ui.button(str(i), on_click=lambda idx=i: self.seite_wechseln(idx)).props('outline' if not ist_aktiv else 'flat').classes('px-3 py-1 font-bold text-xs rounded' + (' bg-slate-700 text-white dark:bg-slate-600' if ist_aktiv else ' text-slate-700 dark:text-slate-300'))
            ui.button(icon='chevron_right', on_click=lambda: self.seite_wechseln(self.seite + 1)).props('flat dense').set_visibility(self.seite < seiten_anzahl)


def _seite_aus_url(wert):
    try:
        return max(1, int(wert))
    except (TypeError, ValueError):
        return 1


@ui.page('/')
def hauptseite(q: str = '', status: str = 'ALL', fmt: str = 'ALL', besitz: str = 'ALL',
               ort: str = 'ALL', genre: str = 'ALL', sort: str = 'title_asc', seite: str = '1'):
    regale = database.lade_alle_regale()
    globale_genres = database.lade_alle_genres(layout.aktiver_user_id())

    # =========================================================================
    # URL-PARAMETER PRÜFEN: Ungültige Werte (z.B. nach Nutzerwechsel ein Genre, das
    # der neue Nutzer nicht hat, oder ein gelöschtes Regal) fallen auf "Alle" zurück.
    # =========================================================================
    erlaubte_regal_ids = {r_id for r_id, _ in regale}
    try:
        ort_wert = int(ort) if ort != 'ALL' and int(ort) in erlaubte_regal_ids else 'ALL'
    except ValueError:
        ort_wert = 'ALL'
    erlaubte_genre_namen = {g_name for _, g_name in globale_genres}

    filter_werte = {
        'q': q,
        'status': status if status in ERLAUBTE_STATUS else 'ALL',
        'fmt': fmt if fmt in ERLAUBTE_FORMATE else 'ALL',
        'besitz': besitz if besitz in ERLAUBTER_BESITZ else 'ALL',
        'ort': ort_wert,
        'genre': genre if genre in erlaubte_genre_namen else 'ALL',
        'sort': sort if sort in ERLAUBTE_SORTIERUNG else 'title_asc',
    }
    regal = RegalSeite(filter_werte, _seite_aus_url(seite))
    fw = regal.filter

    with basis_layout('my_shelf'):
        with ui.row().classes('w-full justify-between items-center mb-4'):
            ui.label(t('my_shelf')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100')
            ui.button(t('add_book'), on_click=lambda: ui.navigate.to('/add')).classes('bg-green-600 text-white')

        user_ui = database.lade_user_settings(layout.aktiver_user_id())
        is_dark = user_ui['dark_mode']
        dark_prop = 'dark popup-content-class="dark"' if is_dark else ''

        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-4 flex flex-col gap-3'):

            with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-4 flex flex-col gap-3'):

                # --- ZEILE 1: Suchfeld + Sortierungs- & Button-Zone ---
                # flex-col auf Mobile (Suchfeld oben, Sortier-Zeile darunter). md:flex-row auf Desktop (alles auf einer Linie)
                with ui.row().classes('w-full items-center gap-2 flex-col md:flex-row flex-nowrap'):

                    # Suchfeld: Volle Breite auf Mobile (w-full), flex-1 auf Desktop
                    regal.suchfeld = ui.input(placeholder=t('search'), value=fw['q']).classes('w-full md:flex-1 px-1').props(f'clearable icon=search outlined debounce=200 {"dark" if is_dark else ""}')\
                        .on_value_change(lambda: regal.filter_anwenden())

                    # --- HIER IST DIE NEUE MOBIL-REIHE ---
                    # Hält Dropdown und Buttons auf dem Handy starr nebeneinander (w-full flex-row no-wrap).
                    # Auf dem Desktop (md:w-auto md:p-0) löst sich die Box optisch auf.
                    with ui.row().classes('w-full md:w-auto items-center gap-2 flex-row flex-nowrap px-1'):

                        # Sortierung: Nimmt auf dem Handy den restlichen Platz ein (flex-1), am PC eine feste Breite (md:w-56)
                        sort_opts = {'title_asc': '🔤 ' + t('sort_title'), 'author_asc': '✍️ ' + t('sort_author'), 'pages_desc': '📄 ' + t('sort_pages_desc'), 'pages_asc': '📄 ' + t('sort_pages_asc'), 'rating_desc': '⭐ ' + t('sort_rating')}
                        regal.sort_filter = ui.select(options=sort_opts, value=fw['sort'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 md:w-56').props(f'outlined dense {dark_prop}')

                        # REPARIERT: Tooltip wird jetzt über t() dynamisch übersetzt
                        regal.btn_reset = ui.button(icon='filter_alt_off', on_click=regal.alle_filter_zuruecksetzen).props('flat round color="negative"').tooltip(t('clear_filters'))
                        regal.btn_reset.set_visibility(regal.ist_ein_filter_aktiv())

                        # Der Zahnrad-Button für die erweiterten Filter
                        ui.button(icon='tune', color='slate', on_click=lambda: setattr(filter_sektion, 'visible', not filter_sektion.visible)).classes('bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-200 shrink-0')

            # --- ZEILE 2: Die erweiterten Filter (Status, Format etc.) ---
            with ui.row().classes('w-full gap-4 p-2 bg-slate-50 dark:bg-slate-900 rounded border border-slate-200 dark:border-slate-700 transition-all flex-wrap') as filter_sektion:
                filter_sektion.visible = any(fw[k] != 'ALL' for k in ('status', 'fmt', 'besitz', 'ort', 'genre'))

                status_opts = {'ALL': '🔍 ' + t('status') + ': ' + t('none'), 'UNREAD': t('unread'), 'READING': t('reading'), 'READ': t('read'), 'ABANDONED': t('abandoned')}
                regal.status_filter = ui.select(options=status_opts, value=fw['status'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props(f'outlined dense {dark_prop}')

                format_opts = {'ALL': '📱 ' + t('format') + ': ' + t('none'), 'PHYSICAL': t('PHYSICAL'), 'AUDIOBOOK': t('AUDIOBOOK'), 'EBOOK': t('EBOOK')}
                regal.format_filter = ui.select(options=format_opts, value=fw['fmt'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props(f'outlined dense {dark_prop}')

                own_opts = {'ALL': '🤝 ' + t('ownership') + ': ' + t('none'), 'OWNED': t('OWNED'), 'BORROWED': t('BORROWED'), 'LENT': t('LENT'), 'GIVEN_AWAY': t('ownership_given_away')}
                regal.ownership_filter = ui.select(options=own_opts, value=fw['besitz'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props(f'outlined dense {dark_prop}')

                regale_opts = {'ALL': '📍 ' + t('location') + ': ' + t('none')}
                for r_id, r_name in regale: regale_opts[r_id] = r_name
                regal.location_filter = ui.select(options=regale_opts, value=fw['ort'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props(f'outlined dense {dark_prop}')

                genre_opts = {'ALL': '🏷️ ' + t('manage_genres') + ': ' + t('none')}
                for g_id, g_name in globale_genres: genre_opts[g_name] = g_name
                regal.genre_filter = ui.select(options=genre_opts, value=fw['genre'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props(f'outlined dense with-input {dark_prop}')

        regal.kachel_container = ui.element('div').classes('w-full grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4 sm:gap-6')
        regal.paginierungs_container = ui.row().classes('w-full justify-center items-center gap-2 mt-8 mb-4')

        # Erstes Rendern: Seite aus der URL beibehalten, URL nicht anfassen
        regal.filter_anwenden(seite_zuruecksetzen=False, url_schreiben=False)

from fastapi import Request

# === PROXY MIDDLEWARE FÜR NICEGUI ===
## If you use a proxy (e.g. authelia), here you check if the proxy user is in booktracker
## If the user exists, the user will be chosen automatically
@app.middleware("http")
async def proxy_header_middleware(request: Request, call_next):
    proxy_user = request.headers.get("remote-user") or request.headers.get("Remote-User")

    if proxy_user:
        # Wir merken uns einfach nur den Namen des Authelia-Users im Request
        request.session['authelia_user_name'] = proxy_user.strip().lower()

    response = await call_next(request)
    return response

# === API ROUTER FÜR HOME ASSISTANT EINBINDEN ===
from api import router as hs_api_router
app.include_router(hs_api_router)


# === HEALTHCHECK (für Docker) ===
@app.get('/health', include_in_schema=False)
def health():
    """Leichter Lebenszeichen-Endpunkt: prüft, ob der Server antwortet und die Datenbank lesbar ist."""
    with database.get_connection() as conn:
        conn.execute("SELECT 1").fetchone()
    return {'status': 'ok'}


# === STORAGE_SECRET ===
PLATZHALTER_SECRETS = {'change_me_in_production', 'change_me_to_a_long_random_string', 'dein_geheimer_schluessel'}
SECRET_DATEI = os.path.join('data', '.storage_secret')


def storage_secret_ermitteln():
    """STORAGE_SECRET aus der Umgebung; fehlt es, wird einmalig ein zufälliger Schlüssel
    erzeugt und in data/.storage_secret gespeichert (bleibt über Neustarts/Updates gleich).
    Früher wurde still ein fester, öffentlich bekannter Standardwert verwendet."""
    secret = os.getenv("STORAGE_SECRET", "").strip()
    if secret:
        if secret in PLATZHALTER_SECRETS or len(secret) < 16:
            print("[Start] WARNUNG: STORAGE_SECRET ist ein Platzhalter oder zu kurz. "
                  "Bitte einen langen Zufallswert setzen (z.B. 'openssl rand -hex 32').", flush=True)
        return secret
    if os.path.exists(SECRET_DATEI):
        with open(SECRET_DATEI, encoding='utf-8') as f:
            gespeichert = f.read().strip()
        if gespeichert:
            return gespeichert
    secret = secrets.token_urlsafe(48)
    with open(SECRET_DATEI, 'w', encoding='utf-8') as f:
        f.write(secret)
    os.chmod(SECRET_DATEI, 0o600)
    print(f"[Start] HINWEIS: STORAGE_SECRET ist nicht gesetzt. Ein zufälliger Schlüssel wurde erzeugt "
          f"und in {SECRET_DATEI} gespeichert.", flush=True)
    return secret


ui.run(
    port=int(os.getenv("PORT", 8080)),
    title="Booktracker",
    favicon="📚",
    # Automatisches Neuladen bei Code-Änderungen nur in der Entwicklung (RELOAD=true)
    reload=os.getenv("RELOAD", "false").strip().lower() in ("1", "true", "yes"),
    storage_secret=storage_secret_ermitteln(),
)

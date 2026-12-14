import os
import math
import secrets
from urllib.parse import urlencode
from nicegui import app, ui

# 1. Ordner freigeben
COVER_DIR = os.path.join('data', 'covers')
os.makedirs(COVER_DIR, exist_ok=True)
AUTHOR_DIR = os.path.join('data', 'authors')
os.makedirs(AUTHOR_DIR, exist_ok=True)

# Cover-Adressen tragen eine Versionsnummer (?v=Änderungszeit, siehe database.hole_cover_url):
# Der Browser darf sie deshalb ein Jahr zwischenspeichern – ein neues Cover hat eine neue Adresse.
app.add_static_files('/covers', COVER_DIR, follow_symlink=True, max_cache_age=365 * 24 * 3600)
# Autorenbilder behalten beim Aktualisieren ihren Namen: nicht zwischenspeichern
app.add_static_files('/authors', AUTHOR_DIR, follow_symlink=True, max_cache_age=0)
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
        var start = Date.now(), letzteAnfrage = 0;
        (function versuch() {
            var genugInhalt = document.documentElement.scrollHeight - window.innerHeight >= ziel;
            if (genugInhalt || Date.now() - start > 5000) { window.scrollTo(0, ziel); return; }
            // Endlos-Regal: weitere Kacheln anfordern, bis die alte Position erreichbar ist
            if (Date.now() - letzteAnfrage > 250) {
                letzteAnfrage = Date.now();
                window.dispatchEvent(new Event('bt-mehr-inhalt'));
            }
            requestAnimationFrame(versuch);
        })();
    });
})();
</script>
''', shared=True)



import database
database.init_db()

import book
import add_book
import layout
import kacheln
from layout import basis_layout
import translations
from translations import t
import statistics
import authors
import reading_calendar
import settings
import series
import genres
import buecherei
import wunschliste
import recap

BUECHER_PRO_SEITE = 24
ENDLOS_BLOCK = 48  # Endlos-Modus: so viele Kacheln je Nachlade-Schritt

# Endlos-Modus im Browser: Kommt die Markierung unter dem Raster in die Nähe des sichtbaren
# Bereichs, wird beim Server der nächste Block angefordert ('regal_mehr'). Pro Anfrage nur
# eine gleichzeitig; der Server meldet mit btRegalGeladen() zurück. 'bt-mehr-inhalt' kommt von
# der Scroll-Wiederherstellung ("Zurück"), wenn die Seite für die alte Position noch zu kurz ist.
ENDLOS_SCRIPT = '''
<script>
(function () {
    var wartet = false;
    function pruefen(erzwingen) {
        var ende = document.querySelector('.bt-regal-ende');
        if (wartet || !ende || ende.offsetParent === null) return;
        if (erzwingen || ende.getBoundingClientRect().top < window.innerHeight + 800) {
            wartet = true;
            emitEvent('regal_mehr');
        }
    }
    window.btRegalGeladen = function () { wartet = false; requestAnimationFrame(function () { pruefen(false); }); };
    window.addEventListener('scroll', function () { pruefen(false); }, {passive: true});
    window.addEventListener('resize', function () { pruefen(false); });
    window.addEventListener('bt-mehr-inhalt', function () { pruefen(true); });
    // Sicherheitsnetz: Seite noch nicht voll (großer Bildschirm), ohne dass gescrollt wird
    setInterval(function () { pruefen(false); }, 1000);
})();
</script>
'''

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
    cover_versionen = database.alle_cover_versionen()
    genres_je_buch = database.lade_genres_aller_buecher(layout.aktiver_user_id())  # 1 Abfrage statt 1 pro Buch

    ergebnis = []
    for r in rows:
        b_id = r['id']
        version = cover_versionen.get(f"{b_id}.jpg")
        cover_url = database.cover_url_aus_datei(b_id, version) if version is not None else None
        genres_des_buches = genres_je_buch.get(b_id, [])

        ergebnis.append({
            'id': b_id,
            'title': r['title'],
            'author': r['author'] if r['author'] else t('unknown_author'),
            'isbn_13': r['isbn_13'],
            'pages': r['pages'],
            'status': r['status'] or 'UNREAD',
            'rating': r['rating'] or 0,
            'special': bool(r['special']),
            'is_series': r['is_series'],
            'series_name': r['series_name'],
            'series_number': r['series_number'],
            'reihen_anzeige': kacheln.reihen_text(r),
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
        self.ende_markierung = None
        self.angezeigt = 0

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
            # Endlos-Modus: nur den ersten Block bauen, der Rest kommt beim Scrollen (mehr_laden)
            buecher_anzeige = self.gefilterte_buecher[:ENDLOS_BLOCK]
        else:
            start_index = (self.seite - 1) * BUECHER_PRO_SEITE
            end_index = start_index + BUECHER_PRO_SEITE
            buecher_anzeige = self.gefilterte_buecher[start_index:end_index]

        self.kachel_container.clear()
        self.angezeigt = len(buecher_anzeige)
        self._ende_markierung_aktualisieren()
        with self.kachel_container:
            if not buecher_anzeige:
                kacheln.leer_hinweis(t('empty_shelf'))
                return
            self._kacheln_bauen(buecher_anzeige)

    def _kacheln_bauen(self, buecher):
        # Filter, Seite und Scroll-Position stehen in URL bzw. Browser – einfach navigieren genügt
        for buch in buecher:
            # '' = kein Cover (schon beim Laden geprüft, kein erneuter Dateizugriff)
            kacheln.buch_kachel(buch, cover_url=buch['cover_url'] or '')

    def _ende_markierung_aktualisieren(self):
        """Die unsichtbare Markierung unter dem Raster löst im Browser das Nachladen aus –
        aber nur, solange es noch etwas nachzuladen gibt."""
        if self.ende_markierung is not None:
            self.ende_markierung.set_visibility(
                self.view_mode == 'INFINITE' and self.angezeigt < len(self.gefilterte_buecher))

    def mehr_laden(self):
        """Hängt im Endlos-Modus den nächsten Block an (vom Browser beim Scrollen angefordert)."""
        if self.view_mode == 'INFINITE' and self.kachel_container is not None \
                and self.angezeigt < len(self.gefilterte_buecher):
            naechste = self.gefilterte_buecher[self.angezeigt:self.angezeigt + ENDLOS_BLOCK]
            with self.kachel_container:
                self._kacheln_bauen(naechste)
            self.angezeigt += len(naechste)
            self._ende_markierung_aktualisieren()
        # Browser darf wieder anfragen; ist die Seite noch nicht voll, lädt er gleich weiter
        ui.run_javascript('window.btRegalGeladen && window.btRegalGeladen()')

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
    regale = database.lade_alle_regale(layout.aktiver_user_id())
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
        with ui.row().classes('w-full justify-between items-center mb-4 no-wrap'):
            ui.label(t('my_shelf')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100 truncate')
            # Auf dem Handy nur Icons (Text erst ab md), damit Titel und Knöpfe in eine Zeile passen
            with ui.row().classes('items-center gap-2 no-wrap shrink-0'):
                # Nur sichtbar, wenn andere Haushalte ihre Bücher freigegeben haben
                andere = database.lade_freigegebene_haushalte(layout.aktiver_user_id())
                if andere:
                    with ui.button(icon='travel_explore').props('outline') \
                            .classes('text-slate-600 dark:text-slate-300').tooltip(t('other_libraries')):
                        ui.label(t('other_libraries')).classes('hidden md:inline ml-2')
                        # fit: Menü mindestens so breit wie der Knopf
                        with ui.menu().props('fit'):
                            for h in andere:
                                ui.menu_item(f"{h['name']} ({h['buecher']})",
                                             on_click=lambda h=h: ui.navigate.to(f"/buecherei/{h['id']}"))
                with ui.button(icon='add', on_click=lambda: ui.navigate.to('/add')) \
                        .classes('bg-green-600 text-white').tooltip(t('add_book')):
                    ui.label(t('add_book')).classes('hidden md:inline ml-1')

        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-4 flex flex-col gap-3'):

            # --- ZEILE 1: Suchfeld + Sortierungs- & Button-Zone ---
            # flex-col auf Mobile (Suchfeld oben, Sortier-Zeile darunter). md:flex-row auf Desktop (alles auf einer Linie)
            with ui.row().classes('w-full items-center gap-2 flex-col md:flex-row flex-nowrap'):

                # Suchfeld: Volle Breite auf Mobile (w-full), flex-1 auf Desktop
                regal.suchfeld = ui.input(placeholder=t('search'), value=fw['q']).classes('w-full md:flex-1 px-1').props('clearable icon=search outlined debounce=200')\
                    .on_value_change(lambda: regal.filter_anwenden())

                # --- HIER IST DIE NEUE MOBIL-REIHE ---
                # Hält Dropdown und Buttons auf dem Handy starr nebeneinander (w-full flex-row no-wrap).
                # Auf dem Desktop (md:w-auto md:p-0) löst sich die Box optisch auf.
                with ui.row().classes('w-full md:w-auto items-center gap-2 flex-row flex-nowrap px-1'):

                    # Sortierung: Nimmt auf dem Handy den restlichen Platz ein (flex-1), am PC eine feste Breite (md:w-56)
                    sort_opts = {'title_asc': '🔤 ' + t('sort_title'), 'author_asc': '✍️ ' + t('sort_author'), 'pages_desc': '📄 ' + t('sort_pages_desc'), 'pages_asc': '📄 ' + t('sort_pages_asc'), 'rating_desc': '⭐ ' + t('sort_rating')}
                    regal.sort_filter = ui.select(options=sort_opts, value=fw['sort'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 md:w-56').props('outlined dense')

                    # REPARIERT: Tooltip wird jetzt über t() dynamisch übersetzt
                    regal.btn_reset = ui.button(icon='filter_alt_off', on_click=regal.alle_filter_zuruecksetzen).props('flat round color="negative"').tooltip(t('clear_filters'))
                    regal.btn_reset.set_visibility(regal.ist_ein_filter_aktiv())

                    # Der Zahnrad-Button für die erweiterten Filter
                    ui.button(icon='tune', color='slate', on_click=lambda: setattr(filter_sektion, 'visible', not filter_sektion.visible)).classes('bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-200 shrink-0')

            # --- ZEILE 2: Die erweiterten Filter (Status, Format etc.) ---
            with ui.row().classes('w-full gap-4 p-2 bg-slate-50 dark:bg-slate-900 rounded border border-slate-200 dark:border-slate-700 transition-all flex-wrap') as filter_sektion:
                filter_sektion.visible = any(fw[k] != 'ALL' for k in ('status', 'fmt', 'besitz', 'ort', 'genre'))

                status_opts = {'ALL': '🔍 ' + t('status') + ': ' + t('none'), 'UNREAD': t('unread'), 'READING': t('reading'), 'READ': t('read'), 'ABANDONED': t('abandoned')}
                regal.status_filter = ui.select(options=status_opts, value=fw['status'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props('outlined dense')

                format_opts = {'ALL': '📱 ' + t('format') + ': ' + t('none'), 'PHYSICAL': t('PHYSICAL'), 'AUDIOBOOK': t('AUDIOBOOK'), 'EBOOK': t('EBOOK')}
                regal.format_filter = ui.select(options=format_opts, value=fw['fmt'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props('outlined dense')

                own_opts = {'ALL': '🤝 ' + t('ownership') + ': ' + t('none'), 'OWNED': t('OWNED'), 'BORROWED': t('BORROWED'), 'LENT': t('LENT'), 'GIVEN_AWAY': t('ownership_given_away')}
                regal.ownership_filter = ui.select(options=own_opts, value=fw['besitz'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props('outlined dense')

                regale_opts = {'ALL': '📍 ' + t('location') + ': ' + t('none')}
                for r_id, r_name in regale: regale_opts[r_id] = r_name
                regal.location_filter = ui.select(options=regale_opts, value=fw['ort'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props('outlined dense')

                genre_opts = {'ALL': '🏷️ ' + t('manage_genres') + ': ' + t('none')}
                for g_id, g_name in globale_genres: genre_opts[g_name] = g_name
                regal.genre_filter = ui.select(options=genre_opts, value=fw['genre'], on_change=lambda: regal.filter_anwenden()).classes('flex-1 min-w-[180px] px-1').props('outlined dense with-input')

        regal.kachel_container = ui.element('div').classes(kacheln.RASTER_KLASSEN)
        regal.ende_markierung = ui.element('div').classes('bt-regal-ende w-full h-px')
        ui.on('regal_mehr', lambda: regal.mehr_laden())
        ui.add_body_html(ENDLOS_SCRIPT)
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

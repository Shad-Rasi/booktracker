import os
import random
from nicegui import ui
import database
import layout
import kacheln
from layout import basis_layout 
import translations
from translations import t

@ui.page('/genres')
def genres_uebersicht():
    """Zeigt das saubere Genre-Grid mit Live-Suche ohne Fallbacks und ohne Formatzeile."""
    # Suchtext gehört nur zu DIESEM Seitenaufruf (früher global und damit zwischen allen Browsern geteilt)
    such_zustand = {'text': ''}

    # REPARIERT: Nutzt jetzt den Key 'manage_genres' für den Browsertab
    with basis_layout('manage_genres'):
        # --- HEADER ---
        ui.label(t('manage_genres')).classes('text-2xl font-bold mb-2 text-slate-700 dark:text-slate-100')
        ui.label(t('genre_subtitle')).classes('text-sm text-slate-500 dark:text-slate-400 mb-6')

        # Alle globalen Genres vorab aus der DB laden
        alle_genres = database.lade_alle_genres(layout.aktiver_user_id())
        
        if not alle_genres:
            kacheln.leer_hinweis(t('no_genres_hint'))
            return

        # =========================================================================
        # Einmaliger Cover-Cache für DIESEN Seitenaufruf
        # =========================================================================
        sitzung_cover_cache = {}
        genre_buch_counts = {}

        for g_id, g_name in alle_genres:
            buecher_in_genre = hole_buecher_nach_genre(layout.aktiver_user_id(), g_name)
            genre_buch_counts[g_name] = len(buecher_in_genre)
            
            cover_url = "/covers/placeholder.jpg"
            if buecher_in_genre:
                zufaelliges_buch = random.choice(buecher_in_genre)
                cover_url = database.hole_cover_url(zufaelliges_buch['id'])
            
            sitzung_cover_cache[g_name] = cover_url

        # --- SUCHFUNKTION ---
        with ui.card().classes('w-full p-4 bg-slate-100 dark:bg-slate-800 shadow-sm border border-slate-200 dark:border-slate-700 mb-6'):
            suchfeld = ui.input(
                placeholder=t('search'), 
                value=such_zustand['text'],
                on_change=lambda e: filter_genres_live(e.value)
            ).classes('w-full px-1').props('clearable icon=search outlined')

        # --- REFRESHABLE GRID ---
        @ui.refreshable
        def grid_rendern():
            such_begriff = such_zustand['text'].lower().strip()
            
            # Genres basierend auf der Suche filtern
            gefilterte_genres = [
                (g_id, g_name) for g_id, g_name in alle_genres 
                if not such_begriff or such_begriff in g_name.lower()
            ]

            if not gefilterte_genres:
                kacheln.leer_hinweis(t('no_search_results'))
                return

            with ui.element('div').classes(kacheln.RASTER_KLASSEN):
                for g_id, g_name in gefilterte_genres:
                    kacheln.sammel_kachel(g_name, f'/genres/{g_name}', genre_buch_counts.get(g_name, 0),
                                          cover_url=sitzung_cover_cache.get(g_name), icon='local_offer')

        def filter_genres_live(wert):
            such_zustand['text'] = wert if wert else ""
            grid_rendern.refresh()

        grid_rendern()


@ui.page('/genres/{genre_name}')
def genre_detailseite(genre_name: str):
    """Detailseite, die alle Bücher eines spezifischen Genres anzeigt."""
    # REPARIERT: Übergibt den reinen Genrenamen (z.B. "Fantasy") direkt starr an den Browsertab
    with basis_layout(genre_name):
        ui.button(t('back'), icon='arrow_back', on_click=lambda: ui.navigate.to('/genres')) \
            .props('flat dense').classes('text-slate-500 dark:text-slate-400 mb-4')
            
        genre_buecher = hole_buecher_nach_genre(layout.aktiver_user_id(), genre_name)
        genre_buecher.sort(key=lambda x: (x['title'] or "").lower())

        with ui.row().classes('items-center gap-2 mb-6'):
            ui.icon('local_offer', size='md').classes('text-blue-500 dark:text-blue-400')
            ui.label(genre_name).classes('text-3xl font-black text-slate-700 dark:text-slate-100')
        
        if not genre_buecher:
            kacheln.leer_hinweis(t('empty_shelf'))
            return

        with ui.element('div').classes(kacheln.RASTER_KLASSEN):
            for b in genre_buecher:
                kacheln.buch_kachel(b)


def hole_buecher_nach_genre(user_id, genre_name):
    """Hilfsfunktion: Holt alle Bücher eines bestimmten Genres mit bereinigtem Join-Schema."""
    with database.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT 
                b.id, b.title, b.subtitle, b.author, b.translator, b.narrator, b.illustrator, 
                b.editor, b.isbn_13, b.isbn_10, b.publisher, b.published_date, b.language, 
                b.description, b.pages, b.special, b.is_series, b.series_name, b.series_number, b.location_id,
                COALESCE(ub.status, 'UNREAD') AS status, ub.rating, b.format, b.ownership, b.quantity,
                l.name AS location_name
            FROM books b
            JOIN book_genres bg ON b.id = bg.book_id
            JOIN genres g ON bg.genre_id = g.id AND g.user_id = ?
            -- LEFT JOIN: auch Bücher zeigen, die ein anderer Nutzer angelegt hat
            LEFT JOIN user_books ub ON b.id = ub.book_id AND ub.user_id = ?
            LEFT JOIN locations l ON b.location_id = l.id
            WHERE g.name = ? AND b.household_id = (SELECT household_id FROM users WHERE id = ?)
        """, (user_id, user_id, genre_name, user_id))
        return cursor.fetchall()
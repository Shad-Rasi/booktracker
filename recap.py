"""Jahresrückblick im Wrapped-Stil: ein Lesejahr als wischbare Karten.

Die Zahlen kommen aus derselben Rechnung wie die Statistik-Seite
(statistics.berechne_zeitliche_statistiken): Bücher zählen im Monat, in dem sie beendet
wurden, Seiten im Monat, in dem sie gelesen wurden. Die Berechnung (berechne_recap) ist
von der Oberfläche getrennt und dadurch testbar.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from nicegui import ui

import database
import layout
import statistics
from layout import basis_layout
from translations import t


def _datum(wert):
    try:
        return datetime.strptime((wert or '')[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _laengste_serie(tage):
    """Längste Folge aufeinanderfolgender Tage in einer Menge von Daten."""
    beste = 0
    for tag in tage:
        if tag - timedelta(days=1) in tage:
            continue  # nicht der Anfang einer Serie
        laenge = 1
        while tag + timedelta(days=laenge) in tage:
            laenge += 1
        beste = max(beste, laenge)
    return beste


COLLAGE_MAX = 71  # höchstens so viele Cover in der Collage (+ eine Kachel "+N weitere")


def collage_groesse(anzahl):
    """Covergröße und Abstand der Collage – je mehr Bücher, desto kleiner (passt auf eine Karte)."""
    if anzahl <= 30:
        return 'w-12 md:w-14', 'gap-2'
    if anzahl <= 56:
        return 'w-9 md:w-11', 'gap-1.5'
    return 'w-7 md:w-9', 'gap-1'


def berechne_recap(durchgaenge, lese_logs, jahr, genres_je_buch=None, bewertungen=None):
    """Alle Werte für den Rückblick auf `jahr` ('2026') oder None, wenn in dem Jahr
    weder ein Buch beendet noch eine Seite gelesen wurde.

    durchgaenge: abgeschlossene Durchgänge (database.lade_durchgaenge_fuer_user(nur_gelesen=True))
    lese_logs: database.lade_lese_logs_fuer_user
    genres_je_buch: {book_id: [genre, ...]}; bewertungen: {book_id: sterne}
    """
    genres_je_buch = genres_je_buch or {}
    bewertungen = bewertungen or {}
    jahr = str(jahr)

    zeit = statistics.berechne_zeitliche_statistiken(durchgaenge, jahr, lese_logs)
    vorjahr = statistics.berechne_zeitliche_statistiken(durchgaenge, str(int(jahr) - 1), lese_logs)

    gelesen = [d for d in durchgaenge if (d['finished_at'] or '')[:4] == jahr]
    gelesen.sort(key=lambda d: (d['finished_at'] or '', d['cycle_id']))
    lesetage = {tag for tag in (_datum(l['log_date']) for l in lese_logs) if tag and str(tag.year) == jahr}

    if not gelesen and not zeit['total_pages_read']:
        return None

    monats_seiten = zeit['werte_seiten']
    top_monat = max(range(12), key=lambda i: monats_seiten[i]) if any(monats_seiten) else None

    mit_seiten = [d for d in gelesen if (d['pages'] or 0) > 0]
    laengstes = max(mit_seiten, key=lambda d: d['pages'], default=None)
    kuerzestes = min(mit_seiten, key=lambda d: d['pages'], default=None)

    # Am schnellsten gelesen: wenigste Tage von Start bis Ende (bei Gleichstand das dickere Buch).
    # Start = Ende ohne einen Lese-Eintrag ist meist "nachträglich als gelesen markiert" -> zählt nicht.
    mit_eintraegen = {l['cycle_id'] for l in lese_logs}
    schnellstes = None
    for d in gelesen:
        start, ende = _datum(d['started_at']), _datum(d['finished_at'])
        if start and ende and ende >= start:
            tage = (ende - start).days + 1
            if tage == 1 and d['cycle_id'] not in mit_eintraegen:
                continue
            if schnellstes is None or (tage, -(d['pages'] or 0)) < (schnellstes['tage'], -(schnellstes['pages'] or 0)):
                schnellstes = {**d, 'tage': tage}

    autoren = Counter((d['author'] or '').strip() for d in gelesen if (d['author'] or '').strip())
    top_autor = autoren.most_common(1)[0] if autoren and autoren.most_common(1)[0][1] >= 2 else None

    genres = Counter(g for d in gelesen for g in genres_je_buch.get(d['book_id'], []))
    top_genre = genres.most_common(1)[0] if genres else None

    # Wieder gelesen: in diesem Jahr beendet und schon einmal vorher beendet
    wieder = []
    for d in gelesen:
        frueher = [x for x in durchgaenge if x['book_id'] == d['book_id'] and x['cycle_id'] != d['cycle_id']
                   and (x['finished_at'] or '') < (d['finished_at'] or '')]
        if frueher and d['book_id'] not in {w['book_id'] for w in wieder}:
            wieder.append(d)

    # Eindeutige Bücher des Jahres (Reihenfolge: zuerst beendet) für Lieblinge und Collage
    buecher = list({d['book_id']: d for d in reversed(gelesen)}.values())[::-1]
    lieblinge = [d for d in buecher if bewertungen.get(d['book_id'], 0) == 5]

    # Collage: alle Bücher; sind es zu viele, die bestbewerteten (dann die zuletzt beendeten) –
    # gezeigt weiter in Lesereihenfolge. Der Rest erscheint als "+N weitere".
    ids = [d['book_id'] for d in buecher]
    if len(ids) > COLLAGE_MAX:
        rang = {b: i for i, b in enumerate(ids)}
        auswahl = set(sorted(ids, key=lambda b: (bewertungen.get(b, 0), rang[b]), reverse=True)[:COLLAGE_MAX])
        collage = [b for b in ids if b in auswahl]
    else:
        collage = ids

    # Seiten pro Tag: im laufenden Jahr bis heute, sonst übers ganze Jahr
    heute = date.today()
    jahres_tage = (heute - date(int(jahr), 1, 1)).days + 1 if int(jahr) == heute.year else \
        (date(int(jahr), 12, 31) - date(int(jahr), 1, 1)).days + 1

    return {
        'jahr': jahr,
        'buecher': len(gelesen),
        'seiten': zeit['total_pages_read'],
        'vorjahr_buecher': vorjahr['buecher_gelesen_count'],
        'vorjahr_seiten': vorjahr['total_pages_read'],
        'monats_seiten': monats_seiten,
        'top_monat': top_monat,
        'lesetage': len(lesetage),
        'laengste_serie': _laengste_serie(lesetage),
        'seiten_pro_tag': round(zeit['total_pages_read'] / max(1, jahres_tage), 1),
        'laengstes': laengstes,
        'kuerzestes': kuerzestes if kuerzestes is not laengstes else None,
        'schnellstes': schnellstes,
        'top_autor': top_autor,
        'top_genre': top_genre,
        'lieblinge': lieblinge,
        'wieder_gelesen': wieder,
        'buecher_ids': ids,
        'collage_ids': collage,
        'collage_rest': len(ids) - len(collage),
    }


def jahre_mit_daten(durchgaenge, lese_logs):
    """Jahre, für die es einen Rückblick gibt – neueste zuerst."""
    jahre = {(d['finished_at'] or '')[:4] for d in durchgaenge} | {(l['log_date'] or '')[:4] for l in lese_logs}
    return sorted((j for j in jahre if len(j) == 4 and j.isdigit()), reverse=True)


# =========================================================================
# OBERFLÄCHE
# =========================================================================

_VERLAEUFE = [
    'from-fuchsia-600 to-indigo-700', 'from-emerald-500 to-teal-700', 'from-orange-500 to-rose-600',
    'from-sky-500 to-indigo-600', 'from-amber-400 to-orange-600', 'from-violet-600 to-fuchsia-600',
    'from-rose-500 to-pink-700', 'from-teal-500 to-cyan-700', 'from-indigo-600 to-slate-900',
]


def _vergleich(jetzt, vorher):
    """'+12 % ggü. 2025' – nur wenn es im Vorjahr etwas zu vergleichen gibt."""
    if not vorher:
        return None
    prozent = round((jetzt - vorher) / vorher * 100)
    return f"{'+' if prozent >= 0 else ''}{prozent} %"


@ui.page('/recap')
def recap_seite(jahr: str = ''):
    user_id = layout.aktiver_user_id()
    durchgaenge = database.lade_durchgaenge_fuer_user(user_id, nur_gelesen=True)
    lese_logs = database.lade_lese_logs_fuer_user(user_id)
    jahre = jahre_mit_daten(durchgaenge, lese_logs)
    if jahr not in jahre:
        jahr = jahre[0] if jahre else str(datetime.now().year)

    daten = berechne_recap(durchgaenge, lese_logs, jahr,
                           database.lade_genres_aller_buecher(user_id), database.lade_bewertungen(user_id))

    with basis_layout('recap_title'):
        with ui.row().classes('w-full justify-between items-center mb-4 no-wrap'):
            ui.label(t('recap_title')).classes('text-2xl font-bold text-slate-700 dark:text-slate-100 truncate')
            if jahre:
                ui.select(options=jahre, value=jahr, on_change=lambda e: ui.navigate.to(f'/recap?jahr={e.value}')) \
                    .classes('w-28').props('outlined dense')

        if daten is None:
            with ui.card().classes('w-full p-8 text-center bg-slate-50 dark:bg-slate-900 border border-dashed '
                                   'border-slate-200 dark:border-slate-700'):
                ui.label(t('recap_no_data')).classes('text-slate-500 dark:text-slate-400 text-lg')
            return

        name = dict(database.lade_alle_user()).get(user_id, '')
        karten_rendern(daten, name)


def karten_rendern(d, name):
    farben = iter(_VERLAEUFE * 2)

    def karte(icon):
        """Eine Karte mit Farbverlauf; liefert den Inhaltsbereich."""
        slide = ui.carousel_slide().classes(f'p-0 bg-gradient-to-br {next(farben)} text-white')
        with slide:
            inhalt = ui.column().classes('w-full h-full items-center justify-center text-center gap-3 px-6 py-10')
            with inhalt:
                ui.icon(icon, size='xl').classes('opacity-80')
        return inhalt

    def gross(text):
        ui.label(str(text)).classes('text-6xl md:text-7xl font-black leading-none')

    def mittel(text):
        ui.label(text).classes('text-xl md:text-2xl font-bold leading-tight')

    def klein(text):
        ui.label(text).classes('text-sm md:text-base opacity-90 max-w-md')

    def cover_reihe(book_ids, groesse='w-16', abstand='gap-2', rest=0):
        rahmen = f'{groesse} aspect-[2/3] shrink-0 rounded shadow-lg overflow-hidden'
        with ui.row().classes(f'justify-center {abstand} flex-wrap max-w-xl'):
            for b_id in book_ids:
                url = database.hole_cover_url(b_id)
                if url != '/covers/placeholder.jpg':
                    # Fester 2:3-Rahmen: Cover mit anderem Seitenverhältnis werden beschnitten, nicht verzerrt
                    with ui.element('div').classes(f'{rahmen} bg-black/20'):
                        ui.image(url).classes('w-full h-full').props('fit=cover')
            if rest:
                with ui.element('div').classes(f'{rahmen} bg-white/20 flex items-center justify-center'):
                    ui.label(f'+{rest}').classes('text-xs md:text-sm font-bold')

    with ui.carousel(animated=True, arrows=True, navigation=True) \
            .props('swipeable control-color=white padding height=min(75vh,640px)') \
            .classes('w-full rounded-2xl shadow-xl overflow-hidden'):

        with karte('auto_stories'):
            klein(t('recap_intro_hello').format(name=name))
            gross(d['jahr'])
            mittel(t('recap_intro'))

        with karte('menu_book'):
            gross(d['buecher'])
            mittel(t('recap_books'))
            vergleich = _vergleich(d['buecher'], d['vorjahr_buecher'])
            if vergleich:
                klein(t('recap_vs_last_year').format(wert=vergleich, jahr=int(d['jahr']) - 1))
            ui.separator().classes('w-24 bg-white/40 my-2')
            gross(f"{d['seiten']:,}".replace(',', '.'))
            mittel(t('recap_pages'))
            vergleich = _vergleich(d['seiten'], d['vorjahr_seiten'])
            if vergleich:
                klein(t('recap_vs_last_year').format(wert=vergleich, jahr=int(d['jahr']) - 1))

        if d['top_monat'] is not None:
            with karte('trending_up'):
                mittel(t('recap_top_month'))
                gross(t(f"month_{d['top_monat'] + 1:02d}"))
                klein(t('recap_top_month_pages').format(seiten=d['monats_seiten'][d['top_monat']]))
                hoechster = max(d['monats_seiten']) or 1
                with ui.row().classes('items-end gap-1 h-28 mt-4'):
                    for i, seiten in enumerate(d['monats_seiten']):
                        hoehe = max(4, round(seiten / hoechster * 100))
                        ui.element('div').classes('w-4 md:w-6 rounded-t ' +
                                                  ('bg-white' if i == d['top_monat'] else 'bg-white/40')) \
                            .style(f'height: {hoehe}%').tooltip(f"{t(f'month_{i + 1:02d}')}: {seiten}")

        if d['lesetage']:
            with karte('local_fire_department'):
                gross(d['lesetage'])
                mittel(t('recap_reading_days'))
                if d['laengste_serie'] > 1:
                    klein(t('recap_streak').format(tage=d['laengste_serie']))
                klein(t('recap_pages_per_day').format(seiten=str(d['seiten_pro_tag']).replace('.', ',')))

        if d['laengstes']:
            with karte('straighten'):
                mittel(t('recap_longest'))
                cover_reihe([d['laengstes']['book_id']], 'w-24')
                klein(f"{d['laengstes']['title']} · {d['laengstes']['pages']} {t('pages')}")
                if d['kuerzestes']:
                    ui.separator().classes('w-24 bg-white/40 my-2')
                    mittel(t('recap_shortest'))
                    klein(f"{d['kuerzestes']['title']} · {d['kuerzestes']['pages']} {t('pages')}")

        if d['schnellstes']:
            with karte('bolt'):
                mittel(t('recap_fastest'))
                cover_reihe([d['schnellstes']['book_id']], 'w-24')
                klein(d['schnellstes']['title'])
                gross(d['schnellstes']['tage'])
                mittel(t('recap_day') if d['schnellstes']['tage'] == 1 else t('recap_days'))

        if d['top_autor'] or d['top_genre']:
            with karte('favorite'):
                if d['top_autor']:
                    mittel(t('recap_top_author'))
                    gross_name = d['top_autor'][0]
                    ui.label(gross_name).classes('text-3xl md:text-4xl font-black leading-tight')
                    klein(t('recap_top_author_books').format(anzahl=d['top_autor'][1]))
                if d['top_autor'] and d['top_genre']:
                    ui.separator().classes('w-24 bg-white/40 my-2')
                if d['top_genre']:
                    mittel(t('recap_top_genre'))
                    ui.label(d['top_genre'][0]).classes('text-3xl md:text-4xl font-black leading-tight')
                    klein(t('recap_top_genre_books').format(anzahl=d['top_genre'][1]))

        if d['lieblinge']:
            with karte('star'):
                mittel(t('recap_favorites'))
                cover_reihe([b['book_id'] for b in d['lieblinge'][:8]], 'w-20')
                if len(d['lieblinge']) <= 3:
                    klein(' · '.join(b['title'] for b in d['lieblinge']))

        if d['wieder_gelesen']:
            with karte('replay'):
                gross(len(d['wieder_gelesen']))
                mittel(t('recap_reread'))
                klein(' · '.join(b['title'] for b in d['wieder_gelesen'][:3]))

        if d['collage_ids']:
            with karte('collections_bookmark'):
                mittel(t('recap_outro').format(jahr=d['jahr']))
                groesse, abstand = collage_groesse(len(d['collage_ids']) + (1 if d['collage_rest'] else 0))
                cover_reihe(d['collage_ids'], groesse, abstand, d['collage_rest'])

        with karte('celebration'):
            gross('📚')
            mittel(t('recap_outro_sub'))
            klein(t('recap_outro_summary').format(
                buecher=d['buecher'], seiten=f"{d['seiten']:,}".replace(',', '.'), lesetage=d['lesetage']))


def recap_knopf():
    """Einstieg auf der Statistik-Seite."""
    ui.button(t('recap_button'), icon='auto_awesome', on_click=lambda: ui.navigate.to('/recap')) \
        .classes('bg-gradient-to-r from-fuchsia-600 to-indigo-600 text-white font-bold')

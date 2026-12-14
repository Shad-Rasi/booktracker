"""ISBN-Scan per Kamera (Barcode auf der Buchrückseite).

Nutzt die lokal mitgelieferte Bibliothek html5-qrcode (static/vendor/html5-qrcode, Apache-2.0):
keine Abhängigkeit von fremden Servern. Wo der Browser einen eingebauten Barcode-Erkenner
hat, wird der verwendet, sonst rechnet die Bibliothek selbst (z.B. auf dem iPhone).

Browser geben die Kamera nur in einem "sicheren Kontext" frei (HTTPS oder localhost).
Über http://<IP> im Heimnetz wird der Scan-Knopf deshalb ausgeblendet – das Eintippen
der ISBN funktioniert immer.
"""
from nicegui import app, ui

from translations import t

_SKRIPT = '''
<script src="/static/vendor/html5-qrcode/html5-qrcode.min.js"></script>
<style>.bt-kein-scan .bt-scan-knopf { display: none !important; }</style>
<script>
(function () {
    // Ohne HTTPS/localhost gibt es keine Kamera -> Scan-Knöpfe ausblenden
    if (!(window.isSecureContext && navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) {
        document.documentElement.classList.add('bt-kein-scan');
    }
    function isbnGueltig(text) {
        if (!/^97[89]\\d{10}$/.test(text)) return false;
        var summe = 0;
        for (var i = 0; i < 12; i++) summe += parseInt(text[i], 10) * (i % 2 ? 3 : 1);
        return (10 - summe % 10) % 10 === parseInt(text[12], 10);
    }
    window.btScanStoppen = function () {
        var s = window.btScanner;
        window.btScanner = null;
        if (s) { try { s.stop().catch(function () {}); } catch (e) {} }
    };
    window.btScanStarten = function (elementId, ereignis, versuch) {
        // Der Dialog-Inhalt entsteht erst beim Öffnen: kurz warten, bis der Kamerabereich da ist
        if (!document.getElementById(elementId)) {
            if ((versuch || 0) < 40) {
                setTimeout(function () { window.btScanStarten(elementId, ereignis, (versuch || 0) + 1); }, 50);
            } else {
                emitEvent(ereignis + '_fehler', 'Kamerabereich nicht gefunden');
            }
            return;
        }
        window.btScanStoppen();
        var scanner;
        try {
            scanner = new Html5Qrcode(elementId, {
                formatsToSupport: [Html5QrcodeSupportedFormats.EAN_13],
                useBarCodeDetectorIfSupported: true,
                verbose: false
            });
        } catch (fehler) {
            emitEvent(ereignis + '_fehler', String(fehler));
            return;
        }
        window.btScanner = scanner;
        scanner.start(
            { facingMode: 'environment' },
            { fps: 10, qrbox: function (b, h) { return { width: Math.min(b * 0.9, 320), height: Math.min(h * 0.5, 140) }; } },
            function (text) {
                if (window.btScanner !== scanner || !isbnGueltig(text)) return;
                window.btScanStoppen();
                emitEvent(ereignis, text);
            },
            function () {}
        ).catch(function (fehler) { emitEvent(ereignis + '_fehler', String(fehler)); });
    };
})();
</script>
'''


def isbn13_gueltig(isbn):
    """Prüfziffer einer ISBN-13 (978/979…) – dieselbe Regel wie im Browser."""
    if not (isinstance(isbn, str) and len(isbn) == 13 and isbn.isdigit() and isbn[:3] in ('978', '979')):
        return False
    summe = sum(int(z) * (3 if i % 2 else 1) for i, z in enumerate(isbn[:12]))
    return (10 - summe % 10) % 10 == int(isbn[12])


def scan_knopf(ziel_input, nach_scan=None):
    """Kamera-Knopf neben einem ISBN-Feld. Erkannte ISBN landet in `ziel_input`;
    danach wird `nach_scan` (z.B. die Online-Suche, auch async) aufgerufen."""
    # Bibliothek und Hilfsfunktionen nur einmal pro Seite einbinden
    if not app.storage.client.get('bt_scanner_geladen'):
        ui.add_head_html(_SKRIPT)
        app.storage.client['bt_scanner_geladen'] = True

    with ui.dialog() as dialog, ui.card().classes(
            'w-full max-w-md p-4 gap-3 bg-[#fff] text-slate-700 dark:bg-slate-800 dark:text-slate-100'):
        with ui.row().classes('w-full items-center justify-between no-wrap'):
            ui.label(t('scan_title')).classes('text-lg font-bold')
            ui.button(icon='close', on_click=dialog.close).props('flat round dense')
        ui.label(t('scan_hint')).classes('text-xs text-slate-500 dark:text-slate-400')
        kamera = ui.element('div').classes('w-full rounded overflow-hidden bg-black min-h-[200px]')
        fehler_label = ui.label('').classes('text-sm text-red-500')
        fehler_label.set_visibility(False)

    ereignis = f'bt_isbn_scan_{dialog.id}'

    async def erkannt(e):
        isbn = str(e.args or '').strip()
        if not isbn13_gueltig(isbn):
            return
        ziel_input.value = isbn
        dialog.close()
        ui.notify(t('scan_found').format(isbn=isbn), type='positive')
        if nach_scan:
            ergebnis = nach_scan()
            if hasattr(ergebnis, '__await__'):
                await ergebnis

    def kamera_fehler(e):
        print(f"[Scanner] Kamera-Start fehlgeschlagen: {e.args}", flush=True)
        fehler_label.text = t('scan_camera_error')
        fehler_label.set_visibility(True)

    ui.on(ereignis, erkannt)
    ui.on(ereignis + '_fehler', kamera_fehler)

    def oeffnen():
        fehler_label.set_visibility(False)
        dialog.open()
        # html_id: die ID im Browser (NiceGUI 4: "ng-<id>")
        ui.run_javascript(f"window.btScanStarten('{kamera.html_id}', '{ereignis}')")

    def geschlossen(e):
        # egal wie geschlossen (X, Escape, Klick daneben, nach dem Scan): Kamera aus
        if not e.value:
            ui.run_javascript('window.btScanStoppen && window.btScanStoppen()')
    dialog.on_value_change(geschlossen)

    return ui.button(icon='qr_code_scanner', on_click=oeffnen) \
        .classes('bt-scan-knopf bg-slate-700 text-white h-[40px]').tooltip(t('scan_title'))

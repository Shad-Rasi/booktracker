#!/bin/sh
# Startet Booktracker als normaler Nutzer "app" statt als root.
#
# Ablauf: Der Container startet kurz als root, passt die IDs von "app" an PUID/PGID an
# (Standard 1000), übergibt ihm den data-Ordner (auch bestehende Daten aus älteren
# Versionen, die noch root gehören) und startet die App dann ohne Root-Rechte.
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

if [ "$(id -u)" = "0" ]; then
    groupmod -o -g "$PGID" app
    usermod -o -u "$PUID" app >/dev/null
    mkdir -p /app/data
    chown -R app:app /app/data /home/app
    # HOME setzen: u.a. die Schriftart-Bibliothek (PDF-Export) legt dort ihren Cache an
    export HOME=/home/app
    exec setpriv --reuid=app --regid=app --init-groups "$@"
fi

# Container wurde bereits mit "user:" gestartet -> einfach ausführen
exec "$@"

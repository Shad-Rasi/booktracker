FROM python:3.11-slim

WORKDIR /app

# System-Abhängigkeiten für WeasyPrint (PDF-Rendering via Cairo/Pango)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Eigener Nutzer: die App läuft NICHT als root (siehe docker-entrypoint.sh)
RUN groupadd -g 1000 app && useradd -u 1000 -g app -m -d /home/app -s /usr/sbin/nologin app

COPY . .
RUN chmod +x /app/docker-entrypoint.sh

ENV PYTHONUNBUFFERED=1 \
    # NiceGUI-Sitzungsdaten (aktiver Nutzer, Sprache) im data-Volume -> überleben Updates
    NICEGUI_STORAGE_PATH=/app/data/.nicegui

EXPOSE 8080

# Docker erkennt so, ob die App wirklich antwortet (Status "healthy"/"unhealthy")
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"8080\")}/health', timeout=4)" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "main.py"]

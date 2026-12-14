<p align="center">
  <a href="https://booktracker.de" target="_blank">
    <img src="static/app-icon.png" alt="Booktracker Logo" width="120" height="120" style="border-radius: 20px;">
  </a>
</p>

# 📚 Booktracker

A sleek, privacy-first, self-hosted tracker for your physical book library. Keep track of your reading progress, automatically fetch beautiful cover art, and generate elegant PDF reading reports.

🌍 **[Visit the Official Homepage](https://booktracker.de)**

![Python](https://img.shields.io/badge/Python-3.11-blue?style=for-the-badge&logo=python&logoColor=white)
![NiceGUI](https://img.shields.io/badge/UI-NiceGUI-green?style=for-the-badge)
![Docker](https://img.shields.io/badge/Docker-shadrasi%2Fbooktracker-emerald?style=for-the-badge&logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-zinc?style=for-the-badge)

---

## ✨ Features

- **📶 True Self-Hosted Privacy:** No tracking, no forced cloud connection. Your data stays in your local SQLite database.
- **🔒 No Built-in Login:** Designed to run securely in your home network or behind your favorite reverse proxy (like Traefik/Authelia, Nginx, or VPN Tunnels).
- **📚 Smart Metadata Fetching:** Type an ISBN. Booktracker automatically pulls covers and rich details from **OpenLibrary**, **isbn.de** (excellent for German books), and **Google Books**.
- **📷 ISBN Barcode Scan:** Scan the barcode on the back of a book with your phone or webcam – the ISBN is filled in and looked up automatically (requires HTTPS, see below).
- **⚡ PWA Ready:** Install Booktracker directly onto your smartphone's home screen. It works and feels like a native mobile app.
- **📊 Reading Progress Tracking:** Log your daily reading stats, visualize your habits with clean charts, and track multiple reading cycles (including re-reads!).
- **🎉 Year in Review:** A swipeable, Wrapped-style recap of your reading year – books and pages, strongest month, reading streaks, favourite author and genre, 5-star books and a cover collage.
- **🖨️ PDF Report Export:** Generate and download beautiful PDF statistics of your reading year.
- **🌍 Multi-Language & Multi-User:** Full English and German UI support out of the box.
- **🏠 Households:** Run several separate libraries in one installation (e.g. for family and friends). Each household has its own books and shelves; a household can share its library so others can browse it (view only – reading status and ratings stay private).
- **💝 Wishlist:** Collect books you want to own or borrow, see the wishes of your household and of shared households, mark books from other libraries as "borrow?", and move a bought wish straight onto your shelf.
- **🎛️ Feature Switches:** Every user decides which parts of the app they need (authors, series, genres, statistics, calendar, quick log, book suggestion, wishlist) – turn off what you don't use.
- **🖨️ API:** Access Booktracker-Data via an API to integrate into your smarthome smoothly.

---

## Quick Start with Docker Hub (Recommended)

Create a `docker-compose.yml` file:

```yaml
services:
  booktracker:
    image: shadrasi/booktracker:latest
    container_name: booktracker
    restart: unless-stopped
    ports:
      - "8080:8080"
    environment:
      - TZ=Europe/Berlin
      - STORAGE_SECRET=change_me_to_a_long_random_string  # e.g. output of: openssl rand -hex 32
      - GOOGLE_API_KEY=optional_google_books_key
      ## Optional: user/group that should own ./data on the host (default 1000)
      # - PUID=1000
      # - PGID=1000
      ## Optional, if you use this to send a header to authenticate
      - BOOKTRACKER_API_KEY=change_me_to_a_long_random_string_too
    volumes:
      - ./data:/app/data

```

Run the container:

```bash
docker compose up -d

```

Open `http://YOUR_SERVER_IP:8080` in your browser and start tracking!

---

## Development & Building from Source

If you want to modify the code or build the image yourself:

**1. Clone the repository**

```bash
git clone https://github.com/Shad-Rasi/booktracker.git
cd booktracker

```

**2. Set up your environment**

```bash
cp .env.example .env
# Edit .env and fill in your STORAGE_SECRET and keys

```

**3. Run in Development Mode (Live Reload)**

```bash
docker compose -f docker-compose.dev.yml up

```

Or run locally without Docker:

```bash
pip install -r requirements.txt
RELOAD=true python main.py

```

**4. Run the tests**

The test suite lives in `tests/` and runs automatically for every pull request. To run it
yourself, see [tests/README.md](tests/README.md) — always in a fresh copy, never next to
your real `data/` folder.

---

## ⚙️ Configuration

All configuration is handled via environment variables (or your `.env` file):

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `STORAGE_SECRET` | Recommended | *auto-generated* | A long random string used to sign session data (e.g. `openssl rand -hex 32`). If unset, a random secret is generated once and stored in `data/.storage_secret`. |
| `GOOGLE_API_KEY` | No | *None* | Optional Google Books API key for higher rate limits during lookups. |
| `BOOKTRACKER_API_KEY` | No | *None* | Optional long random string used to authenticate you in the API |
| `TZ` | No | `UTC` | Timezone for accurate reading logs (e.g., `Europe/Berlin`). |
| `PORT` | No | `8080` | The internal port NiceGUI listens on. |
| `PUID` / `PGID` | No | `1000` | User/group ID the app runs as inside the container (it does **not** run as root). Set them to the owner of your `data` folder on the host. Existing data is handed over automatically on start. |
| `RELOAD` | No | `false` | Restart automatically on code changes. Only for development (`docker-compose.dev.yml` sets it). |

The image has a Docker `HEALTHCHECK` (endpoint `/health`), so `docker ps` shows whether Booktracker is actually responding.

---

## 🔐 Security Notes

Booktracker has **no login of its own**. Anyone who can reach the web interface can see and change all data and switch between users.

- **Behind a reverse proxy (Authelia, Authentik, …):** The proxy's `Remote-User` header only *pre-selects* the matching Booktracker user. The app trusts this header from every client, so **port 8080 must only be reachable through the proxy**, never directly. With Docker, do not publish the port to the outside (remove `ports:` or bind it to localhost, e.g. `"127.0.0.1:8080:8080"`) and let the proxy reach the container over a Docker network.
- **Without a proxy:** Only run Booktracker in a trusted home network or behind a VPN.
- **Households are not a security boundary:** They keep libraries apart for convenience. Anyone with access to the app can still switch users and change household settings – the same trust model as above.
- **Camera / barcode scan:** Browsers only allow camera access over **HTTPS** (or on `localhost`). When you open Booktracker via `http://<IP>:8080`, the scan button is hidden and you type the ISBN instead.
- **API:** Disabled by default. When enabled in the settings it requires `BOOKTRACKER_API_KEY`.

---

## 🧰 Tech Stack

* **Frontend/Backend:** [NiceGUI](https://nicegui.io/) (Python-based Web UI Framework)
* **PDF Engine:** [WeasyPrint](https://weasyprint.org/) (Flawless HTML-to-PDF compilation)
* **Database:** SQLite (Lightweight, zero-administration, deeply embedded)
* **Barcode Scanner:** [html5-qrcode](https://github.com/mebjas/html5-qrcode) (Apache-2.0, shipped locally in `static/vendor/` – no third-party CDN)

---

## 📄 License

Distributed under the MIT License. See `LICENSE` for more information.


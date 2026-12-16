# UNIT3D Media Web UI

A web interface for searching UNIT3D-based trackers by media title and sending selected releases to qBittorrent. It uses TMDB to find titles and can optionally connect to Seerr.

## Requirements

- A running [qBittorrent](https://github.com/qbittorrent/qBittorrent) instance.
- An account on a [UNIT3D-based tracker](https://github.com/HDInnovations/UNIT3D) and an API key for it. Compatibility depends on the tracker’s API; trackers with heavily modified APIs may not work.
- **Optional:** A [Seerr](https://github.com/seerr-team/seerr) instance.
- A TMDB API key for title search.

## Setup

1. Clone this repository and move into its directory.
   
   ```bash
   git clone https://github.com/KostaLekos/UNIT3D-Downloader-WebUI
   ```
   ```bash
   cd UNIT3D-Downloader-WebUI
   ```
   
3. Add your configuration and secrets to `backend/secrets.json`.
4. Start the services:

   ```bash
   docker compose up -d
   ```

5. Open port 30401 on the machine this is running on (for most, enter localhost:30401 in your web browser).

To get a TMDB API key, create or sign in to a TMDB account, open your account settings, choose API, and follow the application registration steps. The [TMDB API guide](https://developer.themoviedb.org/docs/getting-started) has details. Use the key in the field expected by `backend/secrets.json`.

## Using the web UI

Use the TMDB search on the right to find a movie or show. Selecting a result searches the configured tracker for that title. You can also enter the URL of a specific media page on the tracker to look it up directly.

## Responsible use

This project is intended only for trackers offering public-domain media. Do not use it to access, download, or share copyrighted material without authorization. The project does not condone copyright infringement.

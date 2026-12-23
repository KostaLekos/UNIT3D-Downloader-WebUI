#!/usr/bin/env python3
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
import requests

from torrent_hash import record_hash


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value

QBIT_URL = require_env("QBIT_URL")
QBIT_USERNAME = require_env("QBIT_USER")
QBIT_PASSWORD = require_env("QBIT_PASS")


CATEGORIES = {
    "show": "Shows",
    "anime": "Anime Shows",
    "movie": "Movies",
    "anime_movie": "Anime Movies",
    "bluray": "Blu-ray",
}

def usage():
    print(
        "Usage: python torrent_downloader.py TORRENT_FILE TYPE [NAME] [SEASON]\n"
        "Types: show, anime, movie, anime_movie, bluray\n"
        "For show/anime, provide NAME and SEASON (a number or 'special').",
        file=sys.stderr,
    )
    sys.exit(2)

def safe_name(value):
    # Prevent names from creating unintended directories.
    value = value.strip()
    if not value or value in {".", ".."} or "/" in value or "\\" in value:
        raise ValueError("NAME must be non-empty and cannot contain path separators.")
    return value

def main():
    if len(sys.argv) not in (3, 5):
        usage()

    torrent_file = Path(sys.argv[1])
    raw_type = sys.argv[2].strip().lower().replace(" ", "_")
    torrent_type = re.sub(r"_+", "_", raw_type)

    if torrent_type not in CATEGORIES:
        raise ValueError(f"Unknown type: {sys.argv[2]!r}")

    base_url = QBIT_URL.rstrip("/")
    username = QBIT_USERNAME
    password = QBIT_PASSWORD

    is_series = torrent_type in {"show", "anime"}
    if is_series != (len(sys.argv) == 5):
        usage()
    if not torrent_file.is_file():
        raise FileNotFoundError(f"Torrent file not found: {torrent_file}")

    # Require HTTPS for non-local hosts to avoid sending credentials in cleartext.
    parsed = urlparse(base_url)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use HTTPS for QBIT_URL unless connecting to localhost.")

    category = CATEGORIES[torrent_type]
    data = {
        "category": category,
        "autoTMM": "false" if is_series else "true",
    }

    if is_series:
        name = safe_name(sys.argv[3])
        season = sys.argv[4].strip().lower()
        if season == "special":
            folder = "Specials"
        elif season.isdigit() and int(season) > 0:
            folder = f"S{int(season)}"
        else:
            raise ValueError("SEASON must be a positive number or 'special'.")

        section = "anime" if torrent_type == "anime" else "shows"
        data["savepath"] = f"/data/jellyfin/{section}/{name}/{folder}"

    session = requests.Session()
    try:
        login = session.post(
            f"{base_url}/api/v2/auth/login",
            data={"username": username, "password": password},
            timeout=30,
        )
        login.raise_for_status()

        if login.status_code not in (200, 204) or (
            login.status_code == 200 and login.text.strip() != "Ok."
        ):
            raise RuntimeError(
                f"Login was rejected: HTTP {login.status_code}, response {login.text!r}"
            )

        with torrent_file.open("rb") as torrent:
            response = session.post(
                f"{base_url}/api/v2/torrents/add",
                data=data,
                files={"torrents": (torrent_file.name, torrent, "application/x-bittorrent")},
                timeout=120,
            )

        response.raise_for_status()

        try:
            result = response.json()
        except ValueError:
            result = None

        if isinstance(result, dict) and "success_count" in result:
            if result.get("failure_count", 0) > 0 or result["success_count"] == 0:
                raise RuntimeError(f"qBittorrent did not add the torrent: {result}")
        elif response.text.strip() != "Ok.":
            raise RuntimeError(f"Unexpected response from qBittorrent: {response.text!r}")
    finally:
        try:
            record_hash(torrent_file)
        except (OSError, ValueError):
            pass
        torrent_file.unlink()

    print(f"Added {torrent_file.name} to category {category!r} and deleted the torrent file.")

if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, requests.RequestException, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


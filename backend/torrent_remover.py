#!/usr/bin/env python3
import re
import sys
from pathlib import Path

import requests
from torrent_picker import (
    QBIT_PASSWORD,
    QBIT_URL,
    QBIT_USERNAME,
    TORRENT_CACHE_DIR,
    bencode_info_hash,
    cached_info_hash,
)


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"\d+", sys.argv[1]):
        raise ValueError("Usage: torrent_remover.py TORRENT_ID")

    torrent_id = sys.argv[1]
    info_hash = cached_info_hash(torrent_id)

    if not info_hash:
        torrent_file = TORRENT_CACHE_DIR / f"{torrent_id}.torrent"
        if torrent_file.is_file():
            info_hash = bencode_info_hash(torrent_file.read_bytes())

    if not info_hash:
        raise ValueError(
            "No info hash is cached for this torrent; it can only be "
            "removed if it was added to qBittorrent through this site."
        )

    with requests.Session() as session:
        login = session.post(
            f"{QBIT_URL.rstrip('/')}/api/v2/auth/login",
            data={"username": QBIT_USERNAME, "password": QBIT_PASSWORD},
            timeout=30,
        )
        login.raise_for_status()

        if login.status_code not in (200, 204) or (
            login.status_code == 200 and login.text.strip() != "Ok."
        ):
            raise RuntimeError(
                f"qBittorrent login rejected: HTTP {login.status_code}"
            )

        response = session.post(
            f"{QBIT_URL.rstrip('/')}/api/v2/torrents/delete",
            data={"hashes": info_hash, "deleteFiles": "true"},
            timeout=30,
        )
        response.raise_for_status()

    print("Removed torrent and its content files from qBittorrent.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, requests.RequestException) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)


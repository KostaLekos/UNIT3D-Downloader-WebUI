#!/usr/bin/env python3
import re
import sys
from pathlib import Path

import requests

import library_map
import qbittorrent

CACHE_DIR = Path(__file__).resolve().parent / ".torrent_cache"


def clear_cached_data(torrent_id):
    """Delete every cached file held for one torrent."""
    cleared = []

    for name in (f"{torrent_id}.json", f"{torrent_id}.torrent"):
        try:
            (CACHE_DIR / name).unlink()
            cleared.append(name)
        except FileNotFoundError:
            continue
        except OSError as error:
            print(f"Could not clear {name}: {error}", file=sys.stderr)

    return cleared


def main():
    argv = sys.argv[1:]

    if not argv or not re.fullmatch(r"\d+", argv[0]):
        raise ValueError("Usage: torrent_remover.py TORRENT_ID")

    torrent_id = argv[0]

    index = qbittorrent.index_by_torrent_id(qbittorrent.all_torrents())
    entry = index.get(torrent_id)

    messages = []

    if entry and entry.get("hash"):
        qbittorrent.delete_torrent(entry["hash"])
        messages.append("Removed the torrent and its content files from qBittorrent.")
    else:
        messages.append("The torrent was not in qBittorrent.")

    db = library_map.connect()
    units = library_map.delete_units_for_torrent(db, int(torrent_id))
    if units:
        messages.append(f"Dropped {units} library record(s) credited to it.")

    cleared = clear_cached_data(torrent_id)
    if cleared:
        messages.append(f"Deleted cached data: {', '.join(cleared)}.")

    print(" ".join(messages))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, requests.RequestException) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)

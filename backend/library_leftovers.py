#!/usr/bin/env python3
"""Page through library content other than the queried item's own torrents.

Serves the web UI's other-sources block. Only the local library map and qBittorrent
are read, so moving between pages costs no tracker request.
"""
import json
import sqlite3
import sys

import requests

import library_map
import qbittorrent


def leftover_rows(db, current_tmdb_id, qbit_index, offset=0, limit=None):
    """Build the other-sources rows for every item except the queried one.

    A torrent the tracker no longer lists, or an individual episode a season pack
    replaced, is deprecated; library content no tracker torrent supplied came from
    another source. Rows are ordered by item, kind, season, episode, so paging
    stays stable and an item's rows stay together.
    """
    rows = []
    total = 0

    for unit in library_map.all_units(db):
        if int(unit["tmdb_id"]) == current_tmdb_id:
            continue

        state = (
            "external"
            if unit["source"] == library_map.SOURCE_EXTERNAL
            else "deprecated"
        )
        individual_episode = unit["season"] > 0 and unit["episode"] > 0

        if not (state == "external" or individual_episode or unit["superseded"]):
            continue

        torrent_id = str(unit["torrent_id"]) if unit["torrent_id"] else None

        if total >= offset and (limit is None or len(rows) < limit):
            rows.append({
                "tmdbId": unit["tmdb_id"],
                "itemName": unit.get("item_name") or f"TMDB {unit['tmdb_id']}",
                "kind": unit["kind"],
                "season": unit["season"],
                "episode": unit["episode"],
                "unitKey": library_map.unit_key(
                    unit["tmdb_id"], unit["kind"], unit["season"], unit["episode"]
                ),
                "label": unit["label"],
                "id": torrent_id,
                "name": unit.get("torrent_name") or "",
                "state": state,
                "superseded": bool(unit["superseded"]),
                "inQbittorrent": bool(qbit_index and torrent_id in qbit_index),
                "removeUrl": (
                    f"/qbit-torrents/{torrent_id}"
                    if torrent_id
                    else "/library-items"
                    f"?tmdbId={unit['tmdb_id']}&kind={unit['kind']}"
                    f"&season={unit['season']}&episode={unit['episode']}"
                ),
                "checkUrl": (
                    f"/library-items?tmdbId={unit['tmdb_id']}"
                    f"&kind={unit['kind']}&season={unit['season']}"
                    f"&episode={unit['episode']}"
                ),
            })

        total += 1

    return rows, total


def qbit_torrent_index():
    """Return {torrent id: qBittorrent entry}, or None when qBittorrent is unreachable."""
    try:
        entries = qbittorrent.all_torrents()
        return qbittorrent.index_by_torrent_id(entries)
    except (requests.RequestException, RuntimeError, OSError) as error:
        # Rows still page fine; they simply carry no "already in qBittorrent" notice.
        print(f"qBittorrent check failed: {error}", file=sys.stderr)
        return None


def main():
    argv = sys.argv[1:]

    if len(argv) != 3 or not argv[0].isdigit() or not argv[1].isdigit():
        raise ValueError("Usage: library_leftovers.py TMDB_ID OFFSET SIZE")

    if argv[2] == "all":
        limit = None
    elif argv[2].isdigit():
        limit = int(argv[2])
    else:
        raise ValueError("SIZE must be a number of rows or 'all'.")

    tmdb_id = int(argv[0])
    offset = int(argv[1])

    db = library_map.connect()
    rows, total = leftover_rows(db, tmdb_id, qbit_torrent_index(), offset, limit)

    print(json.dumps({
        "rows": rows,
        "total": total,
        "offset": offset,
        "size": "all" if limit is None else limit,
    }, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, json.JSONDecodeError, sqlite3.Error) as error:
        sys.exit(f"{type(error).__name__}: {error}")

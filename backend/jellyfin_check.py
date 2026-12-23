#!/usr/bin/env python3
"""Re-check one stored library record against the media library and qBittorrent."""
import json
import sys

import requests

import jellyfin_client
import library_map
import qbittorrent


def main():
    argv = sys.argv[1:]

    if len(argv) != 4 or not argv[0].isdigit():
        raise ValueError("Usage: jellyfin_check.py TMDB_ID KIND SEASON EPISODE")

    tmdb_id = int(argv[0])
    kind = argv[1]
    season = int(argv[2])
    episode = int(argv[3])

    if kind not in {"movie", "show"}:
        raise ValueError("KIND must be movie or show.")

    result = {
        "stillPresent": False,
        "inQbittorrent": None,
        "cleared": False,
        "message": "",
    }

    db = library_map.connect()
    unit = library_map.find_unit(db, tmdb_id, kind, season, episode)

    if not unit:
        result["message"] = "There is no stored record for that item."
        print(json.dumps(result, ensure_ascii=False))
        return

    _, item = jellyfin_client.find_item(kind, tmdb_id)

    if not item:
        dropped = library_map.drop_item(db, tmdb_id, kind)
        result["cleared"] = True
        result["message"] = (
            "That item is no longer in the media library, so its "
            f"{dropped} stored record(s) were cleared. Any files left on disk "
            "must still be deleted by hand."
        )
        print(json.dumps(result, ensure_ascii=False))
        return

    seasons, episodes = jellyfin_client.child_units(kind, item["Id"])

    if (season, episode) not in jellyfin_client.unit_keys(kind, seasons, episodes):
        library_map.delete_unit(db, tmdb_id, kind, season, episode)
        result["cleared"] = True
        result["message"] = (
            f"{library_map.label(kind, season, episode)} is no longer in the media "
            "library, so its stored record was cleared."
        )
        print(json.dumps(result, ensure_ascii=False))
        return

    result["stillPresent"] = True
    label = library_map.label(kind, season, episode)
    name = (item.get("Name") or "").strip()

    if unit["torrent_id"]:
        qbit_index = qbittorrent.index_by_torrent_id(qbittorrent.all_torrents())
        entry = qbit_index.get(str(unit["torrent_id"]))
        result["inQbittorrent"] = bool(entry)

        if entry:
            result["message"] = (
                f"{name} · {label} is still in the media library, and torrent "
                f"{unit['torrent_id']} is in qBittorrent now. Its remove button is "
                "the only thing here that deletes downloaded files."
            )
        else:
            result["message"] = (
                f"{name} · {label} is still in the media library, and torrent "
                f"{unit['torrent_id']} supplied it, but that torrent is not in qBittorrent "
                "any more. Nothing here can delete the files; delete them by hand if you "
                "want this entry to go away from the library."
            )
    else:
        result["message"] = (
            f"{name} · {label} is still in the media library and no torrent from this "
            "tracker supplied it, so it came from elsewhere. Nothing here can delete it; "
            "delete the files by hand if you want."
        )

    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, requests.RequestException, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)

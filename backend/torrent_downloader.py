#!/usr/bin/env python3
import re
import sys
from pathlib import Path

import requests

import library_map
import qbittorrent
from torrent_hash import record_hash


CATEGORIES = {
    "show": "Shows",
    "anime": "Anime Shows",
    "movie": "Movies",
    "anime_movie": "Anime Movies",
    "bluray": "Blu-ray",
}

UNIT_KEY = re.compile(r"(movie|season|special|episode)-(\d+)-(\d+)")


def usage():
    print(
        "Usage: python torrent_downloader.py TORRENT_FILE TYPE "
        "[--name NAME] [--season SEASON] [--item 2.TMDB_ID] "
        "[--unit UNIT_KEY] [--title TITLE]\n"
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


def parse_args(argv):
    """Return the torrent path, type, and the optional download details."""
    if len(argv) < 2 or argv[0].startswith("--"):
        usage()

    options = {}
    index = 2
    while index < len(argv):
        flag = argv[index]
        if not flag.startswith("--") or index + 1 >= len(argv):
            usage()
        options[flag[2:]] = argv[index + 1]
        index += 2

    return argv[0], argv[1], options


def parse_unit(value):
    match = UNIT_KEY.fullmatch(value)
    if not match:
        raise ValueError("UNIT must look like season-3-0 or episode-2-5.")
    return int(match.group(2)), int(match.group(3))


def main():
    torrent_arg, type_arg, options = parse_args(sys.argv[1:])

    torrent_file = Path(torrent_arg)
    raw_type = type_arg.strip().lower().replace(" ", "_")
    torrent_type = re.sub(r"_+", "_", raw_type)

    if torrent_type not in CATEGORIES:
        raise ValueError(f"Unknown type: {type_arg!r}")

    is_series = torrent_type in {"show", "anime"}

    name = options.get("name")
    season = options.get("season")

    if is_series and (not name or not season):
        usage()
    if not torrent_file.is_file():
        raise FileNotFoundError(f"Torrent file not found: {torrent_file}")

    category = CATEGORIES[torrent_type]
    data = {
        "category": category,
        "autoTMM": "false" if is_series else "true",
    }

    if is_series:
        name = safe_name(name)
        season = season.strip().lower()
        if season == "special":
            folder = "Specials"
        elif season.isdigit() and int(season) > 0:
            folder = f"S{int(season)}"
        else:
            raise ValueError("SEASON must be a positive number or 'special'.")

        section = "anime" if torrent_type == "anime" else "shows"
        data["savepath"] = f"/data/jellyfin/{section}/{name}/{folder}"

    session, base_url = qbittorrent.login()

    info_hash = None
    try:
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
            info_hash = record_hash(torrent_file)
        except (OSError, ValueError):
            pass
        torrent_file.unlink()

    record_library_unit(torrent_arg, torrent_type, options, info_hash)

    print(f"Added {torrent_file.name} to category {category!r} and deleted the torrent file.")


def record_library_unit(torrent_arg, torrent_type, options, info_hash):
    """Note which tracker torrent supplied which library unit."""
    item = options.get("item")
    unit = options.get("unit")

    if not item or not unit:
        return

    if not re.fullmatch(r"[12]\.\d+", item):
        raise ValueError("ITEM must look like 2.57041.")

    kind, raw_tmdb_id = item.split(".", 1)
    kind = "movie" if kind == "1" else "show"

    season, episode = parse_unit(unit)

    if torrent_arg.endswith(".torrent"):
        torrent_stem = Path(torrent_arg).stem
    else:
        torrent_stem = ""

    if not torrent_stem.isdigit():
        return

    db = library_map.connect()
    library_map.record_unit(
        db,
        int(raw_tmdb_id),
        kind,
        season,
        episode,
        torrent_id=int(torrent_stem),
        torrent_name=options.get("title"),
        info_hash=info_hash,
    )


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, requests.RequestException, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

#!/usr/bin/env python3

import os
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse
import requests

from torrent_hash import bencode_info_hash
from torrent_grader import grade_and_cache


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value

TRACKER_URL = require_env("TRACKER_URL")
BASE_URL = f"https://{TRACKER_URL}/torrents/"
TORRENT_LISTER_SCRIPT = Path(__file__).resolve().parent / "torrent_lister.py"
TORRENT_GRADER_SCRIPT = Path(__file__).resolve().parent / "torrent_grader.py"

TMDB_READ_ACCESS_TOKEN = require_env("TMDB_READ_ACCESS_TOKEN")

TORRENT_CACHE_DIR = Path(__file__).resolve().parent / ".torrent_cache"

# Bump when grading changes so stale entries are re-graded.
# Keep in sync with CACHE_VERSION in torrent_grader.py.
CACHE_VERSION = 1
QBIT_URL = require_env("QBIT_URL")
QBIT_USERNAME = require_env("QBIT_USER")
QBIT_PASSWORD = require_env("QBIT_PASS")

# Tracker-request pacing, measured from request start to request start:
# at most ~28 tracker requests per minute. Response latency is not added
# to the gap, so slow responses don't waste rate-limit budget.
MIN_SECONDS_BETWEEN_RUNS = 2.1
last_run_time = 0.0


def wait_for_api_slot():
    """Wait as needed to stay under 30 tracker requests per minute."""
    if last_run_time:
        wait = MIN_SECONDS_BETWEEN_RUNS - (time.monotonic() - last_run_time)
        if wait > 0:
            time.sleep(wait)


def mark_api_request():
    global last_run_time
    last_run_time = time.monotonic()


def run_script(script, argument):
    """Run a neighboring script, spacing API-using runs."""
    wait_for_api_slot()
    mark_api_request()

    result = subprocess.run(
        [sys.executable, str(script), str(argument)],
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"{script.name} failed for {argument}: {detail}")

    return result.stdout


def parse_link(value):
    """Return ('similar', item_id) or ('torrent', torrent_id)."""

    # Accept a bare similar-page code, such as 1.155 or 2.155.
    if re.fullmatch(r"[12]\.\d+", value):
        return "similar", value

    # Accept a domain and path without a scheme.
    if value.lower().startswith(f"{TRACKER_URL}/"):
        value = "https://" + value

    parsed = urlparse(value)

    if (
        parsed.scheme not in {"http", "https"}
        or parsed.netloc.lower() != TRACKER_URL
    ):
        raise ValueError(
            "Provide tracker torrent URL or a similar-page code like 1.155."
        )

    parts = [part for part in parsed.path.split("/") if part]

    if len(parts) == 3 and parts[:2] == ["torrents", "similar"]:
        item_id = parts[2]
        if re.fullmatch(r"[12]\.\d+", item_id):
            return "similar", item_id
        raise ValueError(
            "Similar-page ID must look like 1.TMDB_ID or 2.TMDB_ID."
        )

    if len(parts) == 2 and parts[0] == "torrents" and parts[1].isdigit():
        return "torrent", parts[1]

    raise ValueError(
        "Expected /torrents/similar/1.TMDB_ID, "
        "/torrents/similar/2.TMDB_ID, a torrent URL, "
        "or a bare code like 1.155."
    )


def get_tmdb_name(item_id):
    """Fetch a movie or TV show title from TMDB."""
    if (
        not TMDB_READ_ACCESS_TOKEN
        or TMDB_READ_ACCESS_TOKEN == "your_tmdb_read_access_token_here"
    ):
        raise ValueError(
            "Set your TMDB Read Access Token in TMDB_READ_ACCESS_TOKEN."
        )

    kind, tmdb_id = item_id.split(".", 1)
    endpoint_type = "movie" if kind == "1" else "tv"

    response = requests.get(
        f"https://api.themoviedb.org/3/{endpoint_type}/{tmdb_id}",
        headers={
            "Authorization": f"Bearer {TMDB_READ_ACCESS_TOKEN}",
            "Accept": "application/json",
        },
        timeout=30,
    )
    response.raise_for_status()

    data = response.json()
    return data.get("title") or data.get("name") or f"TMDB ID {tmdb_id}"


def parse_torrent_lister_output(text):
    """Return item type, categories, and torrent titles from lister JSON."""
    start = text.find("{")
    if start < 0:
        raise ValueError("torrent_lister.py did not output a JSON object.")

    data = json.loads(text[start:])

    item_type = data.get("type")
    if item_type not in {"movie", "show"}:
        raise ValueError("Unexpected or missing item type in torrent_lister.py output.")

    torrent_names = {
        str(torrent_id): str(title)
        for torrent_id, title in data.get("torrent_names", {}).items()
    }

    attributes = {
        str(torrent_id): attrs
        for torrent_id, attrs in data.get("attributes", {}).items()
        if isinstance(attrs, dict)
    }

    if item_type == "movie":
        categories = {
            "Movie": {
                "torrent_ids": list(dict.fromkeys(
                    str(tid) for tid in data.get("torrent_ids", [])
                ))
            }
        }
    else:
        categories = {}

        for parent, children in data.get("seasons", {}).items():
            if not isinstance(children, dict):
                # Backward compatibility with the old flat category format.
                categories[str(parent)] = {
                    "torrent_ids": list(dict.fromkeys(
                        str(tid) for tid in children
                    ))
                }
                continue

            categories[str(parent)] = {
                str(child): list(dict.fromkeys(
                    str(tid) for tid in torrent_ids
                ))
                for child, torrent_ids in children.items()
            }

    return item_type, categories, torrent_names, attributes


def ranking_key(item, item_attributes):
    """Order by grade, then by how proven the release is, then by id."""
    attributes = item_attributes.get(item["id"], {})
    return (
        -item["grade"],
        -int(attributes.get("times_completed") or 0),
        -int(attributes.get("seeders") or 0),
        item["id"],
    )


def load_cached_grade(torrent_id):
    """Return (grade, info) from a valid cache entry, or None."""
    if not re.fullmatch(r"\d+", torrent_id):
        return None

    cache_file = TORRENT_CACHE_DIR / f"{torrent_id}.json"
    try:
        entry = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if entry.get("v") != CACHE_VERSION:
        return None

    grade = entry.get("grade")
    info = entry.get("info")
    if (
        not isinstance(grade, (int, float))
        or not isinstance(info, str)
        or not info
    ):
        return None

    return grade, info


def category_for_input(value, categories):
    """Resolve a movie selection, season number, or special number."""
    value = value.strip()

    if "Movie" in categories and value == "1":
        return "Movie"

    if re.fullmatch(r"\d+\*", value):
        return f"Special {value[:-1]}"

    if re.fullmatch(r"\d+", value):
        return f"Season {value}"

    return None


def cached_info_hash(torrent_id):
    """Return the info-hash recorded when the torrent file was fetched."""
    if not re.fullmatch(r"\d+", torrent_id):
        return None

    cache_file = TORRENT_CACHE_DIR / f"{torrent_id}.json"
    try:
        entry = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    info_hash = entry.get("hash")
    if isinstance(info_hash, str) and re.fullmatch(r"[0-9a-f]{40}", info_hash):
        return info_hash
    return None


def check_qbittorrent(torrent_ids):
    """Return {torrent_id: bool or None} using info-hashes from the cache.

    A hash is stored in a torrent's cache entry when its .torrent file is
    fetched (download or torrent-file routes); never-fetched torrents
    report None. Listing no longer downloads torrent files.
    """
    statuses = {str(tid): None for tid in torrent_ids}

    if not QBIT_URL or not QBIT_USERNAME or not QBIT_PASSWORD:
        print(
            "qBittorrent check skipped: set QBIT_URL, QBIT_USERNAME, "
            "and QBIT_PASSWORD.",
            file=sys.stderr,
        )
        return statuses

    session = requests.Session()
    login = session.post(
        f"{QBIT_URL}/api/v2/auth/login",
        data={"username": QBIT_USERNAME, "password": QBIT_PASSWORD},
        timeout=30,
    )
    login.raise_for_status()

    if login.status_code not in (200, 204) or (
        login.status_code == 200 and login.text.strip() != "Ok."
    ):
        raise RuntimeError(
            f"qBittorrent login was rejected: "
            f"HTTP {login.status_code}, response {login.text!r}"
        )

    existing = session.get(
        f"{QBIT_URL}/api/v2/torrents/info",
        timeout=30,
    )
    existing.raise_for_status()
    existing_hashes = {
        item["hash"].lower()
        for item in existing.json()
        if item.get("hash")
    }

    for torrent_id in statuses:
        info_hash = cached_info_hash(torrent_id)
        if info_hash:
            statuses[torrent_id] = info_hash in existing_hashes

    return statuses


def mini_shell(categories, graded_torrents):
    print("\nTorrent list: enter a season number (e.g. 3),")
    print("a special number with * (e.g. 10*), or 'e'/'exit' to close.")
    if "Movie" in categories:
        print("For a movie, enter 1.")

    while True:
        try:
            selection = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if selection.lower() in {"e", "exit"}:
            break

        if "Movie" in categories and selection == "1":
            parent = "Movie"
            child = None
        elif re.fullmatch(r"\d+\*", selection):
            parent = "Specials"
            child = f"Special {selection[:-1]}"
        elif re.fullmatch(r"\d+", selection):
            parent = f"Season {selection}"
            child = None
        else:
            print("Enter a season number, a special number followed by *, or 'e' to exit.")
            continue

        if parent not in categories:
            print(f"{parent} was not found.")
            continue

        parent_categories = categories[parent]

        if isinstance(parent_categories, dict):
            if child is None:
                print(f"\nSubcategories for {parent}:")
                for name in parent_categories:
                    print(f"  {name}")
                print("Enter a subcategory name, or 'e' to return.")
                child = input("> ").strip()

                if child.lower() in {"e", "exit"}:
                    continue

            if child not in parent_categories:
                print(f"{child} was not found under {parent}.")
                continue

            torrent_ids = parent_categories[child]
            display_name = f"{parent} — {child}"
        else:
            torrent_ids = parent_categories["torrent_ids"]
            display_name = parent

        ranked = sorted(
            (
                (grade, torrent_id, info_output)
                for torrent_id, (grade, info_output) in graded_torrents.items()
                if torrent_id in torrent_ids
            ),
            key=lambda item: (-item[0], item[1]),
        )

        if not ranked:
            print(f"No torrents in {display_name} could be graded.")
            continue

        print(f"\nAll {len(ranked)} torrents for {display_name}, ordered by grade:")
        for rank, (grade, torrent_id, info_output) in enumerate(ranked, start=1):
            print(f"\n{rank}. {BASE_URL}{torrent_id} ({grade:.1f}/100)")
            print(info_output.rstrip())


def extract_name_and_season(text):
    name_match = re.search(
        r"(?im)^\s*(?:title|name)\s*:\s*(.+?)\s*$",
        text,
    )
    season_match = re.search(
        r"(?im)^\s*season\s*:\s*(\d+)\s*$",
        text,
    )

    return (
        name_match.group(1).strip() if name_match else None,
        season_match.group(1) if season_match else None,
    )


def main():
    if len(sys.argv) != 2:
        sys.exit(f"Usage: {Path(sys.argv[0]).name} TRACKER_SIMILAR_URL")

    try:
        page_type, identifier = parse_link(sys.argv[1])

        # A direct torrent URL still returns its grader output as plain text,
        # wrapped in JSON for the website.
        if page_type == "torrent":
            cached = load_cached_grade(identifier)
            if cached:
                output = cached[1]
            else:
                output = run_script(TORRENT_GRADER_SCRIPT, identifier)
            name, season = extract_name_and_season(output)

            print(json.dumps({
                "mode": "text",
                "text": output,
                "downloadUrl": f"/download/{identifier}",
                "name": name,
                "season": season,
            }))
            return

        item_type, categories, torrent_names, item_attributes = (
            parse_torrent_lister_output(
                run_script(TORRENT_LISTER_SCRIPT, identifier)
            )
        )
        item_name = get_tmdb_name(identifier)

        all_torrent_ids = set()

        for parent, children in categories.items():
            if isinstance(children, dict):
                for child_torrents in children.values():
                    all_torrent_ids.update(child_torrents)
            else:
                all_torrent_ids.update(children["torrent_ids"])

        graded_torrents = {}

        for parent, children in categories.items():
            if isinstance(children, dict):
                groups = children.items()
            else:
                groups = [(None, children["torrent_ids"])]

            for child, torrent_ids in groups:
                for torrent_id in torrent_ids:
                    if torrent_id in graded_torrents:
                        continue

                    cached = load_cached_grade(torrent_id)
                    if cached:
                        grade, info_output = cached
                    else:
                        attributes = item_attributes.get(torrent_id)
                        try:
                            if not attributes:
                                raise RuntimeError(
                                    "the listing response carries no attributes "
                                    "for this torrent"
                                )
                            grade, info_output = grade_and_cache(
                                torrent_id, attributes
                            )
                        except (RuntimeError, ValueError, TypeError, KeyError) as error:
                            print(
                                f"Skipping torrent {torrent_id}: {error}",
                                file=sys.stderr,
                            )
                            continue

                    graded_torrents[torrent_id] = {
                        "grade": grade,
                        "info": info_output,
                    }

        qbit_status = check_qbittorrent(all_torrent_ids)

        category_results = []

        for parent, children in categories.items():
            if isinstance(children, dict):
                subcategories = []

                for child, torrent_ids in children.items():
                    ranked = [
                        {
                            "id": torrent_id,
                            "name": torrent_names.get(torrent_id, f"Torrent {torrent_id}"),
                            "url": f"{BASE_URL}{torrent_id}",
                            "grade": graded_torrents[torrent_id]["grade"],
                            "info": graded_torrents[torrent_id]["info"],
                            "downloadUrl": f"/download/{torrent_id}",
                            "inQbittorrent": qbit_status.get(torrent_id),
                        }
                        for torrent_id in torrent_ids
                        if torrent_id in graded_torrents
                    ]

                    ranked.sort(key=lambda item: ranking_key(item, item_attributes))

                    subcategories.append({
                        "name": child,
                        "torrents": ranked,
                    })

                category_results.append({
                    "name": parent,
                    "subcategories": subcategories,
                })
            else:
                torrent_ids = children["torrent_ids"]
                ranked = [
                    {
                        "id": torrent_id,
                        "name": torrent_names.get(torrent_id, f"Torrent {torrent_id}"),
                        "url": f"{BASE_URL}{torrent_id}",
                        "grade": graded_torrents[torrent_id]["grade"],
                        "info": graded_torrents[torrent_id]["info"],
                        "downloadUrl": f"/download/{torrent_id}",
                        "inQbittorrent": qbit_status.get(torrent_id),
                    }
                    for torrent_id in torrent_ids
                    if torrent_id in graded_torrents
                ]

                ranked.sort(key=lambda item: ranking_key(item, item_attributes))

                category_results.append({
                    "name": parent,
                    "torrents": ranked,
                })

        print(json.dumps({
            "mode": "listing",
            "name": item_name,
            "type": item_type.title(),
            "totalTorrents": len(all_torrent_ids),
            "categories": category_results,
        }))

    except (
        ValueError,
        RuntimeError,
        json.JSONDecodeError,
        requests.RequestException,
    ) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()

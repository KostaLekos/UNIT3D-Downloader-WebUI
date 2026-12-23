#!/usr/bin/env python3

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests

import api_pacing
import library_map
import qbittorrent
from torrent_hash import bencode_info_hash
from torrent_grader import grade_and_cache, merge_cache_entry, read_cache_entry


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


def run_script(script, argument):
    """Run a neighboring script, spacing API-using runs."""
    api_pacing.wait_for_api_slot()
    api_pacing.mark_api_request()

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


def category_children(children):
    """Return (subcategory name, torrent IDs) pairs for one category.

    A category holding a "torrent_ids" key is flat; any other key is a
    subcategory name, so the shape cannot be told apart by type alone.
    """
    if "torrent_ids" in children:
        return [(None, children["torrent_ids"])]

    return list(children.items())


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


LEFTOVER_LIMIT = 200


def cached_item_entries(item_id):
    """Return cached grading entries stamped with the queried item."""
    entries = {}

    if not TORRENT_CACHE_DIR.is_dir():
        return entries

    for cache_file in TORRENT_CACHE_DIR.glob("*.json"):
        torrent_id = cache_file.stem
        if not re.fullmatch(r"\d+", torrent_id):
            continue
        entry = read_cache_entry(torrent_id)
        if entry.get("item") == item_id:
            entries[torrent_id] = entry

    return entries


def qbit_torrent_index():
    """Return {torrent id: qBittorrent entry}, or None when qBittorrent is unreachable."""
    try:
        entries = qbittorrent.all_torrents()
    except (requests.RequestException, RuntimeError, OSError) as error:
        print(f"qBittorrent check failed: {error}", file=sys.stderr)
        return None

    return qbittorrent.index_by_torrent_id(entries)


def pinned_rows(db, tmdb_id, kind, listed_ids, qbit_index, cached_entries):
    """Build the rows pinned above the listing for the queried item.

    A torrent the tracker no longer lists, or an individual episode a season
    pack replaced, is deprecated; library content no tracker torrent supplied
    came from another source.
    """
    rows = []
    credited = set()

    for unit in library_map.item_units(db, tmdb_id):
        torrent_id = str(unit["torrent_id"]) if unit["torrent_id"] else None
        if torrent_id and torrent_id in listed_ids and not unit["superseded"]:
            continue

        credited.add(torrent_id)

        entry = cached_entries.get(torrent_id, {}) if torrent_id else {}
        rows.append({
            "id": torrent_id,
            "name": entry.get("title") or unit.get("torrent_name") or f"Torrent {torrent_id}",
            "tmdbId": tmdb_id,
            "kind": unit["kind"],
            "season": unit["season"],
            "episode": unit["episode"],
            "unitKey": library_map.unit_key(
                tmdb_id, unit["kind"], unit["season"], unit["episode"]
            ),
            "label": unit["label"],
            "grade": entry.get("grade"),
            "info": entry.get("info") or "",
            "inQbittorrent": bool(qbit_index and torrent_id in qbit_index),
            "state": "deprecated" if torrent_id else "external",
            "removeUrl": f"/qbit-torrents/{torrent_id}" if torrent_id else None,
            "checkUrl": (
                f"/library-items?tmdbId={tmdb_id}"
                f"&kind={unit['kind']}&season={unit['season']}"
                f"&episode={unit['episode']}"
            ),
        })

    for torrent_id, entry in sorted(
        cached_entries.items(), key=lambda item: int(item[0]), reverse=True
    ):
        torrent_id = str(torrent_id)
        if torrent_id in listed_ids or torrent_id in credited:
            continue

        rows.append({
            "id": torrent_id,
            "name": entry.get("title") or f"Torrent {torrent_id}",
            "tmdbId": tmdb_id,
            "kind": kind,
            "unitKey": f"cache-{torrent_id}",
            "label": "",
            "grade": entry.get("grade"),
            "info": entry.get("info") or "",
            "inQbittorrent": bool(qbit_index and torrent_id in qbit_index),
            "state": "deprecated",
            "removeUrl": f"/qbit-torrents/{torrent_id}",
            "checkUrl": None,
        })

    rows.sort(key=lambda row: 0 if row["state"] == "deprecated" else 1)
    return rows


def leftover_rows(db, current_tmdb_id, qbit_index):
    """Build the leftovers panel that lists such rows for every other item."""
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

        total += 1
        torrent_id = str(unit["torrent_id"]) if unit["torrent_id"] else None

        if len(rows) < LEFTOVER_LIMIT:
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
                "removeUrl": f"/qbit-torrents/{torrent_id}" if torrent_id else None,
                "checkUrl": (
                    f"/library-items?tmdbId={unit['tmdb_id']}"
                    f"&kind={unit['kind']}&season={unit['season']}"
                    f"&episode={unit['episode']}"
                ),
                "superseded": bool(unit["superseded"]),
                "inQbittorrent": bool(qbit_index and torrent_id in qbit_index),
                "removeUrl": (
                    f"/qbit-torrents/{torrent_id}"
                    if torrent_id
                    else "/library-items"
                    f"?tmdbId={unit['tmdb_id']}&kind={unit['kind']}"
                    f"&season={unit['season']}&episode={unit['episode']}"
                ),
            })

    return rows, total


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


def item_identity(identifier):
    """Return (kind, TMDB id) for a similar-page code like 2.57041."""
    kind, tmdb_id = identifier.split(".", 1)
    return ("movie" if kind == "1" else "show"), int(tmdb_id)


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
        kind, tmdb_id = item_identity(identifier)

        all_torrent_ids = set()

        for children in categories.values():
            for _, torrent_ids in category_children(children):
                all_torrent_ids.update(torrent_ids)

        graded_torrents = {}
        skipped_grading = []

        for parent, children in categories.items():
            for child, torrent_ids in category_children(children):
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
                            skipped_grading.append((torrent_id, str(error)))
                            print(
                                f"Could not grade torrent {torrent_id} "
                                f"({child or parent}): {type(error).__name__}: {error}",
                                file=sys.stderr,
                            )
                            continue

                    graded_torrents[torrent_id] = {
                        "grade": grade,
                        "info": info_output,
                    }

                    merge_cache_entry(
                        torrent_id,
                        item=identifier,
                        title=torrent_names.get(torrent_id, ""),
                    )

        qbit_index = qbit_torrent_index()

        if qbit_index is None:
            print(
                "qBittorrent is unavailable, so every in-qBittorrent badge in this listing "
                "is unknown rather than false; check QBIT_URL, QBIT_USER, and QBIT_PASS.",
                file=sys.stderr,
            )

        def qbit_state(torrent_id):
            if qbit_index is None:
                return None
            return torrent_id in qbit_index

        db = library_map.connect()
        library_map.remember_item(db, tmdb_id, kind, item_name)

        cached_entries = cached_item_entries(identifier)

        category_results = []

        def ranked_torrents(torrent_ids):
            ranked = [
                {
                    "id": torrent_id,
                    "name": torrent_names.get(torrent_id, f"Torrent {torrent_id}"),
                    "url": f"{BASE_URL}{torrent_id}",
                    "grade": graded_torrents[torrent_id]["grade"],
                    "info": graded_torrents[torrent_id]["info"],
                    "downloadUrl": f"/download/{torrent_id}",
                    "inQbittorrent": qbit_state(torrent_id),
                }
                for torrent_id in torrent_ids
                if torrent_id in graded_torrents
            ]

            ranked.sort(key=lambda item: ranking_key(item, item_attributes))
            return ranked

        for parent, children in categories.items():
            groups = category_children(children)

            if groups and groups[0][0] is None:
                category_results.append({
                    "name": parent,
                    "torrents": ranked_torrents(groups[0][1]),
                })
                continue

            category_results.append({
                "name": parent,
                "subcategories": [
                    {"name": child, "torrents": ranked_torrents(torrent_ids)}
                    for child, torrent_ids in groups
                ],
            })

        pinned = pinned_rows(
            db, tmdb_id, kind, all_torrent_ids, qbit_index, cached_entries
        )
        leftovers, leftover_total = leftover_rows(db, tmdb_id, qbit_index)

        stored_units = db.execute("SELECT COUNT(*) FROM units").fetchone()[0]

        if skipped_grading:
            print(
                f"{len(skipped_grading)} torrent(s) could not be graded and are missing "
                f"from the listing: "
                + "; ".join(
                    f"{torrent_id}: {reason}" for torrent_id, reason in skipped_grading
                ),
                file=sys.stderr,
            )

        if not stored_units:
            print(
                "The library map holds no units, so nothing can be pinned as deprecated "
                "or from another source. Either the startup scan has not finished, or no "
                "media library section matches the names this site writes.",
                file=sys.stderr,
            )

        print(
            f"Listing summary for {identifier}: {len(all_torrent_ids)} torrent(s) listed, "
            f"{len(graded_torrents)} graded, {len(cached_entries)} cached under this "
            f"item, {len(pinned)} pinned row(s), {leftover_total} leftover row(s), "
            f"{stored_units} unit(s) stored overall, qBittorrent "
            f"{'available' if qbit_index is not None else 'unavailable'}.",
            file=sys.stderr,
        )

        print(json.dumps({
            "mode": "listing",
            "name": item_name,
            "type": item_type.title(),
            "totalTorrents": len(all_torrent_ids),
            "categories": category_results,
            "pinned": pinned,
            "leftovers": leftovers,
            "leftoverTotal": leftover_total,
        }, ensure_ascii=False))

    except (
        ValueError,
        RuntimeError,
        json.JSONDecodeError,
        requests.RequestException,
        sqlite3.Error,
    ) as error:
        sys.exit(f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    api_pacing.begin_query()
    try:
        main()
    finally:
        api_pacing.end_query()

#!/usr/bin/env python3
"""Map the media libraries to the tracker torrents that supplied their content."""
import os
import sqlite3
import sys
import time

import requests

import api_pacing
import jellyfin_client
import library_map
import qbittorrent
from torrent_lister import get_episodes, get_grouping_season, is_full_disc


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value


TRACKER_URL = require_env("TRACKER_URL")
TRACKER_API_KEY = require_env("TRACKER_API_KEY")


def tracker_filter(tmdb_id):
    """Fetch every tracker torrent for one TMDb ID, paced and query-aware."""
    while api_pacing.query_in_flight():
        time.sleep(1)

    api_pacing.wait_for_api_slot()
    api_pacing.mark_api_request()

    response = requests.get(
        f"https://{TRACKER_URL}/api/torrents/filter",
        headers={
            "Authorization": f"Bearer {TRACKER_API_KEY}",
            "Accept": "application/json",
        },
        params={"tmdbId": tmdb_id, "perPage": 1000},
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()

    if result.get("links", {}).get("next"):
        print(f"Warning: more tracker pages exist for TMDb ID {tmdb_id}.")

    rows = result.get("data", [])
    if isinstance(rows, dict):
        rows = [rows]
    return rows


def torrent_coverage(torrents, kind):
    """Map each library unit a torrent can supply to that torrent's ID."""
    coverage = {}

    for torrent in torrents:
        attrs = torrent.get("attributes") or {}
        if is_full_disc(attrs):
            continue

        torrent_id = str(torrent.get("id") or "")
        if not torrent_id:
            continue

        category = (attrs.get("category") or "").strip().casefold()
        if category not in {"movie", "tv"}:
            continue
        if kind == "movie" and category != "movie":
            continue
        if kind == "show" and category != "tv":
            continue

        if kind == "movie":
            pairs = [(0, 0)]
        else:
            episodes = get_episodes(attrs)
            season = get_grouping_season(attrs, episodes)
            if season is None:
                continue

            if len(episodes) == 1:
                episode_season, episode = next(iter(episodes))
                pairs = [(episode_season, episode), (episode_season, 0)]
            else:
                pairs = [(season, 0)] + [
                    (season, episode)
                    for episode_season, episode in episodes
                    if episode_season == season
                ]

        for pair in pairs:
            coverage.setdefault(pair, []).append(torrent_id)

    return coverage


def choose_torrent(coverage, pair, qbit_index):
    """Pick the candidate that is actually in qBittorrent.

    A candidate that qBittorrent does not list cannot have produced the files,
    so the unit is recorded as supplied from elsewhere.
    """
    for torrent_id in coverage.get(pair, []):
        entry = qbit_index.get(torrent_id)
        if entry and entry.get("hash"):
            return torrent_id, entry["hash"]

    return None, None


def units_to_record(kind, seasons, episodes):
    """Return the units worth recording for one item's library content."""
    if kind != "show":
        return [(0, 0)]

    units = [
        (int(season.get("IndexNumber") or 0), 0)
        for season in seasons
        if int(season.get("IndexNumber") or 0) > 0
    ]

    units.extend(
        (0, int(episode.get("IndexNumber") or 0))
        for episode in episodes
        if int(episode.get("ParentIndexNumber") or -1) == 0
        and int(episode.get("IndexNumber") or 0) > 0
    )

    return units


def main():
    if not api_pacing.begin_scan():
        print("A library scan is already running; skipping this one.")
        return

    try:
        db = library_map.connect()

        qbit_entries = qbittorrent.all_torrents()
        qbit_index = qbittorrent.index_by_torrent_id(qbit_entries)
        print(f"qBittorrent gave {len(qbit_index)} matchable torrents.")

        scanned = 0
        skipped_known = 0
        no_tmdb_id = 0
        no_tracker_torrents = 0
        external_units = 0
        tracker_units = 0
        pruned = 0
        present = set()

        for section in jellyfin_client.library_sections():
            kind = section["kind"]
            item_type = "Series" if kind == "show" else "Movie"

            items = jellyfin_client.paged_items(section["id"], item_type)
            seasons_all = (
                jellyfin_client.paged_items(section["id"], "Season")
                if kind == "show" else []
            )
            episodes_all = (
                jellyfin_client.paged_items(section["id"], "Episode")
                if kind == "show" else []
            )

            print(f"{section['name']} ({kind}): {len(items)} items.")

            for item in items:
                # Box sets carry a collection id instead of a work id.
                if (item.get("Type") or "").lower() != item_type.lower():
                    continue

                provider_ids = item.get("ProviderIds") or {}
                raw_tmdb_id = provider_ids.get("Tmdb")
                if not raw_tmdb_id or not str(raw_tmdb_id).isdigit():
                    no_tmdb_id += 1
                    continue

                tmdb_id = int(raw_tmdb_id)
                present.add((tmdb_id, kind))

                item_id = item.get("Id")
                item_seasons = [
                    season for season in seasons_all
                    if season.get("SeriesId") == item_id
                ]
                item_episodes = [
                    episode for episode in episodes_all
                    if episode.get("SeriesId") == item_id
                ]

                allowed = jellyfin_client.unit_keys(kind, item_seasons, item_episodes)
                pruned += len(library_map.prune_item(db, tmdb_id, kind, allowed))

                if library_map.known_item(db, tmdb_id, kind):
                    skipped_known += 1
                    continue

                try:
                    torrents = tracker_filter(tmdb_id)
                except (requests.RequestException, ValueError) as error:
                    print(
                        f"Tracker lookup failed for TMDb ID {tmdb_id} "
                        f"({item.get('Name')!r}): {error}",
                        file=sys.stderr,
                    )
                    continue

                if not torrents:
                    no_tracker_torrents += 1

                coverage = torrent_coverage(torrents, kind)
                torrent_names = {
                    str(torrent.get("id")): (torrent.get("attributes") or {}).get("name")
                    for torrent in torrents
                }

                library_map.remember_item(
                    db, tmdb_id, kind, (item.get("Name") or "").strip()
                )

                for season, episode in units_to_record(kind, item_seasons, item_episodes):
                    torrent_id, info_hash = choose_torrent(
                        coverage, (season, episode), qbit_index
                    )

                    library_map.record_unit(
                        db,
                        tmdb_id,
                        kind,
                        season,
                        episode,
                        torrent_id=int(torrent_id) if torrent_id else None,
                        torrent_name=torrent_names.get(torrent_id),
                        info_hash=info_hash,
                        source=(
                            library_map.SOURCE_TRACKER
                            if torrent_id
                            else library_map.SOURCE_EXTERNAL
                        ),
                    )

                    if torrent_id:
                        tracker_units += 1
                    else:
                        external_units += 1

                library_map.mark_scanned(db, tmdb_id, kind)
                scanned += 1
                api_pacing.touch_scan_lock()

                # A killed scan must not lose everything it already mapped.
                if scanned % 25 == 0:
                    library_map.checkpoint(db)
                    print(f"Scanned {scanned} items.")

        gone = library_map.prune_missing_items(db, present)
        library_map.checkpoint(db)

        print(
            f"Library scan finished: {scanned} item(s) scanned, {skipped_known} "
            f"already mapped, {tracker_units} unit(s) matched to tracker torrents, "
            f"{external_units} unit(s) from elsewhere, {pruned} obsolete unit(s) "
            f"pruned, {len(gone)} item(s) no longer in the library."
        )
        print(
            f"Scan diagnostics: {no_tmdb_id} item(s) had no TMDb id in the media "
            f"library metadata (rescan with the TMDb provider if that number is large), "
            f"{no_tracker_torrents} item(s) had no tracker torrents at all."
        )
    except (requests.RequestException, OSError, sqlite3.Error) as error:
        print(
            f"Library scan failed: {type(error).__name__}: {error}",
            file=sys.stderr,
        )
    finally:
        api_pacing.end_scan()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))

#!/usr/bin/env python3
"""Reads the media library over Jellyfin's API, shared by the scan and the recheck."""
import os
import sys

import requests

JELLYFIN_URL = os.environ.get("JELLYFIN_URL", "").strip().rstrip("/")
JELLYFIN_API_KEY = os.environ.get("JELLYFIN_API_KEY", "").strip()

LIBRARY_NAMES = {"Movies", "Anime Movies", "Shows", "Anime Shows"}
PAGE_SIZE = 500


def jellyfin_get(path, params):
    missing = [
        name
        for name, value in (("JELLYFIN_URL", JELLYFIN_URL), ("JELLYFIN_API_KEY", JELLYFIN_API_KEY))
        if not value
    ]
    if missing:
        raise RuntimeError(
            f"Missing or empty environment variable(s): {', '.join(missing)}. The "
            "media library integration needs both; add jellyfinURL and jellyfinApiKey "
            "to the secrets file."
        )

    try:
        response = requests.get(
            f"{JELLYFIN_URL}{path}",
            headers={
                "Authorization": f'MediaBrowser Token="{JELLYFIN_API_KEY}"',
                "Accept": "application/json",
            },
            params=params,
            timeout=60,
        )
    except requests.RequestException as error:
        raise RuntimeError(
            f"Media library request for {path} could not be completed: "
            f"{type(error).__name__}: {error}. Check that JELLYFIN_URL points at the "
            "server and that its TLS certificate is valid."
        ) from error

    if response.status_code >= 400:
        raise RuntimeError(
            f"Media library request for {path} returned HTTP {response.status_code} "
            f"with params {dict(params)}. HTTP 401 or 403 means JELLYFIN_API_KEY is "
            "wrong or revoked; HTTP 404 means JELLYFIN_URL has a wrong base path "
            "(the media library API is not under /api/v1)."
        )

    try:
        return response.json()
    except ValueError as error:
        raise RuntimeError(
            f"Media library request for {path} returned HTTP "
            f"{response.status_code} but not JSON; first 200 characters: "
            f"{response.text[:200]!r}"
        ) from error


def library_sections(kind=None):
    """Return the media folders this site writes, optionally narrowed by kind."""
    data = jellyfin_get("/Library/MediaFolders", {"isHidden": "false"})

    sections = []
    seen = []

    for folder in data.get("Items", []):
        name = (folder.get("Name") or "").strip()
        collection_type = (folder.get("CollectionType") or "").strip().lower()

        seen.append(f"{name or '(unnamed)'} ({collection_type or 'none'})")

        if name not in LIBRARY_NAMES or collection_type not in {"movies", "tvshows"}:
            continue

        section_kind = "show" if collection_type == "tvshows" else "movie"
        if kind and section_kind != kind:
            continue

        if not folder.get("Id"):
            print(f"Warning: library {name!r} has no id; skipping it.", file=sys.stderr)
            continue

        sections.append({
            "id": folder.get("Id"),
            "name": name,
            "kind": section_kind,
        })

    if not sections:
        print(
            "Warning: no library matched the names this site writes "
            f"({', '.join(sorted(LIBRARY_NAMES))}). Libraries found were: "
            f"{'; '.join(seen) or '(none at all)'}. Rename a library or adjust "
            "LIBRARY_NAMES, otherwise nothing can be mapped.",
            file=sys.stderr,
        )

    return sections


def paged_items(parent_id, item_type):
    """Page through every item of one type below one parent folder."""
    rows = []
    start_index = 0

    while True:
        data = jellyfin_get(
            "/Items",
            {
                "parentId": parent_id,
                "includeItemTypes": item_type,
                "fields": "ProviderIds",
                "limit": PAGE_SIZE,
                "startIndex": start_index,
            },
        )
        rows.extend(data.get("Items", []))

        total = int(data.get("TotalRecordCount") or 0)
        start_index += PAGE_SIZE
        if start_index >= total:
            return rows


def find_item(kind, tmdb_id):
    """Locate one item by its TMDb ID, returning its library and item record."""
    expected_type = "Series" if kind == "show" else "Movie"
    sections = library_sections(kind)

    searched = 0
    missing_tmdb = 0

    for section in sections:
        for item in paged_items(section["id"], expected_type):
            # Box sets carry a collection id instead of a work id.
            if (item.get("Type") or "").lower() != expected_type.lower():
                continue

            searched += 1
            provider_ids = item.get("ProviderIds") or {}

            if not provider_ids.get("Tmdb"):
                missing_tmdb += 1
                continue

            if str(provider_ids["Tmdb"]) == str(tmdb_id):
                return section, item

    if not sections:
        print(
            f"Search for TMDb ID {tmdb_id} skipped: no {kind} library is configured "
            "under the expected names.",
            file=sys.stderr,
        )
    else:
        print(
            f"TMDb ID {tmdb_id} was not found: searched {searched} {kind} item(s) "
            f"across {len(sections)} librar(y/ies), {missing_tmdb} of which carry no "
            "TMDb id at all.",
            file=sys.stderr,
        )

    return None, None


def child_units(kind, item_id):
    """Return the season and episode records below one item."""
    if kind != "show":
        return [], []

    return (
        paged_items(item_id, "Season"),
        paged_items(item_id, "Episode"),
    )


def unit_keys(kind, seasons, episodes):
    """Return every (season, episode) pair the library holds for one item.

    A season record means the whole season is present, a special is its own
    pair, and individually stored episodes keep their own.
    """
    if kind != "show":
        return {(0, 0)}

    keys = {(0, 0)}

    for season in seasons:
        number = int(season.get("IndexNumber") or 0)
        if number > 0:
            keys.add((number, 0))

    for episode in episodes:
        parent = int(episode.get("ParentIndexNumber") or -1)
        number = int(episode.get("IndexNumber") or 0)

        if parent < 0 or number <= 0:
            continue

        keys.add((parent, number))
        if parent > 0:
            keys.add((parent, 0))

    return keys

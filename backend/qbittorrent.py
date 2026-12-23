#!/usr/bin/env python3
"""qBittorrent web API access shared by the picker, downloader, and removers."""
import os
import re
import sys
from urllib.parse import urlparse

import requests

TORRENT_PAGE_ID = re.compile(r"/torrents/(\d+)")


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value


def login():
    """Return a logged-in session and the API base URL."""
    base_url = require_env("QBIT_URL").rstrip("/")

    parsed = urlparse(base_url)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError(
            "QBIT_URL must use HTTPS unless it points at localhost, so credentials "
            "are never sent in cleartext."
        )

    session = requests.Session()

    try:
        response = session.post(
            f"{base_url}/api/v2/auth/login",
            data={
                "username": require_env("QBIT_USER"),
                "password": require_env("QBIT_PASS"),
            },
            timeout=30,
        )
    except requests.RequestException as error:
        raise RuntimeError(
            f"Could not reach the qBittorrent web API at {base_url}: "
            f"{type(error).__name__}: {error}. Check QBIT_URL, its TLS setup, and that "
            "the Web UI is enabled."
        ) from error

    response.raise_for_status()

    if response.status_code not in (200, 204) or (
        response.status_code == 200 and response.text.strip() != "Ok."
    ):
        raise RuntimeError(
            f"qBittorrent rejected the login (HTTP {response.status_code}, response "
            f"{response.text!r}). QBIT_USER or QBIT_PASS is wrong, or the API client "
            "is being blocked by the Web UI's CSRF and origin checks."
        )

    return session, base_url


def all_torrents():
    """Return every torrent entry qBittorrent reports."""
    session, base_url = login()

    try:
        info = session.get(f"{base_url}/api/v2/torrents/info", timeout=120)
        info.raise_for_status()
        entries = info.json()
    except requests.RequestException as error:
        raise RuntimeError(
            f"qBittorrent's torrent list request failed: {type(error).__name__}: {error}"
        ) from error
    except ValueError as error:
        raise RuntimeError(
            "qBittorrent answered /api/v2/torrents/info with something that is not "
            f"JSON; first 200 characters: {info.text[:200]!r}. A proxy page or an "
            "HTML login wall usually causes this."
        ) from error

    if not isinstance(entries, list):
        raise RuntimeError(
            f"qBittorrent returned an unexpected {type(entries).__name__} instead of a "
            f"torrent list: {str(entries)[:200]!r}"
        )

    return entries


def index_by_torrent_id(entries):
    """Key entries by tracker torrent ID, read from the tracker page URL in the comment.

    Entries added from elsewhere embed that site's page URL, which resolves to a
    different torrent, so they are left out of this index.
    """
    tracker_url = require_env("TRACKER_URL")
    index = {}
    with_other_comment = 0
    without_comment = 0

    for entry in entries:
        comment = entry.get("comment") or ""

        if not comment.strip():
            without_comment += 1
            continue

        if f"https://{tracker_url}" not in comment:
            with_other_comment += 1
            continue

        match = TORRENT_PAGE_ID.search(comment)
        if match:
            index[match.group(1)] = entry

    print(
        f"qBittorrent: {len(entries)} torrent(s) listed, {len(index)} carry this "
        f"tracker's page URL, {with_other_comment} carry another source's URL, "
        f"{without_comment} have no comment at all.",
        file=sys.stderr,
    )

    if entries and not index:
        print(
            f"Warning: no qBittorrent comment mentioned {tracker_url}, so nothing can "
            "be matched to this tracker. TRACKER_URL may be wrong, or the torrents were "
            "added by a tool that strips the comment field.",
            file=sys.stderr,
        )

    return index


def delete_torrent(info_hash):
    """Delete one torrent and its downloaded content."""
    session, base_url = login()
    response = session.post(
        f"{base_url}/api/v2/torrents/delete",
        data={"hashes": info_hash, "deleteFiles": "true"},
        timeout=60,
    )
    response.raise_for_status()
    return response

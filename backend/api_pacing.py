#!/usr/bin/env python3
"""Coordinate tracker request pacing and scan/query state across processes."""
import os
import time
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent / ".torrent_cache"
PACE_FILE = CACHE_DIR / ".last_tracker_request"
QUERY_LOCK = CACHE_DIR / ".query_in_flight"
SCAN_LOCK = CACHE_DIR / ".scan_in_progress"

MIN_SECONDS_BETWEEN_REQUESTS = 2.1
LOCK_STALE_SECONDS = 1800


def ensure_cache_dir():
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)


def wait_for_api_slot():
    try:
        last_request = PACE_FILE.stat().st_mtime
    except OSError:
        return

    remaining = MIN_SECONDS_BETWEEN_REQUESTS - (time.time() - last_request)
    if remaining > 0:
        time.sleep(remaining)


def mark_api_request():
    ensure_cache_dir()
    PACE_FILE.touch()


def begin_query():
    ensure_cache_dir()
    QUERY_LOCK.touch()


def end_query():
    QUERY_LOCK.unlink(missing_ok=True)


def query_in_flight():
    try:
        age = time.time() - QUERY_LOCK.stat().st_mtime
    except OSError:
        return False
    return age < LOCK_STALE_SECONDS


def begin_scan():
    """Claim the scan lock, or report that another scan already holds it."""
    ensure_cache_dir()

    holder = read_scan_holder()
    if holder is not None and scan_is_active(holder):
        return False

    SCAN_LOCK.write_text(str(os.getpid()), encoding="utf-8")
    return True


def read_scan_holder():
    try:
        return int(SCAN_LOCK.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def scan_is_active(pid):
    if pid == os.getpid():
        return True

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False

    return time.time() - SCAN_LOCK.stat().st_mtime < LOCK_STALE_SECONDS


def touch_scan_lock():
    try:
        SCAN_LOCK.touch()
    except OSError:
        pass


def end_scan():
    SCAN_LOCK.unlink(missing_ok=True)

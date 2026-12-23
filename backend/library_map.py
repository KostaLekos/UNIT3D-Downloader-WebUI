#!/usr/bin/env python3
"""SQLite map of library content to the tracker torrent that supplied it."""
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / ".torrent_cache" / "library_map.sqlite3"

SOURCE_TRACKER = "tracker"
SOURCE_EXTERNAL = "external"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  tmdb_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  scanned_at TEXT,
  PRIMARY KEY (tmdb_id, kind)
);

CREATE TABLE IF NOT EXISTS units (
  tmdb_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  season INTEGER NOT NULL,
  episode INTEGER NOT NULL,
  torrent_id INTEGER,
  torrent_name TEXT,
  info_hash TEXT,
  source TEXT NOT NULL,
  recorded_at TEXT,
  UNIQUE (tmdb_id, kind, season, episode)
);

CREATE INDEX IF NOT EXISTS units_source ON units (source);
"""


def connect():
    DB_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA busy_timeout = 10000")
    db.execute("PRAGMA synchronous = FULL")
    db.executescript(SCHEMA)
    return db


def checkpoint(db):
    """Fold the write-ahead log into the database so progress survives a kill."""
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def label(kind, season, episode):
    if season <= 0 and episode <= 0:
        return "Specials" if kind == "show" else "Movie"
    if season <= 0:
        return f"Special {episode}"
    if episode <= 0:
        return f"Season {season}"
    return f"Season {season} Episode {episode}"


def remember_item(db, tmdb_id, kind, name):
    """Store an item's display name without claiming the library was mapped."""
    db.execute(
        """
        INSERT INTO items (tmdb_id, kind, name)
        VALUES (?, ?, ?)
        ON CONFLICT (tmdb_id, kind) DO UPDATE SET name = excluded.name
        """,
        (tmdb_id, kind, name),
    )
    db.commit()


def mark_scanned(db, tmdb_id, kind):
    """Record that this item's library content has been mapped."""
    db.execute(
        """
        INSERT INTO items (tmdb_id, kind, scanned_at)
        VALUES (?, ?, datetime('now'))
        ON CONFLICT (tmdb_id, kind) DO UPDATE
        SET scanned_at = datetime('now')
        """,
        (tmdb_id, kind),
    )
    db.commit()


def known_item(db, tmdb_id, kind):
    """True once the scan has already mapped this item."""
    row = db.execute(
        """
        SELECT 1 FROM items
        WHERE tmdb_id = ? AND kind = ? AND scanned_at IS NOT NULL
        """,
        (tmdb_id, kind),
    ).fetchone()
    return row is not None


def item_name(db, tmdb_id, kind):
    row = db.execute(
        "SELECT name FROM items WHERE tmdb_id = ? AND kind = ?", (tmdb_id, kind)
    ).fetchone()
    return (row["name"] if row and row["name"] else None)


def record_unit(
    db,
    tmdb_id,
    kind,
    season,
    episode,
    torrent_id=None,
    torrent_name=None,
    info_hash=None,
    source=SOURCE_TRACKER,
):
    """Record which torrent supplied one movie, season, special, or episode."""
    db.execute(
        """
        INSERT INTO units
          (tmdb_id, kind, season, episode, torrent_id, torrent_name,
           info_hash, source, recorded_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT (tmdb_id, kind, season, episode) DO UPDATE
        SET torrent_id = excluded.torrent_id,
            torrent_name = excluded.torrent_name,
            info_hash = excluded.info_hash,
            source = excluded.source,
            recorded_at = excluded.recorded_at
        """,
        (
            tmdb_id,
            kind,
            season,
            episode,
            torrent_id,
            torrent_name,
            info_hash,
            source,
        ),
    )
    db.commit()


def delete_units_for_torrent(db, torrent_id):
    """Drop every unit that credits one torrent, which the tracker delisted."""
    removed = db.execute(
        "DELETE FROM units WHERE torrent_id = ?", (torrent_id,)
    ).rowcount
    db.commit()
    return removed


def item_units(db, tmdb_id):
    """Return every recorded unit for one item, with season packs noted."""
    rows = db.execute(
        """
        SELECT kind, season, episode, torrent_id, torrent_name, info_hash,
               source, recorded_at
        FROM units
        WHERE tmdb_id = ?
        ORDER BY kind, season, episode
        """,
        (tmdb_id,),
    ).fetchall()

    season_packs = {
        (row["kind"], row["season"])
        for row in rows
        if row["episode"] == 0 and row["season"] > 0 and row["source"] == SOURCE_TRACKER
    }

    units = []
    for row in rows:
        unit = dict(row)
        unit["label"] = label(row["kind"], row["season"], row["episode"])
        unit["superseded"] = bool(
            row["episode"] > 0
            and row["season"] > 0
            and (row["kind"], row["season"]) in season_packs
        )
        units.append(unit)

    return units


def all_units(db):
    """Return every recorded unit across items, with the item name attached."""
    rows = db.execute(
        """
        SELECT u.tmdb_id, u.kind, u.season, u.episode, u.torrent_id,
               u.torrent_name, u.info_hash, u.source, u.recorded_at,
               i.name AS item_name, i.scanned_at AS item_scanned_at
        FROM units u
        LEFT JOIN items i ON i.tmdb_id = u.tmdb_id AND i.kind = u.kind
        ORDER BY u.tmdb_id, u.kind, u.season, u.episode
        """
    ).fetchall()

    season_packs = {
        (row["kind"], row["season"])
        for row in rows
        if row["episode"] == 0 and row["season"] > 0 and row["source"] == SOURCE_TRACKER
    }

    units = []
    for row in rows:
        unit = dict(row)
        unit["label"] = label(row["kind"], row["season"], row["episode"])
        unit["superseded"] = bool(
            row["episode"] > 0
            and row["season"] > 0
            and (row["kind"], row["season"]) in season_packs
        )
        units.append(unit)

    return units


def find_unit(db, tmdb_id, kind, season, episode):
    row = db.execute(
        """
        SELECT torrent_id, info_hash, source
        FROM units
        WHERE tmdb_id = ? AND kind = ? AND season = ? AND episode = ?
        """,
        (tmdb_id, kind, season, episode),
    ).fetchone()
    return dict(row) if row else None


def delete_unit(db, tmdb_id, kind, season, episode):
    removed = db.execute(
        """
        DELETE FROM units
        WHERE tmdb_id = ? AND kind = ? AND season = ? AND episode = ?
        """,
        (tmdb_id, kind, season, episode),
    ).rowcount
    db.commit()
    return removed


def unit_key(tmdb_id, kind, season, episode):
    return f"{tmdb_id}-{kind}-{season}-{episode}"


def prune_item(db, tmdb_id, kind, allowed_pairs):
    """Drop stored units of one item the media library no longer contains."""
    stored = db.execute(
        "SELECT season, episode FROM units WHERE tmdb_id = ? AND kind = ?",
        (tmdb_id, kind),
    ).fetchall()

    removed = [
        (row["season"], row["episode"])
        for row in stored
        if (row["season"], row["episode"]) not in allowed_pairs
    ]

    for season, episode in removed:
        db.execute(
            """
            DELETE FROM units
            WHERE tmdb_id = ? AND kind = ? AND season = ? AND episode = ?
            """,
            (tmdb_id, kind, season, episode),
        )

    db.commit()
    return removed


def drop_item(db, tmdb_id, kind):
    """Drop every stored unit and the item row for one absent item."""
    units = db.execute(
        "SELECT season, episode FROM units WHERE tmdb_id = ? AND kind = ?",
        (tmdb_id, kind),
    ).fetchall()

    db.execute("DELETE FROM units WHERE tmdb_id = ? AND kind = ?", (tmdb_id, kind))
    db.execute("DELETE FROM items WHERE tmdb_id = ? AND kind = ?", (tmdb_id, kind))
    db.commit()
    return len(units)


def prune_missing_items(db, present_pairs):
    """Drop every record for items the media library no longer lists at all."""
    stored = db.execute("SELECT tmdb_id, kind FROM items").fetchall()

    missing = [
        (row["tmdb_id"], row["kind"])
        for row in stored
        if (row["tmdb_id"], row["kind"]) not in present_pairs
    ]

    for tmdb_id, kind in missing:
        db.execute("DELETE FROM units WHERE tmdb_id = ? AND kind = ?", (tmdb_id, kind))
        db.execute("DELETE FROM items WHERE tmdb_id = ? AND kind = ?", (tmdb_id, kind))

    db.commit()
    return missing

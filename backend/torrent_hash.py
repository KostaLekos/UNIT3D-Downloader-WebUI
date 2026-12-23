#!/usr/bin/env python3
"""Compute a .torrent file's info-hash and record it in the grading cache."""
import hashlib
import json
import re
import sys
from pathlib import Path


def bencode_info_hash(data):
    """Return the SHA-1 info-hash from a .torrent file."""
    def parse(index):
        start = index
        token = data[index:index + 1]

        if token == b"i":
            end = data.index(b"e", index)
            return int(data[index + 1:end]), end + 1

        if token == b"l":
            index += 1
            values = []
            while data[index:index + 1] != b"e":
                value, index = parse(index)
                values.append(value)
            return values, index + 1

        if token == b"d":
            index += 1
            values = {}
            info_span = None
            while data[index:index + 1] != b"e":
                key, index = parse(index)
                value_start = index
                value, index = parse(index)
                values[key] = value
                if key == b"info":
                    info_span = (value_start, index)
            return (values, info_span), index + 1

        colon = data.index(b":", index)
        length = int(data[index:colon])
        begin = colon + 1
        end = begin + length
        return data[begin:end], end

    parsed, _ = parse(0)
    info = parsed[0].get(b"info")
    span = parsed[1]
    if info is None or span is None:
        raise ValueError("Torrent file has no info dictionary")

    start, end = span
    return hashlib.sha1(data[start:end]).hexdigest()


def record_hash(torrent_path):
    """Merge the file's info-hash into the adjacent <id>.json cache entry."""
    torrent_path = Path(torrent_path)
    info_hash = bencode_info_hash(torrent_path.read_bytes())

    cache_file = torrent_path.with_suffix(".json")
    entry = {}
    try:
        loaded = json.loads(cache_file.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            entry = loaded
    except (OSError, ValueError):
        pass

    entry["hash"] = info_hash
    cache_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp_file = cache_file.with_name(f"{cache_file.name}.tmp")
    temp_file.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    temp_file.replace(cache_file)

    return info_hash


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(f"Usage: {Path(sys.argv[0]).name} TORRENT_FILE_PATH")

    try:
        print(record_hash(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"Error: {error}")

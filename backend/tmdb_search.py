#!/usr/bin/env python3

import json
import os
import sys

import requests

TMDB_SEARCH_URL = "https://api.themoviedb.org/3/search/multi"


def main():
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        raise ValueError("A search query is required.")

    token = os.environ.get("TMDB_READ_ACCESS_TOKEN", "").strip()
    if not token:
        raise ValueError("TMDB_READ_ACCESS_TOKEN is not configured.")

    response = requests.get(
        TMDB_SEARCH_URL,
        params={"query": sys.argv[1].strip(), "include_adult": "false"},
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
        timeout=20,
    )
    response.raise_for_status()

    data = response.json()
    results = []

    for item in data.get("results", []):
        media_type = item.get("media_type")
        if media_type not in {"movie", "tv"} or not item.get("id"):
            continue

        results.append({
            "id": str(item["id"]),
            "type": media_type,
            "title": item.get("title") if media_type == "movie" else item.get("name"),
            "date": (
                item.get("release_date")
                if media_type == "movie"
                else item.get("first_air_date")
            ),
            "overview": item.get("overview") or "",
        })

    print(json.dumps({"results": results}))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, requests.RequestException) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)


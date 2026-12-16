#!/usr/bin/env python3
import os
import json
import sys
from pathlib import Path

import requests


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value

SEERR_BASE_URL = require_env("SEERR_URL")
PAGE_SIZE = 100
MAX_PAGES = 100


def get_headers():
    api_key = require_env("SEERR_API_KEY")
    if not api_key:
        raise ValueError("The Seerr API key file is empty.")

    return {"X-Api-Key": api_key, "Accept": "application/json"}


def list_requests():
    url = f"{SEERR_BASE_URL.rstrip('/')}/api/v1/request"
    headers = get_headers()
    all_requests = []

    for page in range(MAX_PAGES):
        response = requests.get(
            url,
            headers=headers,
            params={
                "take": PAGE_SIZE,
                "skip": page * PAGE_SIZE,
                "filter": "all",
            },
            timeout=20,
        )

        if not response.ok:
            detail = response.text[:500].replace("\n", " ")
            raise requests.HTTPError(
                f"Seerr returned HTTP {response.status_code}: {detail}",
                response=response,
            )

        page_results = response.json().get("results", [])
        if not isinstance(page_results, list):
            raise ValueError("Unexpected Seerr response: results is not a list.")

        all_requests.extend(page_results)

        if len(page_results) < PAGE_SIZE:
            break
    else:
        raise ValueError(f"Stopped after the safety limit of {MAX_PAGES} pages.")

    print(json.dumps({"requests": all_requests}))


def add_request(media_type, tmdb_id):
    if media_type not in {"tv", "movie"}:
        raise ValueError("Media type must be 'tv' or 'movie'.")
    if not tmdb_id.isdigit():
        raise ValueError("TMDB ID must be numeric.")

    tmdb_token_file = Path(__file__).resolve().parent / "tmdb_read_access_token.txt"
    tmdb_token = tmdb_token_file.read_text(encoding="utf-8").strip()
    if not tmdb_token:
        raise ValueError("The TMDB token file is empty.")

    tmdb_kind = "tv" if media_type == "tv" else "movie"
    tmdb_response = requests.get(
        f"https://api.themoviedb.org/3/{tmdb_kind}/{tmdb_id}",
        headers={
            "Authorization": f"Bearer {tmdb_token}",
            "Accept": "application/json",
        },
        timeout=20,
    )
    tmdb_response.raise_for_status()

    payload = {
        "mediaType": media_type,
        "mediaId": int(tmdb_id),
    }

    if media_type == "tv":
        payload["seasons"] = [
            season["season_number"]
            for season in tmdb_response.json().get("seasons", [])
            if isinstance(season.get("season_number"), int)
            and season["season_number"] > 0
        ]

    url = f"{SEERR_BASE_URL.rstrip('/')}/api/v1/request"
    response = requests.post(
        url,
        headers={
            **get_headers(),
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=20,
    )

    if not response.ok:
        detail = response.text[:500].replace("\n", " ")
        raise requests.HTTPError(
            f"Seerr returned HTTP {response.status_code}: {detail}",
            response=response,
        )

    print(f"{media_type.capitalize()} added to Seerr.")


def delete_request(request_id):
    if not request_id.isdigit():
        raise ValueError("Request ID must be numeric.")

    url = f"{SEERR_BASE_URL.rstrip('/')}/api/v1/request/{request_id}"
    response = requests.delete(url, headers=get_headers(), timeout=20)

    if not response.ok:
        detail = response.text[:500].replace("\n", " ")
        raise requests.HTTPError(
            f"Seerr returned HTTP {response.status_code}: {detail}",
            response=response,
        )

    print(json.dumps({"deleted": request_id}))


def main():
    if len(sys.argv) == 1:
        list_requests()
    elif len(sys.argv) == 3 and sys.argv[1] == "delete":
        delete_request(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == "add":
        add_request(sys.argv[2], sys.argv[3])
    else:
        raise ValueError(
            "Usage: seerr_requests.py [delete REQUEST_ID | add tv TMDB_ID]"
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, requests.RequestException) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)


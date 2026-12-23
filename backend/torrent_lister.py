#!/usr/bin/env python3
import os
import json
import re
import sys
import requests


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value

API_KEY = require_env("TRACKER_API_KEY")
TRACKER_URL = require_env("TRACKER_URL")
API_URL = f"https://{TRACKER_URL}/api/torrents/filter"


DESCRIPTION_SEASON = re.compile(
    r"\bas\s+season\s+(\d{1,2})\b",
    re.IGNORECASE,
)
TITLE_SEASON = re.compile(
    r"\bS(\d{1,2})(?=E|\b|[\s-])",
    re.IGNORECASE,
)
EPISODE_PATTERN = re.compile(
    r"\bS(\d{1,2})E(\d{1,3})\b",
    re.IGNORECASE,
)
COMPACT_EPISODES = re.compile(
    r"\bS(\d{1,2})((?:E\d{1,3}){2,})\b",
    re.IGNORECASE,
)
EPISODE_RANGE = re.compile(
    r"\bS(?P<season>\d{1,2})E(?P<start>\d{1,3})"
    r"\s*[-–]\s*(?:S\d{1,2})?E?(?P<end>\d{1,3})\b",
    re.IGNORECASE,
)
PACK_WORDS = re.compile(
    r"\b(complete\s+(?:pack|collection|batch)|"
    r"(?:pack|collection|batch)\s+complete)\b|全集|合集",
    re.IGNORECASE,
)
FULL_DISC_WORDS = re.compile(
    r"\b(?:full[\s._-]*disc|disc[\s._-]*image|BDMV)\b",
    re.IGNORECASE,
)

def get_episodes(attrs):
    """Return unique (season, episode) pairs found in the title or filenames."""
    episodes = set()
    names = [attrs.get("name", "")]

    names.extend(
        file_info.get("name", "")
        for file_info in attrs.get("files", [])
    )

    for name in names:
        for season_text, episode_text in EPISODE_PATTERN.findall(name):
            episodes.add((int(season_text), int(episode_text)))

        for match in COMPACT_EPISODES.finditer(name):
            season = int(match.group(1))
            episode_numbers = re.findall(r"E(\d{1,3})", match.group(2))
            for episode_text in episode_numbers:
                episodes.add((season, int(episode_text)))

    return episodes

def is_full_disc(attrs):
    """Detect full-disc releases from metadata, title, or disc-structure filenames."""
    release_type = str(attrs.get("type") or "").strip().casefold()
    title = attrs.get("name", "")

    if release_type == "full disc" or FULL_DISC_WORDS.search(title):
        return True

    disc_file_patterns = (
        re.compile(r"(^|[/\\])BDMV([/\\]|$)", re.IGNORECASE),
        re.compile(r"(^|[/\\])VIDEO_TS([/\\]|$)", re.IGNORECASE),
        re.compile(r"\bindex\.bdmv$", re.IGNORECASE),
        re.compile(r"\.(iso|img)$", re.IGNORECASE),
    )

    for file_info in attrs.get("files", []):
        filename = str(file_info.get("name") or "")
        if any(pattern.search(filename) for pattern in disc_file_patterns):
            return True

    return False

def get_grouping_season(attrs, episodes):
    """Prefer a description instruction, then title, then filenames."""
    description = attrs.get("description", "")
    name = attrs.get("name", "")

    match = DESCRIPTION_SEASON.search(description)
    if match:
        return int(match.group(1))

    match = TITLE_SEASON.search(name)
    if match:
        return int(match.group(1))

    file_seasons = {season for season, _ in episodes}
    if len(file_seasons) == 1:
        return next(iter(file_seasons))

    return None

def main():
    if not API_KEY or API_KEY == "your_api_key_here":
        sys.exit("Set your API key in the API_KEY variable at the top.")

    if len(sys.argv) != 2:
        sys.exit(f"Usage: {sys.argv[0]} 1.TMDB_ID (movie) or 2.TMDB_ID (show)")

    match = re.fullmatch(r"([12])\.(\d+)", sys.argv[1])
    if not match:
        sys.exit("Expected input like 1.57041 (movie) or 2.57041 (show)")

    kind, tmdb_id = match.groups()

    # Exactly one request; subsequent pages are not fetched.
    try:
        response = requests.get(
            API_URL,
            headers={
                "Authorization": f"Bearer {API_KEY}",
                "Accept": "application/json",
            },
            params={
                "tmdbId": tmdb_id,
                "perPage": 1000,
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        sys.exit(
            f"Tracker filter request for TMDB ID {tmdb_id} failed: "
            f"{type(exc).__name__}: {exc}"
        )

    if response.status_code == 429:
        sys.exit(
            "The tracker rate limited this request (HTTP 429) for TMDB ID "
            f"{tmdb_id}; the pipeline must stay under its per-minute request cap."
        )

    if response.status_code in (401, 403):
        sys.exit(
            f"The tracker rejected the API key (HTTP {response.status_code}) for TMDB ID "
            f"{tmdb_id}; regenerate the value in TRACKER_API_KEY."
        )

    if response.status_code >= 400:
        sys.exit(
            f"Tracker filter request for TMDB ID {tmdb_id} returned HTTP "
            f"{response.status_code}: {response.text[:200]!r}"
        )

    try:
        result = response.json()
    except ValueError:
        sys.exit(
            f"Tracker filter response for TMDB ID {tmdb_id} is not JSON; first 200 "
            f"characters: {response.text[:200]!r}"
        )

    torrents = result.get("data", [])
    if isinstance(torrents, dict):
        torrents = [torrents]

    if kind == "1":
        movie_torrents = []
        for torrent in torrents:
            if "id" not in torrent:
                continue

            attrs = torrent.get("attributes", {})
            if (attrs.get("category") or "").strip().casefold() != "movie":
                continue

            if is_full_disc(attrs):
                print(
                    f"[TORRENT SKIPPED] reason=full disc "
                    f"id={torrent.get('id')} title={attrs.get('name', '')!r}",
                    file=sys.stderr,
                    flush=True,
                )
                continue

            movie_torrents.append(torrent)

        output = {
            "type": "movie",
            "tmdb_id": tmdb_id,
            "torrent_ids": [
                str(torrent["id"])
                for torrent in movie_torrents
            ],
            "torrent_names": {
                str(torrent["id"]): (
                    torrent.get("attributes", {}).get("name")
                    or f"Torrent {torrent['id']}"
                )
                for torrent in movie_torrents
            },
            "attributes": {
                str(torrent["id"]): torrent.get("attributes", {})
                for torrent in movie_torrents
            },
        }
    else:
        seasons = {}
        specials = {}
        special_combinations = []
        torrent_names = {}
        torrent_attributes = {}

        for torrent in torrents:
            if "id" not in torrent:
                continue

            attrs = torrent.get("attributes", {})
            if (attrs.get("category") or "").strip().casefold() != "tv":
                continue

            episodes = get_episodes(attrs)
            title = attrs.get("name", "")

            full_disc = is_full_disc(attrs)

            print(
                "[TORRENT CHECK] "
                f"id={torrent.get('id')} "
                f"title={title!r} "
                f"episodes={sorted(episodes)} "
                f"full_disc={full_disc}",
                file=sys.stderr,
                flush=True,
            )

            if full_disc:
                print(
                    f"[TORRENT SKIPPED] reason=full disc "
                    f"id={torrent.get('id')} title={title!r}",
                    file=sys.stderr,
                    flush=True,
                )
                continue

            season = get_grouping_season(attrs, episodes)

            if season is None:
                continue

            torrent_id = str(torrent["id"])
            torrent_names[torrent_id] = title or f"Torrent {torrent_id}"
            torrent_attributes[torrent_id] = attrs

            if season == 0:
                special_numbers = sorted(
                    episode
                    for episode_season, episode in episodes
                    if episode_season == 0
                )

                if len(special_numbers) == 1:
                    specials.setdefault(special_numbers[0], []).append(torrent_id)
                else:
                    special_combinations.append(torrent_id)

                continue

            season_group = seasons.setdefault(
                season,
                {
                    "full_season": [],
                    "episodes": {},
                },
            )

            # A torrent identified as exactly one regular episode belongs
            # under the season's Episodes subcategory.
            if len(episodes) == 1:
                episode_number = next(iter(episodes))[1]
                season_group["episodes"].setdefault(episode_number, []).append(torrent_id)
                continue

            # Multi-episode releases and releases without episode numbering
            # remain under Full season.
            season_episodes = [
                episode
                for episode_season, episode in episodes
                if episode_season == season
            ]
            if not season_episodes:
                season_episodes = [episode for _, episode in episodes]

            first_episode = min(season_episodes) if season_episodes else 0
            season_group["full_season"].append((first_episode, torrent_id))

        output_seasons = {}

        for season in sorted(seasons):
            season_group = seasons[season]
            subcategories = {}

            full_season_ids = [
                torrent_id
                for _, torrent_id in sorted(
                    season_group["full_season"],
                    key=lambda item: (item[0], item[1]),
                )
            ]
            if full_season_ids:
                subcategories["Full season"] = full_season_ids

            for episode_number in sorted(season_group["episodes"]):
                episode_ids = sorted(season_group["episodes"][episode_number])
                subcategories[f"Episode {episode_number}"] = episode_ids

            output_seasons[f"Season {season}"] = subcategories

        if specials or special_combinations:
            special_subcategories = {
                f"Special {episode_number}": sorted(specials[episode_number])
                for episode_number in sorted(specials)
            }

            if special_combinations:
                special_subcategories["Combinations"] = sorted(
                    set(special_combinations)
                )

            output_seasons["Specials"] = special_subcategories

        output = {
            "type": "show",
            "tmdb_id": tmdb_id,
            "seasons": output_seasons,
            "torrent_names": torrent_names,
            "attributes": torrent_attributes,
        }

    if result.get("links", {}).get("next"):
        print(
            "Warning: more pages are available; this output contains only "
            "the results from this one request.",
            file=sys.stderr,
        )

    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()


import json
import os
import re
import sys
import requests
from pathlib import Path
from urllib.parse import urlparse


def require_env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing or empty environment variable: {name}")
    return value

api_key = require_env("TRACKER_API_KEY")
TRACKER_URL = require_env("TRACKER_URL")
API_URL = f"https://{TRACKER_URL}/api/torrents/{{}}"
CACHE_DIR = Path(__file__).resolve().parent / ".torrent_cache"

# Bump when grading changes so stale entries are re-graded.
# Keep in sync with CACHE_VERSION in torrent_picker.py.
CACHE_VERSION = 1


def validated_link(link):
    if not isinstance(link, str):
        return None
    parsed = urlparse(link)
    if parsed.scheme != "https" or parsed.hostname != TRACKER_URL:
        return None
    return link


def write_cache_entry(torrent_id, entry):
    if not re.fullmatch(r"\d+", torrent_id):
        return
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{torrent_id}.json"
    temp_file = cache_file.with_suffix(".json.tmp")
    temp_file.write_text(
        json.dumps(entry, ensure_ascii=False), encoding="utf-8"
    )
    temp_file.replace(cache_file)


def read_cache_entry(torrent_id):
    if not re.fullmatch(r"\d+", torrent_id):
        return {}
    cache_file = CACHE_DIR / f"{torrent_id}.json"
    try:
        entry = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return entry if isinstance(entry, dict) else {}


def merge_cache_entry(torrent_id, **fields):
    """Add fields to a cache entry without touching what is already stored."""
    entry = read_cache_entry(torrent_id)
    entry.update(fields)
    write_cache_entry(torrent_id, entry)


def cache_download_link(torrent_id, link):
    """Save a validated tracker download URL for the Node download route."""
    link = validated_link(link)
    if link is None:
        return
    write_cache_entry(torrent_id, {"url": link})


def load_grading_cache(torrent_id):
    """Return (grade, info) from a valid cache entry, or None."""
    entry = read_cache_entry(torrent_id)
    if not entry:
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


def cache_grading_result(torrent_id, grade, info, link):
    """Store the full grading result so later runs skip the API call."""
    entry = {
        "v": CACHE_VERSION,
        "grade": round(grade, 1),
        "info": info,
    }
    link = validated_link(link)
    if link:
        entry["url"] = link
    write_cache_entry(torrent_id, entry)

# Video bitrate targets in kb/s, keyed by content class, resolution, and codec.
# Animated releases use the same maximums as live-action, but retain their
# lower minimums.
BITRATE_TARGETS = {
    ("live", 2160, "H.264"): (28000, 45000),
    ("live", 2160, "H.265"): (18000, 45000),
    ("live", 2160, "AV1"): (14000, 45000),
    ("animated", 2160, "H.264"): (22000, 45000),
    ("animated", 2160, "H.265"): (14000, 45000),
    ("animated", 2160, "AV1"): (10000, 45000),

    ("live", 1080, "H.264"): (7000, 10000),
    ("live", 1080, "H.265"): (4500, 10000),
    ("live", 1080, "AV1"): (3500, 10000),
    ("animated", 1080, "H.264"): (5500, 10000),
    ("animated", 1080, "H.265"): (3500, 10000),
    ("animated", 1080, "AV1"): (2800, 10000),

    ("live", 720, "H.264"): (3500, 5000),
    ("live", 720, "H.265"): (2500, 5000),
    ("live", 720, "AV1"): (1800, 5000),
    ("animated", 720, "H.264"): (2500, 5000),
    ("animated", 720, "H.265"): (1800, 5000),
    ("animated", 720, "AV1"): (1300, 5000),

    ("live", 480, "H.264"): (1200, 2000),
    ("live", 480, "H.265"): (900, 2000),
    ("live", 480, "AV1"): (700, 2000),
    ("animated", 480, "H.264"): (900, 2000),
    ("animated", 480, "H.265"): (650, 2000),
    ("animated", 480, "AV1"): (500, 2000),
}


def parse_kbps(value):
    """Parse a bitrate and return it in kb/s."""
    text = str(value).strip()
    match = re.search(
        r"([\d][\d, ]*(?:\.\d+)?)\s*(kb/s|mb/s|b/s)?",
        text,
        re.I,
    )
    if not match:
        return None

    number = float(match.group(1).replace(" ", "").replace(",", ""))
    unit = (match.group(2) or "kb/s").lower()

    if unit == "mb/s":
        return number * 1000
    if unit == "b/s":
        return number / 1000
    return number


def parse_mediainfo(media_info):
    """Return MediaInfo sections and audio track dictionaries."""
    sections = {}
    audio_tracks = []
    current_section = None

    for line in media_info.splitlines():
        heading = re.match(
            r"^(General|Video|Audio(?: #\d+)?|Text(?: #\d+)?|Menu|ReportBy)\s*$",
            line.strip(),
        )

        if heading:
            current_section = heading.group(1)
            if current_section.startswith("Audio"):
                audio_tracks.append({})
            else:
                sections.setdefault(current_section, {})
            continue

        if current_section and ":" in line:
            key, value = line.split(":", 1)
            target = (
                audio_tracks[-1]
                if current_section.startswith("Audio")
                else sections[current_section]
            )
            target[key.strip()] = value.strip()

    return sections, audio_tracks


def get_audio_codec(audio_format):
    """Classify the audio format for display and rating."""
    fmt = audio_format.lower()

    if "opus" in fmt:
        return "Opus"
    if "truehd" in fmt:
        return "TrueHD"
    if "flac" in fmt:
        return "FLAC"
    if "dts-hd ma" in fmt or "dts-hd master" in fmt:
        return "DTS-HD MA"
    if any(name in fmt for name in (
        "e-ac-3", "eac3", "dd+", "dolby digital plus"
    )):
        return "DD+"
    if "aac" in fmt:
        return "AAC-LC"
    if "mp3" in fmt or "mpeg audio" in fmt:
        return "MP3"
    if "ac-3" in fmt or "ac3" in fmt or "dolby digital" in fmt:
        return "DD"

    return audio_format or "Unavailable"


def get_resolution_tier(resolution):
    text = str(resolution).lower()
    return next(
        (tier for tier in (2160, 1080, 720, 480) if str(tier) in text),
        None,
    )


def rate_video_bitrate(bitrate, target):
    """
    Rating:
      5 = central 50% of target range
      4 = within target range, outside the central 50%
      3 = up to 10% below or 20% above the range
      2 = up to 20% below or 30% above the range
      1 = up to 40% below or 50% above the range
      0 = farther outside
    """
    if bitrate is None or target is None:
        return 0

    low, high = target
    span = high - low

    if span <= 0:
        return 5 if bitrate == low else 0

    middle_low = low + span * 0.25
    middle_high = high - span * 0.25

    if middle_low <= bitrate <= middle_high:
        return 5
    if low <= bitrate <= high:
        return 4

    if bitrate < low:
        deviation = (low - bitrate) / low
        if deviation <= 0.10:
            return 3
        if deviation <= 0.20:
            return 2
        if deviation <= 0.40:
            return 1
        return 0

    deviation = (bitrate - high) / high
    if deviation <= 0.20:
        return 3
    if deviation <= 0.30:
        return 2
    if deviation <= 0.50:
        return 1
    return 0


def rate_audio_bitrate(codec, channel_count, bitrate_kbps):
    """Score audio bitrate against the chart's transparency thresholds."""
    thresholds = {
        ("Opus", 1): 32,
        ("Opus", 2): 128,
        ("Opus", 6): 192,
        ("Opus", 8): 256,

        ("AAC-LC", 1): 64,
        ("AAC-LC", 2): 192,
        ("AAC-LC", 6): 512,

        ("MP3", 1): 96,
        ("MP3", 2): 224,

        ("DD", 2): 256,
        ("DD", 6): 640,

        ("DD+", 2): 192,
        ("DD+", 6): 640,
        ("DD+", 8): 1024,
    }

    if codec in ("TrueHD", "FLAC", "DTS-HD MA"):
        return 5

    threshold = thresholds.get((codec, channel_count))
    if bitrate_kbps is None or threshold is None:
        return 0

    ratio = bitrate_kbps / threshold

    if 1.00 <= ratio <= 1.50:
        return 5
    if ratio > 1.50:
        return 4
    if ratio >= 0.80:
        return 3
    if ratio >= 0.60:
        return 2
    if ratio >= 0.50:
        return 1
    return 0


def rate_audio_codec(codec):
    """Audio codec score, scaled to the 0–5 system."""
    if codec in ("Opus", "TrueHD", "FLAC"):
        return 5
    if codec in ("DD+", "AAC-LC"):
        return 3
    return 1


def main():
    if len(sys.argv) != 2:
        sys.exit(
            "Usage: TRACKER_API_TOKEN=your_token "
            "python torrent_grader.py TORRENT_ID"
        )

    torrent_id = sys.argv[1]

    cached = load_grading_cache(torrent_id)
    if cached:
        print(cached[1])
        return

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }

    try:
        response = requests.get(
            API_URL.format(torrent_id),
            headers=headers,
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        sys.exit(f"API request failed: {exc}")
    except ValueError:
        sys.exit("The API returned invalid JSON.")

    torrent = payload.get("data", payload).get("attributes", {})
    if not torrent:
        sys.exit("Could not find torrent attributes in the API response.")

    cache_download_link(torrent_id, torrent.get("download_link"))

    total_grade, info = grade_and_cache(torrent_id, torrent)
    print(info)


def grade_attributes(torrent):
    """Grade API attributes; return (total_grade, report_text).

    Attribute dicts from the filter endpoint work as-is: only "folder" is
    missing there, and "name"/"files" cover the same release tags.
    """
    media_info = torrent.get("media_info") or ""
    sections, audio_tracks = parse_mediainfo(media_info)
    general = sections.get("General", {})
    video = sections.get("Video", {})

    release_text = " ".join([
        str(torrent.get("folder") or ""),
        str(torrent.get("name") or ""),
        str(torrent.get("type") or ""),
        *(
            str(file.get("name", ""))
            for file in (torrent.get("files") or [])
            if isinstance(file, dict)
        ),
    ])

    # Prefer video bitrate; use overall bitrate only if video bitrate is unavailable.
    video_bitrate = parse_kbps(video.get("Bit rate"))
    if video_bitrate is None:
        video_bitrate = parse_kbps(general.get("Overall bit rate"))

    bitrate_display = (
        f"{video_bitrate:g} kb/s"
        if video_bitrate is not None
        else "Unavailable"
    )

    # Resolution: API attribute first, then MediaInfo dimensions.
    resolution = torrent.get("resolution")
    if not resolution and video.get("Width") and video.get("Height"):
        width_match = re.search(r"[\d,]+", video["Width"])
        height_match = re.search(r"[\d,]+", video["Height"])
        if width_match and height_match:
            width = width_match.group().replace(",", "")
            height = height_match.group().replace(",", "")
            resolution = f"{width} x {height}"

    resolution = str(resolution or "Unavailable")
    resolution_text = resolution.lower()

    # Video codec.
    video_format = " ".join([
        video.get("Format", ""),
        video.get("Format/Info", ""),
        video.get("Codec ID", ""),
    ]).lower()

    if "av1" in video_format:
        video_codec = "AV1"
    elif any(tag in video_format for tag in (
        "hevc", "h.265", "h265", "hvc1", "hev1"
    )):
        video_codec = "H.265"
    elif any(tag in video_format for tag in (
        "avc", "h.264", "h264", "avc1"
    )):
        video_codec = "H.264"
    else:
        video_codec = "Unavailable"

    # Use the default audio track, or the first track if none is marked default.
    default_audio = next(
        (
            track for track in audio_tracks
            if track.get("Default", "").lower() == "yes"
        ),
        audio_tracks[0] if audio_tracks else {},
    )

    audio_bitrate = default_audio.get("Bit rate", "Unavailable")
    audio_bitrate_kbps = parse_kbps(audio_bitrate)
    audio_codec = get_audio_codec(default_audio.get("Format", ""))

    channel_match = re.search(r"\d+", default_audio.get("Channel(s)", ""))
    channel_count = int(channel_match.group()) if channel_match else None

    audio_bitrate_rating = rate_audio_bitrate(
        audio_codec,
        channel_count,
        audio_bitrate_kbps,
    )
    audio_codec_rating = rate_audio_codec(audio_codec)

    # Audio languages and Japanese-audio heuristic.
    languages = list(dict.fromkeys(
        track["Language"]
        for track in audio_tracks
        if track.get("Language")
    ))
    language = ", ".join(languages) if languages else "Unavailable"

    is_anime = any(
        re.search(r"\b(?:japanese|jpn|ja)\b", lang, re.I)
        for lang in languages
    )

    has_english = any(
        re.search(r"\benglish\b", lang, re.I)
        for lang in languages
    )
    is_dual_audio = (
        (len(languages) > 1 and has_english)
        or bool(re.search(r"\bdual[- ]audio\b", release_text, re.I))
    )
    audio_language_rating = 5 if has_english or is_dual_audio else 2

    # File size in GiB.
    size_bytes = torrent.get("size")
    if isinstance(size_bytes, (int, float)):
        file_size = f"{size_bytes / (1024 ** 3):.2f} GiB"
    else:
        file_size = "Unavailable"

    # Content type.
    category_type = " ".join([
        str(torrent.get("category", "")),
        str(torrent.get("type", "")),
    ]).lower()

    if (
        re.search(r"\bS\d{1,2}\b", release_text, re.I)
        or "tv" in category_type
    ):
        content_type = "Show"
    else:
        content_type = "Movie"

    # Release type. Check Full Disc and Remux before broader release labels.
    if re.search(
        r"\b(?:FULL[- ]DISC|BDMV|UHD[- ]DISC)\b",
        release_text,
        re.I,
    ):
        release_type = "Full Disc"
        release_type_rating = 0
    elif re.search(r"\bREMUX\b", release_text, re.I):
        release_type = "Remux"
        release_type_rating = 2
    elif re.search(r"\bWEB[- ]DL\b", release_text, re.I):
        release_type = "WEB-DL"
        release_type_rating = 4
    elif re.search(
        r"\b(?:BluRay|BDRip|DVDRip|HDTV|Encode)\b",
        release_text,
        re.I,
    ):
        release_type = "Encode"
        release_type_rating = 5
    else:
        release_type = "Other"
        release_type_rating = 1

    # Internal status.
    internal_value = torrent.get("internal", "Unavailable")
    is_internal = str(internal_value).lower() in ("1", "true", "yes")
    internal_rating = 5 if is_internal else 3

    # Video codec rating.
    if video_codec in ("H.265", "AV1"):
        codec_rating = 5
    elif video_codec == "H.264":
        codec_rating = 3
    else:
        codec_rating = 0

    # Resolution rating.
    if "1080" in resolution_text:
        resolution_rating = 5
    elif "2160" in resolution_text or "4k" in resolution_text:
        resolution_rating = 1
    else:
        resolution_rating = 0

    content_class = "animated" if is_anime else "live"
    resolution_tier = get_resolution_tier(resolution)
    bitrate_target = BITRATE_TARGETS.get(
        (content_class, resolution_tier, video_codec)
    )
    bitrate_rating = rate_video_bitrate(video_bitrate, bitrate_target)

    # Enter any non-negative weights; they are normalized automatically.
    weights = {
        "Resolution": 35,
        "Bitrate": 15,
        "Audio language(s)": 12,
        "Video codec": 10,
        "Audio bitrate": 8,
        "Internal": 7,
        "Release type": 6,
        "Audio codec": 4,
    }

    ratings = {
        "Resolution": resolution_rating,
        "Bitrate": bitrate_rating,
        "Audio language(s)": audio_language_rating,
        "Video codec": codec_rating,
        "Audio bitrate": audio_bitrate_rating,
        "Internal": internal_rating,
        "Release type": release_type_rating,
        "Audio codec": audio_codec_rating,
    }

    total_weight = sum(weights.values())
    if any(weight < 0 for weight in weights.values()):
        sys.exit("Weights cannot be negative.")
    if total_weight <= 0:
        sys.exit("The weights must add up to more than zero.")

    # Ratings are out of 5; a rating of 0 contributes zero.
    total_grade = sum(
        (ratings[name] / 5)
        * (weights[name] / total_weight)
        * 100
        for name in weights
    )

    rows = [
        ("Resolution", resolution, resolution_rating),
        ("Bitrate", bitrate_display, bitrate_rating),
        ("Audio language(s)", language, audio_language_rating),
        ("Video codec", video_codec, codec_rating),
        ("Audio bitrate", audio_bitrate, audio_bitrate_rating),
        ("Internal", str(internal_value), internal_rating),
        ("Release type", release_type, release_type_rating),
        ("Audio codec", audio_codec, audio_codec_rating),
    ]

    label_width = max(len("Field"), *(len(row[0]) for row in rows))
    value_width = max(len("Value"), *(len(str(row[1])) for row in rows))

    lines = [
        f"{'Field':<{label_width}}  {'Value':<{value_width}}  Rating  Weight",
        f"{'-' * label_width}  {'-' * value_width}  ------  ------",
    ]
    for name, value, rating in rows:
        percentage = weights[name] / total_weight * 100
        lines.append(
            f"{name:<{label_width}}  "
            f"{str(value):<{value_width}}  "
            f"{rating:g}/5     "
            f"{percentage:.1f}%"
        )
    lines.append(
        f"\nTotal grade: {total_grade:.1f}/100"
        f"\nFile size: {file_size}"
        f"\nContent type: {content_type}"
        f"\nAnime (Japanese-audio heuristic): {'Yes' if is_anime else 'No'}"
    )

    info = "\n".join(lines)
    return total_grade, info


def grade_and_cache(torrent_id, attributes):
    """Grade attributes and store the result in the torrent's cache entry."""
    total_grade, info = grade_attributes(attributes)
    cache_grading_result(
        torrent_id, total_grade, info, attributes.get("download_link")
    )
    return total_grade, info


if __name__ == "__main__":
    main()


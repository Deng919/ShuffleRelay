"""Arrange a local playlist while keeping exactly one entry per input file."""

from pathlib import Path
import random
import re
import unicodedata


OPENING_SIZE = 8
PRIORITY_WINDOW = 20
NORMAL, PREFERRED, HIGH_PRIORITY = 1, 2, 4
LEVELS = {"普通": NORMAL, "优先": PREFERRED, "更优先": HIGH_PRIORITY}
ARTIST_SEPARATOR = re.compile(r"\s+_\s+|[、;；]")
DOWNLOAD_SUFFIX = re.compile(r"_(?:L|H)$")


def artist_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).split()).casefold()


def artist_names(path: Path) -> list[str]:
    _, separator, credit = path.stem.rpartition(" - ")
    if not separator:
        return []
    if path.suffix.lower() in {".ogg", ".mgg"}:
        credit = DOWNLOAD_SUFFIX.sub("", credit)
    return [name.strip() for name in ARTIST_SEPARATOR.split(credit) if name.strip()]


def song_title(path: Path) -> str:
    title, separator, _ = path.stem.rpartition(" - ")
    return title if separator else path.stem


def priority_weight(path: Path, weights: dict[str, int]) -> int:
    return max((weights.get(artist_key(artist), NORMAL) for artist in artist_names(path)), default=NORMAL)


def arrange_songs(
    songs: list[Path],
    weights: dict[str, int],
    separate_artists: bool,
    recent: list[str],
    rng: random.Random | None = None,
    *,
    priority_goal: int = 0,
) -> list[Path]:
    rng = rng or random.SystemRandom()
    normalized_weights = {artist_key(name): weight for name, weight in weights.items()}
    previous_opening = [str(Path(path)).casefold() for path in recent]
    recent_paths = set(previous_opening)
    if not normalized_weights and not separate_artists and not recent_paths:
        ordered = songs.copy()
        rng.shuffle(ordered)
        return ordered

    remaining = []
    for song in songs:
        artists = frozenset(map(artist_key, artist_names(song)))
        weight = priority_weight(song, normalized_weights)
        remaining.append((song, artists, weight, str(song).casefold() in recent_paths))

    ordered = []
    previous_artists = frozenset()
    window = min(PRIORITY_WINDOW, len(songs))
    goal_left = max(0, min(priority_goal, window, sum(row[2] > NORMAL for row in remaining)))
    while remaining:
        candidates = range(len(remaining))
        if goal_left and window - len(ordered) <= goal_left:
            candidates = [index for index in candidates if remaining[index][2] > NORMAL]
        if len(ordered) < OPENING_SIZE and recent_paths:
            fresh = [index for index in candidates if not remaining[index][3]]
            if fresh:
                candidates = fresh
            elif not ordered and len(remaining) > 1:
                different_start = [index for index in candidates
                                   if str(remaining[index][0]).casefold() != previous_opening[0]]
                if different_start:
                    candidates = different_start
        if separate_artists and previous_artists:
            separated = [index for index in candidates if previous_artists.isdisjoint(remaining[index][1])]
            if separated:
                candidates = separated
        index = rng.choices(candidates, weights=[remaining[index][2] for index in candidates])[0]
        song, previous_artists, weight, _ = remaining.pop(index)
        if weight > NORMAL and goal_left:
            goal_left -= 1
        ordered.append(song)
    return ordered

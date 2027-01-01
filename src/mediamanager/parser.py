"""Filename parsing using guessit, with corrections for names it gets wrong."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from guessit import guessit

from mediamanager.models import MediaType, ParsedInfo

# Names cameras and phones give to clips; guessit reads the digits as season and episode
_CAMERA_NAME = re.compile(
    r"^(IMG|DSCN?|DSCF|MVI|MOV|VID|PXL|GOPR|G[HXP]\d{2}|DJI)[ _-]?\d{3,}", re.IGNORECASE
)
_COPY_SUFFIX = re.compile(r"(?<=\S) \(\d{1,2}\)$")
_SEASON_FOLDER = re.compile(r"^(season|series|s)[ ._-]?\d{1,2}$|^specials$", re.IGNORECASE)
_EDITION_WORD = re.compile(
    r"\b(cut|edition|extended|unrated|uncut|theatrical|remastered|imax)\b", re.IGNORECASE
)
# First halves of title words that guessit takes for a release group
_TITLE_PREFIXES = {
    "spider", "ant", "x", "he", "she", "wall", "anti", "semi", "self", "half", "pre", "post",
    "non", "co", "re", "ex", "mid", "sub", "super", "ultra", "tick", "catch",
}
_GENERIC_NAMES = {
    "movie", "film", "video", "videos", "movies", "films", "media", "tv", "tv shows", "shows",
    "series", "downloads", "download", "complete", "incoming", "unsorted", "desktop",
}


@lru_cache(maxsize=20_000)
def _guess(name: str) -> dict:
    """Cached guessit result, so scanning a folder again is fast. Do not modify it."""
    return dict(guessit(name))


def _first(value):
    return value[0] if isinstance(value, list) else value


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text)).casefold()


def _is_generic(text: str) -> bool:
    return _words(text) in _GENERIC_NAMES


def classify_type(guess: dict) -> MediaType:
    """Determine movie vs TV from guessit output."""
    gtype = guess.get("type", "")
    if gtype == "movie":
        return MediaType.MOVIE
    if gtype == "episode":
        return MediaType.TV
    # Heuristic: if season/episode numbers exist, it's TV
    if "season" in guess or "episode" in guess:
        return MediaType.TV
    return MediaType.UNKNOWN


def _full_title(name: str, guess: dict) -> str:
    """The title including parts guessit splits off: 'Spider-', 'Part Two', '- Fallout'."""
    title = str(_first(guess["title"]))
    found = re.search(r"[\W_]+".join(map(re.escape, re.findall(r"[^\W_]+", title))) or "$^", name)
    if not found:
        return title

    # guessit drops the start of hyphenated first words, as in Spider-Man
    prefix = re.search(r"(?:[^\W_]+-)+$", name[: found.start()])
    if prefix:
        # Release groups come first only in all-lowercase names: sparks-inception.2010.mkv
        start = _words(prefix.group())
        is_group = start == _words(str(guess.get("release_group", ""))) and name.islower()
        if not is_group or start in _TITLE_PREFIXES:
            title = prefix.group() + title

    if guess.get("type") != "movie":
        return title
    extra_keys = [k for k in ("alternative_title", "part", "volume") if k in guess]
    if not extra_keys:
        return title

    # Everything between the title and the year belongs to the title
    year = re.search(rf"\b{guess['year']}\b", name[found.end():]) if "year" in guess else None
    if year:
        between = name[found.end() : found.end() + year.start()]
        between = " ".join(re.sub(r"[._()\[\]]+", " ", between).split()).strip(" -")
        if between and not _EDITION_WORD.search(between):
            separator = " - " if re.match(r"[\s._]*-", name[found.end():]) else " "
            return f"{title}{separator}{between}"

    alternative = guess.get("alternative_title", [])
    for text in alternative if isinstance(alternative, list) else [alternative]:
        title += f" - {text}"
    if "volume" in guess:
        title += f" Vol. {_first(guess['volume'])}"
    if "part" in guess:
        title += f" Part {_first(guess['part'])}"
    return title


def _use_folders(path: Path, guess: dict) -> tuple[str, dict]:
    """Fill in what the filename lacks from its folders. Returns (text, guess) to read."""
    parent, grandparent = path.parent.name, path.parent.parent.name
    name = path.name

    if guess.get("type") == "episode" or _SEASON_FOLDER.match(parent):
        if "title" in guess and "season" in guess:
            return name, guess
        if _SEASON_FOLDER.match(parent):
            if grandparent and not _is_generic(grandparent):
                season = "Season 0" if parent.lower() == "specials" else parent
                text = f"{grandparent}/{season}/{name}"
                from_path = _guess(text)
                if from_path.get("type") == "episode" and "title" in from_path:
                    return text, from_path
        elif "title" not in guess and parent and not _is_generic(parent):
            shown = _guess(parent + ".mkv")
            if "title" in shown:
                text = parent + "/" + name
                return text, {**shown, **guess, "title": shown["title"]}
        return name, guess

    if "year" not in guess:
        folder = _guess(parent + ".mkv") if parent else {}
        same = _words(str(_first(folder.get("title", "")))) == _words(path.stem)
        if folder.get("type") == "movie" and "year" in folder and "title" in folder:
            if same or _is_generic(path.stem):
                return parent, {**guess, **folder}
    return name, guess


def parse_filename(path: Path) -> ParsedInfo:
    """Parse a media file's name, and its folders where the name is not enough."""
    stem = _COPY_SUFFIX.sub("", path.stem)
    if _CAMERA_NAME.match(stem):
        return ParsedInfo(title=stem)

    path = path.with_name(stem + path.suffix)
    text, guess = _use_folders(path, _guess(path.name))

    media_type = classify_type(guess)
    if media_type == MediaType.TV and not guess.get("title"):
        return ParsedInfo(title=stem)  # An episode, but nothing says of which show
    episodes = guess.get("episode")
    episodes = episodes if isinstance(episodes, list) else [episodes]
    season = _first(guess.get("season"))
    year = _first(guess.get("year"))
    date = guess.get("date")
    if media_type == MediaType.TV and date and season is None and episodes == [None]:
        season = date.year  # Daily shows are filed by year
    else:
        date = None
    country = _first(guess.get("country")) if media_type == MediaType.TV else None
    episode_title = _first(guess.get("episode_title"))
    size = re.match(r"\d+", str(_first(guess.get("screen_size", ""))))

    return ParsedInfo(
        title=_full_title(text, guess) if guess.get("title") else stem,
        year=int(year) if year else None,
        media_type=media_type,
        season=int(season) if season is not None else None,
        episode=int(episodes[0]) if episodes[0] is not None else None,
        episode_end=int(episodes[-1]) if len(episodes) > 1 else None,
        episode_title=str(episode_title) if episode_title else None,
        date=date.isoformat() if date else None,
        country=getattr(country, "alpha2", None),
        disc=_first(guess.get("cd")),
        height=int(size.group()) if size else 0,
        raw_guess=guess,
    )

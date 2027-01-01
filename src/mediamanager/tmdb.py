"""TMDb API client for metadata fetching."""

from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, NamedTuple

import httpx

from mediamanager.models import MediaType, ParsedInfo, TmdbMetadata

BASE_URL = "https://api.themoviedb.org/3"

_DEFAULT_CACHE_DIR = Path.home() / ".mediamanager"
_DAY = 24 * 3600
_WEEK = 7 * _DAY
_ATTEMPTS = 3
_MISS = object()


class TmdbError(Exception):
    """A lookup failed, so whether there is a match is unknown."""


class Episode(NamedTuple):
    number: int
    title: str
    air_date: str | None  # YYYY-MM-DD


class MetadataCache:
    """Persistent JSON-file cache of TMDb answers."""

    def __init__(self, cache_dir: Path = _DEFAULT_CACHE_DIR):
        # v2: the first format also stored failed lookups and unchecked matches
        self._path = cache_dir / "tmdb_cache_v2.json"
        self._data: dict[str, list] = {}
        self._dirty = False
        try:
            data = json.loads(self._path.read_text())
            if isinstance(data, dict):
                self._data = data
        except (ValueError, OSError):
            pass

    def save(self) -> None:
        if not self._dirty:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, separators=(",", ":")))
        tmp.replace(self._path)
        self._dirty = False

    def get(self, key: str, max_age: float | None = None) -> Any:
        """The stored value, or _MISS. "No match" is asked again after a week."""
        if key not in self._data:
            return _MISS
        stored_at, value = self._data[key]
        if value is None:
            max_age = _WEEK
        if max_age is not None and time.time() - stored_at > max_age:
            return _MISS
        return value

    def put(self, key: str, value: Any) -> None:
        self._data[key] = [int(time.time()), value]
        self._dirty = True


def _normalize(title: str) -> str:
    """Lower case, without accents, punctuation or a leading article."""
    text = unicodedata.normalize("NFKD", title.replace("&", " and "))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = " ".join(re.findall(r"[^\W_]+", re.sub(r"['’]", "", text)))
    return re.sub(r"^(the|a|an) (?=.)", "", text)


def _similarity(wanted: str, name: str) -> float:
    a, b = _normalize(wanted), _normalize(name)
    if not a or not b:
        return 0.0
    # Same letters, different spacing: WALL-E, Wall E
    if a.replace(" ", "") == b.replace(" ", ""):
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def _year_of(date: str | None) -> int | None:
    return int(date[:4]) if date and date[:4].isdigit() else None


def pick_match(results: list[dict], parsed: ParsedInfo, is_tv: bool) -> TmdbMetadata | None:
    """The result that fits the filename, or None when none fits well enough."""
    best, best_score = None, 0.0
    for result in results:
        name = result.get("name" if is_tv else "title") or ""
        original = result.get("original_name" if is_tv else "original_title") or ""
        year = _year_of(result.get("first_air_date" if is_tv else "release_date"))
        title_score = max(_similarity(parsed.title, name), _similarity(parsed.title, original))
        gap = abs(year - parsed.year) if year and parsed.year else None

        if gap is not None and gap <= 1:
            # Borat (2006) is Borat: Cultural Learnings of... (2006)
            if _normalize(name).startswith(_normalize(parsed.title) + " "):
                title_score = max(title_score, 0.75)
            needed = 0.7 if gap == 0 else 0.85
        elif gap is not None and not is_tv:
            continue  # Another movie with the same name
        else:
            needed = 0.85  # For TV, the year in a filename may be that of the season
        if title_score < needed:
            continue

        score = title_score
        if gap is not None:
            score += 0.3 if gap == 0 else 0.15 if gap == 1 else 0
        if is_tv and parsed.country:
            score += 0.2 if parsed.country in (result.get("origin_country") or []) else 0
        if score > best_score:  # On a tie, TMDb's own order decides
            best = TmdbMetadata(tmdb_id=result["id"], title=name, year=year)
            best_score = score
    return best


class TmdbClient:
    def __init__(
        self,
        api_key: str,
        max_concurrent: int = 20,
        disk_cache: MetadataCache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._cache: dict[str, Any] = {}
        self._disk_cache = disk_cache
        # One lock per lookup, so ten episodes of a show cause one search
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._rejected: str | None = None
        self._client = httpx.AsyncClient(
            base_url=BASE_URL, params={"api_key": api_key}, timeout=10.0, transport=transport
        )

    async def close(self) -> None:
        if self._disk_cache:
            self._disk_cache.save()
        await self._client.aclose()

    async def _get(self, path: str, **params) -> dict | None:
        """The JSON answer, or None if TMDb has no such page. Raises TmdbError on failure."""
        reason = "no answer"
        for attempt in range(_ATTEMPTS):
            if self._rejected:
                raise TmdbError(self._rejected)
            delay = 0.5 * 2**attempt
            async with self._semaphore:
                try:
                    resp = await self._client.get(path, params=params)
                    if resp.status_code == 200:
                        return resp.json()
                    if resp.status_code == 404:
                        return None
                    if resp.status_code == 401:
                        self._rejected = "TMDb did not accept the API key"
                        continue
                    reason = f"TMDb answered with error {resp.status_code}"
                    if resp.status_code == 429:
                        wait = resp.headers.get("Retry-After", "")
                        delay = min(float(wait), 10) if wait.isdigit() else delay
                    elif resp.status_code < 500:
                        break
                except (httpx.HTTPError, ValueError) as e:
                    # Only the kind of error: its text can contain the address with the key
                    reason = f"connection problem ({type(e).__name__})"
            if attempt < _ATTEMPTS - 1:
                await asyncio.sleep(delay)
        raise TmdbError(self._rejected or reason)

    async def _cached(self, key: str, fetch, max_age: float | None = None) -> Any:
        """Value from memory, disk or fetch(). Failures are not stored."""
        async with self._locks[key]:
            if key in self._cache:
                return self._cache[key]
            value = self._disk_cache.get(key, max_age) if self._disk_cache else _MISS
            if value is _MISS:
                value = await fetch()
                if self._disk_cache:
                    self._disk_cache.put(key, value)
            self._cache[key] = value
            return value

    async def _search(self, parsed: ParsedInfo, is_tv: bool) -> TmdbMetadata | None:
        kind = "tv" if is_tv else "movie"
        year_param = "first_air_date_year" if is_tv else "year"

        async def fetch() -> dict | None:
            # With the year first; then without, as it may be off by one
            for with_year in (True, False) if parsed.year else (False,):
                params = {"query": parsed.title}
                if with_year:
                    params[year_param] = str(parsed.year)
                data = await self._get(f"/search/{kind}", **params)
                match = pick_match((data or {}).get("results") or [], parsed, is_tv)
                if match:
                    return {"id": match.tmdb_id, "title": match.title, "year": match.year}
            return None

        key = f"{kind}:{_normalize(parsed.title)}:{parsed.year}:{parsed.country or ''}"
        found = await self._cached(key, fetch)
        if not found:
            return None
        return TmdbMetadata(tmdb_id=found["id"], title=found["title"], year=found["year"])

    async def get_season_numbers(self, tv_id: int) -> list[int]:
        """Seasons of a show, without the specials."""

        async def fetch() -> list[int]:
            data = await self._get(f"/tv/{tv_id}")
            return [s["season_number"] for s in (data or {}).get("seasons") or []]

        numbers = await self._cached(f"show:{tv_id}", fetch, max_age=_DAY)
        return sorted(n for n in numbers if n > 0)

    async def get_episodes(self, tv_id: int, season: int) -> list[Episode]:
        """Episodes of a season, from one request."""

        async def fetch() -> list[list]:
            data = await self._get(f"/tv/{tv_id}/season/{season}")
            return [
                [e["episode_number"], e.get("name") or "", e.get("air_date") or None]
                for e in (data or {}).get("episodes") or []
            ]

        rows = await self._cached(f"episodes:{tv_id}:{season}", fetch, max_age=_DAY)
        # "Episode 3" is TMDb's stand-in for episodes without a title
        return [
            Episode(number, "" if re.fullmatch(r"Episode \d+", name) else name, aired)
            for number, name, aired in rows
        ]

    async def get_episode_title(self, tv_id: int, season: int, episode: int) -> str | None:
        for e in await self.get_episodes(tv_id, season):
            if e.number == episode:
                return e.title or None
        return None

    async def resolve(self, parsed: ParsedInfo) -> TmdbMetadata | None:
        """Resolve parsed info to TMDb metadata. Raises TmdbError if a search fails."""
        if parsed.media_type == MediaType.UNKNOWN:
            return None  # Camera clips and the like
        if parsed.media_type == MediaType.MOVIE:
            return await self._search(parsed, is_tv=False)

        meta = await self._search(parsed, is_tv=True)
        if meta and parsed.season is not None and parsed.episode is not None:
            try:
                meta.episode_title = await self.get_episode_title(
                    meta.tmdb_id, parsed.season, parsed.episode
                )
            except TmdbError:
                pass  # The show is still right; the filename may have the title
        return meta

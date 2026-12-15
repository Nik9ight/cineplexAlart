"""Star Cineplex's active public catalog, shared by Telegram listing commands."""
import re
from dataclasses import dataclass
from datetime import date, datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from .scraper import STOREFRONT

# The organization filter used by the Star Cineplex movies page.
ORG_ID = "0ab00001-0000-0000-0000-000000000001"
MOVIE_URL = "https://starcineplex.com/movies/"
SLUG = re.compile(r"(?:https://(?:www\.)?starcineplex\.com/movies/)?([a-z0-9-]{1,150})/?")
SECTIONS = {"/movies": "All movies", "/nowshowing": "Now showing", "/upcoming": "Coming soon",
            "/search": "Search results", "/watchlist": "Your watchlist"}


def slug_for(arg: str) -> str:
    match = SLUG.fullmatch(arg)
    if not match:
        raise ValueError("Enter a Star Cineplex movie URL or slug, for example avengers-doomsday.")
    return match[1]


@dataclass(frozen=True)
class Film:
    title: str
    url: str
    status: str = ""
    release: str = ""
    alternate: str = ""
    poster_url: str | None = None

    @property
    def slug(self):
        return urlparse(self.url).path.rstrip("/").split("/")[-1]

    def record(self):
        return {"movie_title": self.title, "movie_url": self.url, "movie_key": self.slug}

    @classmethod
    def from_data(cls, item):
        slug = slug_for(item["slug"])
        title = item["title"]["en"].strip()
        if not title or item["slug"] != slug:
            raise ValueError("Could not verify that movie.")
        status = ("Now showing" if item.get("isNowShowing") else
                  "Coming soon" if item.get("isUpcoming") else "Listed")
        local = item.get("localReleaseDate") if item.get("bdReleaseMode") == "date" else None
        release = ""
        try:
            day = date.fromisoformat(local or item.get("releaseDate") or "")
            release = ("BD release " if local else "Release ") + day.strftime("%d %b %Y")
        except ValueError:
            pass
        return cls(title, MOVIE_URL + slug, status, release, item["title"].get("bn") or "",
                   item.get("posterUrl"))


def lookup(arg: str) -> Film:
    slug = slug_for(arg)
    data = httpx.get(f"{STOREFRONT}/catalog/api/movies/{slug}", timeout=8).raise_for_status().json()
    film = Film.from_data(data)
    if film.slug != slug:
        raise ValueError("Could not verify that movie.")
    return film


def dhaka_today() -> str:
    return datetime.now(ZoneInfo("Asia/Dhaka")).date().isoformat()


def validate_date(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Use a valid show date in YYYY-MM-DD format.") from None
    if value < dhaka_today():
        raise ValueError("Choose today or a future date in Dhaka.")
    return value


def _update_alerts(record, changes):
    if "preferred_date" in changes:
        value = changes["preferred_date"]
        if value is not None and not SLUG.fullmatch(record["movie_url"]):
            raise ValueError("Show dates require a Star Cineplex movie URL.")
        record["preferred_date"] = validate_date(value)
    if "any_date" in changes:
        record["any_date"] = changes["any_date"]
    if not record.get("any_date", True) and not record.get("preferred_date"):
        raise ValueError("Select a preferred show date or enable Any date.")


def set_alerts(base, preferences, movie_key: str, **changes) -> dict:
    records = [m.movie_record() for m in base.watched(preferences)]
    for record in records:
        if record["movie_key"] == movie_key:
            _update_alerts(record, changes)
            return {"watchlist": records}
    raise ValueError("That movie is no longer on your watchlist.")


def edit_watchlist(base, preferences, action: str, film: Film, **alerts) -> dict:
    """Compute a single change against the latest list, under the shared check lock."""
    records = [m.movie_record() for m in base.watched(preferences)]
    existing = next((r for r in records if Film(r["movie_title"], r["movie_url"]).slug == film.slug), None)
    if action == "remove":
        if not existing:
            raise ValueError("That movie is no longer on your watchlist.")
        records.remove(existing)
    else:
        if existing and action != "first":
            if not alerts.get("preferred_date"):
                raise ValueError(f"Already tracking this movie. Edit its alerts or use /date {film.slug} YYYY-MM-DD.")
            # A dated add edits the existing record without moving it or changing its key.
            _update_alerts(existing, alerts)
            return {"watchlist": records}
        if existing:
            records.remove(existing)
        record = existing or {**film.record(), "any_date": True}
        _update_alerts(record, alerts)
        # Preserve the original title-derived key for installations predating the watchlist.
        original = base.with_preferences({k: v for k, v in preferences.items() if k != "watchlist"})
        if Film(original.movie_title, original.movie_url).slug == film.slug:
            record["movie_key"] = original.movie_key
        if any(r["movie_key"] == record["movie_key"] for r in records):
            raise ValueError("That movie conflicts with an existing watchlist entry.")
        records.insert(0 if action == "first" else len(records), record)
    return {"watchlist": records}


def listings(command: str, query: str) -> list[Film]:
    params = {"listing": "active", "orgId": ORG_ID}
    data = httpx.get(f"{STOREFRONT}/catalog/api/movies", params=params, timeout=8).raise_for_status().json()
    if not isinstance(data, list):
        raise ValueError("Unexpected catalog response. Try again later.")
    films = {}
    for item in data:
        try:
            film = Film.from_data(item)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if command in {"/nowshowing", "/upcoming"} and film.status != SECTIONS[command]:
            continue
        if command == "/search":
            text = f"{film.title} {film.alternate} {film.slug.replace('-', ' ')}".casefold()
            if not all(word in text for word in query.casefold().replace("-", " ").split()):
                continue
        films[film.slug] = film
    return sorted(films.values(), key=lambda f: f.title.casefold())

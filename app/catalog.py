"""Star Cineplex's active public catalog, shared by Telegram listing commands."""
import re
from dataclasses import dataclass
from datetime import date
from urllib.parse import urlparse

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
        return cls(title, MOVIE_URL + slug, status, release, item["title"].get("bn") or "")


def lookup(arg: str) -> Film:
    slug = slug_for(arg)
    data = httpx.get(f"{STOREFRONT}/catalog/api/movies/{slug}", timeout=8).raise_for_status().json()
    film = Film.from_data(data)
    if film.slug != slug:
        raise ValueError("Could not verify that movie.")
    return film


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

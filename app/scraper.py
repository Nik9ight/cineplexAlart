
"""Read Star Cineplex's public schedule or a configured HTML listing."""
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from .config import Settings

TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\s?(?:AM|PM)\b", re.I)
STOREFRONT = "https://api.kichole.com"


@dataclass
class BranchResult:
    name: str
    status: str
    is_primary: bool = False
    booking_url: str | None = None
    detail: str = ""


@dataclass
class ScanResult:
    movie_found: bool = False
    poster_url: str | None = None
    page_url: str | None = None
    branches: list[BranchResult] = field(default_factory=list)
    backdrop_url: str | None = None
    # The first active alert uses branches. Both enabled adds one more set.
    preferred_branches: list[BranchResult] = field(default_factory=list)

    def alert_groups(self, s: Settings):
        return zip(s.alert_dates, (self.branches, self.preferred_branches))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower())


def title_matches(text: str, tokens: list[str]) -> bool:
    n = _norm(text)
    return all(t in n.split() or t in n for t in tokens)


def find_movie_links(html: str, base_url: str, tokens: list[str]) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[str] = []

    for a in soup.find_all("a", href=True):
        blob = " ".join([
            a.get_text(" ", strip=True),
            a.get("title", ""),
            a["href"].replace("-", " ").replace("_", " ").replace("/", " "),
        ] + [img.get("alt", "") for img in a.find_all("img")])

        if title_matches(blob, tokens):
            url = urljoin(base_url, a["href"])
            if url.startswith("http") and url not in found:
                found.append(url)

    return found[:6]


def _is_disabled(a, blocked: re.Pattern) -> bool:
    classes = " ".join(a.get("class", [])).lower()

    if "disabled" in classes or a.get("aria-disabled", "").lower() == "true":
        return True

    return bool(blocked.search(a.get_text(" ", strip=True)))


def _branch_context(a, names: list[str]):
    """Find the smallest block naming exactly one branch and containing a showtime."""
    node = a

    for _ in range(7):
        node = node.parent

        if node is None:
            break

        text = node.get_text(" ", strip=True)

        if len(text) > 2000:
            break

        hits = [n for n in names if n.lower() in text.lower()]

        if len(hits) > 1:
            break

        if len(hits) == 1 and TIME_RE.search(text):
            return hits[0], text

    return None, ""


def parse_movie_page(html: str, page_url: str, s: Settings):
    """Returns (movie_found, poster_url, {branch_name: BranchResult})."""
    soup = BeautifulSoup(html, "html.parser")
    page_text = soup.get_text(" ", strip=True)

    if not title_matches(page_text, s.movie_tokens):
        return False, None, {}

    poster = None
    og = soup.find("meta", property="og:image")

    if og and og.get("content"):
        poster = urljoin(page_url, og["content"])
    else:
        for img in soup.find_all("img"):
            if title_matches(img.get("alt", ""), s.movie_tokens) and img.get("src"):
                poster = urljoin(page_url, img["src"])
                break

    blocked = re.compile(s.blocked_regex, re.I)
    booking = re.compile(s.booking_regex, re.I)
    results: dict[str, BranchResult] = {}

    for name in s.known_branches:
        if name.lower() in page_text.lower():
            results[name] = BranchResult(
                name,
                "NOT_LIVE",
                detail="Listed, no bookable show yet",
            )

    for a in soup.find_all("a", href=True):
        label = a.get_text(" ", strip=True)

        if not (
            booking.search(a["href"])
            or booking.search(label)
            or TIME_RE.search(label)
        ):
            continue

        if _is_disabled(a, blocked):
            continue

        branch, ctx = _branch_context(a, s.known_branches)

        if not branch:
            continue

        url = urljoin(page_url, a["href"])

        if not url.startswith("http"):
            continue

        cur = results.get(branch)

        if cur is None or cur.status != "LIVE":
            results[branch] = BranchResult(
                branch,
                "LIVE",
                booking_url=url,
                detail=TIME_RE.search(ctx).group(0) + " show found",
            )

    return True, poster, results


def _selling_online(show: dict, now: datetime) -> bool:
    if (show["status"] != "Selling"
            or show["effectiveSalesChannel"] not in {"Both", "Online"}
            or show["availableSeats"] <= 0
            or show["onlineSeats"] + show["sharedSeats"] <= 0):
        return False
    start = datetime.fromisoformat(f"{show['date']}T{show['time']}").replace(tzinfo=now.tzinfo)
    cutoff = timedelta(minutes=max(0, show["effectiveOnlineSalesCutoffMinutes"]))
    return now < start - cutoff


def _scan_storefront(s: Settings, client: httpx.Client, slug: str) -> ScanResult:
    # The movie HTML is a loading screen. Use the same public data as the movie page.
    movie = client.get(f"{STOREFRONT}/catalog/api/movies/{slug}").raise_for_status().json()
    if movie["slug"] != slug or not title_matches(movie["title"]["en"], s.movie_tokens):
        raise ValueError("MOVIE_URL does not match MOVIE_TITLE")
    shows = client.get(
        f"{STOREFRONT}/inventory/api/shows", params={"movieId": movie["id"]}
    ).raise_for_status().json()
    if not isinstance(shows, list):
        raise ValueError("Unexpected Star Cineplex schedule format")

    # Show times are local to the cinema, independent of the dashboard timezone.
    now = datetime.now(ZoneInfo("Asia/Dhaka"))
    selling = [x for x in shows if x["movieId"] == movie["id"]
               and (s.any_date or x["date"] == s.preferred_date)
               and _selling_online(x, now)]
    venues = {}
    if selling:
        data = client.get(f"{STOREFRONT}/catalog/api/venues").raise_for_status().json()
        venues = {v["id"]: v["name"]["en"] for v in data if v["isActive"]}

    selling.sort(key=lambda x: (x["date"], x["time"]))
    seat_pages = {}
    groups = [_select_shows(s, client, venues, selling, day, seat_pages) for day in s.alert_dates]
    return ScanResult(True, movie.get("posterUrl"), s.movie_url, groups[0],
                      movie.get("backdropUrl") or movie.get("bannerUrl"),
                      groups[1] if len(groups) > 1 else [])


def _select_shows(s, client, venues, selling, day, seat_pages):
    results = {
        name: BranchResult(name, "NOT_LIVE", s.primary_keyword in name.lower(),
                           detail="No shows currently on sale online")
        for name in s.known_branches
    }
    # Allow a second show if the earliest link fails, but cap requests during outages.
    attempts = {}
    for show in selling:
        if day and show["date"] != day:
            continue
        venue = venues.get(show["venueId"], "").casefold()
        matches = [b for b in results.values() if b.name.casefold() in venue]
        if len(matches) != 1:
            continue
        branch = matches[0]
        if branch.booking_url or attempts.get(branch.name, 0) >= 2:
            continue
        attempts[branch.name] = attempts.get(branch.name, 0) + 1
        url = urljoin(s.movie_url, f"/shows/{show['id']}/seats")
        try:
            if url not in seat_pages:
                seat_pages[url] = client.get(url)
            response = seat_pages[url]
            if str(response.url).rstrip("/") != url:
                raise ValueError("Seat link redirected away from the show")
            # The website can deny EC2 access even while the inventory API
            # confirms online sales. Keep the official link for the user's browser.
            if response.status_code != 403:
                response.raise_for_status()
        except (httpx.HTTPError, ValueError) as exc:
            branch.detail = f"Link failed verification ({exc})"
            continue
        branch.status = "LIVE"
        branch.booking_url = url
        branch.detail = f"{show['date']} {show['time']} (Dhaka) · {show['availableSeats']} seats"
        if response.status_code == 403:
            branch.detail += " · Seat page unverified (HTTP 403)"

    return sorted(results.values(), key=lambda b: (not b.is_primary, b.name))


def scan(s: Settings, client: httpx.Client | None = None) -> ScanResult:
    own = client is None

    client = client or httpx.Client(
        headers={"User-Agent": s.user_agent},
        timeout=8,
        follow_redirects=True,
    )

    out = ScanResult()
    merged: dict[str, BranchResult] = {}

    try:
        page = urlparse(s.movie_url)
        movie_path = re.fullmatch(r"/movies/([a-z0-9-]+)/?", page.path)
        if page.hostname in {"starcineplex.com", "www.starcineplex.com"} and movie_path:
            return _scan_storefront(s, client, movie_path[1])
        if s.preferred_date:
            raise ValueError("The HTML listing cannot verify show dates.")

        candidates: list[str] = []

        # Check the direct movie URL first.
        if s.movie_url:
            candidates.append(s.movie_url)

        # Homepage/listing failure must not stop the direct movie check.
        for u in s.start_urls:
            try:
                r = client.get(u)
                r.raise_for_status()

                candidates.append(str(r.url))
                candidates.extend(
                    find_movie_links(r.text, str(r.url), s.movie_tokens)
                )

            except httpx.HTTPError as e:
                print(f"Listing page skipped: {u} ({e})")
                continue

        seen = set()
        unique_candidates = [
            c for c in candidates
            if not (c in seen or seen.add(c))
        ][:8]

        for url in unique_candidates:
            try:
                r = client.get(url)
                r.raise_for_status()

            except httpx.HTTPError as e:
                print(f"Movie candidate skipped: {url} ({e})")
                continue

            found, poster, branches = parse_movie_page(
                r.text, str(r.url), s
            )

            if not found:
                continue

            out.movie_found = True
            out.page_url = out.page_url or str(r.url)
            out.poster_url = out.poster_url or poster

            for name, b in branches.items():
                if (
                    name not in merged
                    or (
                        b.status == "LIVE"
                        and merged[name].status != "LIVE"
                    )
                ):
                    merged[name] = b

        # Independently verify each booking link.
        for b in merged.values():
            if b.status == "LIVE" and b.booking_url:
                try:
                    chk = client.get(b.booking_url)

                    if chk.status_code >= 400:
                        raise ValueError(f"HTTP {chk.status_code}")

                except Exception as e:
                    b.status = "NOT_LIVE"
                    b.detail = f"Link failed verification ({e})"
                    b.booking_url = None

    finally:
        if own:
            client.close()

    for name in s.known_branches:
        b = merged.get(name) or BranchResult(
            name,
            "NOT_LISTED",
            detail=(
                "Movie page not found"
                if not out.movie_found
                else "Branch not listed"
            ),
        )

        b.is_primary = s.primary_keyword in name.lower()
        out.branches.append(b)

    out.branches.sort(key=lambda b: (not b.is_primary, b.name))

    return out

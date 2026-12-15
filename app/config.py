
"""Environment defaults and persistent tracker preferences."""
import os
import re
from dataclasses import dataclass, field, replace

from dotenv import load_dotenv

load_dotenv()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _list(name: str, default: str) -> list[str]:
    return [
        x.strip()
        for x in os.getenv(name, default).split(",")
        if x.strip()
    ]


def _tokens(title: str) -> list[str]:
    return [
        t
        for t in re.sub(r"[^a-z0-9 ]+", " ", title.lower()).split()
        if t
    ]


def any_date_enabled(record: dict) -> bool:
    # Before independent alerts, a saved date meant preferred-only.
    return record.get("any_date", not record.get("preferred_date"))


@dataclass(frozen=True)
class Settings:
    movie_title: str
    movie_tokens: list[str]
    movie_key: str
    base_url: str
    start_urls: list[str]
    movie_url: str
    primary_keyword: str
    known_branches: list[str]
    check_minutes: int
    timezone: str
    db_path: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    email_from: str
    admin_token: str
    blocked_regex: str
    booking_regex: str
    user_agent: str
    telegram_bot_token: str = field(default="", repr=False)
    telegram_admin_id: int | None = None
    telegram_alerts: bool = True
    preferred_date: str | None = None
    any_date: bool = True

    @property
    def alert_dates(self) -> list[str | None]:
        return ([None] if self.any_date else []) + ([self.preferred_date] if self.preferred_date else [])

    @property
    def alert_label(self) -> str:
        return " + ".join(f"Preferred date · {day}" if day else "Any date" for day in self.alert_dates)

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_admin_id and self.telegram_alerts)

    def with_preferences(self, preferences: dict):
        fields = {"movie_title", "movie_url", "known_branches", "primary_keyword",
                  "check_minutes", "telegram_alerts"}
        changes = {k: v for k, v in preferences.items() if k in fields}
        if preferences.get("watchlist"):
            first = preferences["watchlist"][0]
            changes.update(movie_title=first["movie_title"], movie_url=first["movie_url"],
                           movie_key=first["movie_key"], movie_tokens=_tokens(first["movie_title"]),
                           preferred_date=first.get("preferred_date"), any_date=any_date_enabled(first))
        elif "movie_title" in changes:
            changes["movie_tokens"] = _tokens(changes["movie_title"])
            changes["movie_key"] = "-".join(changes["movie_tokens"])
        return replace(self, **changes)

    def movie_record(self) -> dict:
        return {"movie_title": self.movie_title, "movie_url": self.movie_url,
                "movie_key": self.movie_key, "preferred_date": self.preferred_date, "any_date": self.any_date}

    def watched(self, preferences: dict) -> list["Settings"]:
        current = self.with_preferences(preferences)
        # Existing installations start with their previously selected movie.
        if "watchlist" not in preferences:
            return [current]
        return [
            replace(current, movie_title=m["movie_title"], movie_url=m["movie_url"],
                    movie_key=m["movie_key"], movie_tokens=_tokens(m["movie_title"]),
                    preferred_date=m.get("preferred_date"), any_date=any_date_enabled(m))
            for m in preferences["watchlist"]
        ]

    @property
    def smtp_configured(self) -> bool:
        return bool(
            self.smtp_host
            and self.smtp_user
            and self.smtp_password
        )


def load_settings() -> Settings:
    title = os.getenv("MOVIE_TITLE", "Avengers: Doomsday")

    base = os.getenv(
        "STAR_BASE_URL",
        "https://starcineplex.com"
    ).rstrip("/")

    tokens = _tokens(title)
    check_minutes = int(os.getenv("CHECK_EVERY_MINUTES", "1"))
    if check_minutes < 1:
        raise ValueError("CHECK_EVERY_MINUTES must be at least 1")
    admin_id = os.getenv("TELEGRAM_ADMIN_ID", "").strip()
    if admin_id and (not admin_id.isdecimal() or int(admin_id) <= 0):
        raise ValueError("TELEGRAM_ADMIN_ID must be a positive numeric user ID")

    return Settings(
        movie_title=title,
        movie_tokens=tokens,
        movie_key="-".join(tokens),

        base_url=base,

        start_urls=_list(
            "START_URLS",
            base + "/"
        ),

        movie_url=os.getenv(
            "MOVIE_URL",
            base + "/movies/avengers-doomsday"
        ).strip(),

        primary_keyword=os.getenv(
            "PRIMARY_BRANCH_KEYWORD",
            "bashundhara"
        ).lower(),

        known_branches=_list(
            "KNOWN_BRANCHES",
            "Bashundhara City,SKS Tower,Shimanto Shambhar"
        ),

        check_minutes=check_minutes,

        timezone=os.getenv(
            "TIMEZONE",
            "Asia/Dhaka"
        ),

        db_path=os.getenv(
            "DB_PATH",
            "data/tracker.db"
        ),

        smtp_host=os.getenv("SMTP_HOST", ""),
        smtp_port=int(os.getenv("SMTP_PORT", "587")),
        smtp_user=os.getenv("SMTP_USER", ""),
        smtp_password=os.getenv("SMTP_PASSWORD", ""),

        email_from=os.getenv(
            "EMAIL_FROM",
            os.getenv("SMTP_USER", "")
        ),

        admin_token=os.getenv("ADMIN_TOKEN", ""),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_admin_id=int(admin_id) if admin_id else None,

        blocked_regex=os.getenv(
            "BLOCKED_REGEX",
            r"sold\s*out|coming\s*soon|notify|unavailable|houseful|not\s*available|closed"
        ),

        booking_regex=os.getenv(
            "BOOKING_REGEX",
            r"book|ticket|seat|buy|showtime|show-time|checkout"
        ),

        user_agent=os.getenv(
            "USER_AGENT",
            "Mozilla/5.0 (compatible; StarCineplexTicketTracker/1.0; personal-use)"
        ),
    )

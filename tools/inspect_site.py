"""Run python -m tools.inspect_site to check the public schedule without sending mail."""
from app.config import load_settings
from app.scraper import scan

s = load_settings()
r = scan(s)
print("Movie found on site :", r.movie_found)
print("Movie page          :", r.page_url)
print("Poster              :", r.poster_url)
for b in r.branches:
    print(f"  {'*' if b.is_primary else ' '} {b.name:<22} {b.status:<11} {b.booking_url or ''}  {b.detail}")

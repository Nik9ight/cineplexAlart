# Repository Guidelines

## Project Structure & Module Organization

- `app/main.py` defines the FastAPI routes and starts APScheduler. `app/config.py` loads environment settings.
- `app/scraper.py` finds movie pages and verifies booking links. `app/monitor.py` coordinates each scan, saves results through `app/db.py` (SQLite), and sends alerts through `app/notifier.py` (SMTP).
- `app/telegram.py` handles private bot commands and Telegram alerts. Keep bot credentials in the environment and mock Telegram requests in tests.
- `static/` contains the dashboard's HTML, CSS, and JavaScript. FastAPI serves these files directly, so frontend changes need no build step.
- `tests/` covers parsing, scheduling, bot commands, and delivery. `tools/inspect_site.py` checks the live site.

## Build, Test, and Development Commands

From the repository root, use Python 3.12 and PowerShell. Create and activate a virtual environment, then install the pinned dependencies.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

For initial setup, copy `.env.example` to `.env`. Set a random `ADMIN_TOKEN` for dashboard actions and configure SMTP for email. Keep credentials and local databases out of Git.

- `uvicorn app.main:app --port 8000 --workers 1` starts the dashboard at `http://localhost:8000`. Each worker starts its own scheduler, so use one to avoid duplicate checks.
- `python -m pytest -q` runs the offline test suite.
- `python -m tools.inspect_site` prints live branch statuses and booking links without sending email.
- `docker build -t star-cineplex-tracker .` builds the deployment image.

## Coding Style & Naming Conventions

Use four spaces for Python, `snake_case` for functions and variables, and `PascalCase` for classes. Follow existing type hints and relative imports in `app/`. Use two spaces and `camelCase` in JavaScript. No formatter or linter is configured.

## Testing Guidelines

Name pytest files `test_*.py` and functions `test_*`. Use HTML samples for parser tests. For monitoring tests, pass fake scan and send functions to `run_check` and use a temporary SQLite database.

Cover sold-out links, primary-branch ordering, and retries after SMTP failures. Verify that repeated checks send only one successful alert per movie, branch, recipient, and date preference. No coverage threshold is configured.

## Commit & Pull Request Guidelines

Follow the short, imperative subjects in Git history, such as `Fix movie page scanning`. For pull requests, describe the behavior change, link relevant issues, and report test results. Include screenshots for dashboard changes.

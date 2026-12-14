"""Shared helpers for the Hevy <-> Garmin agents (Hevy write API, mapping, time)."""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

import requests

from hevy2garmin.config import load_config
from hevy2garmin.mapper import fit_exercise_strings, lookup_exercise

log = logging.getLogger("agents")
HEVY_URL = "https://api.hevyapp.com/v1"


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


class Hevy:
    """Minimal Hevy API v1 client with the write calls hevy2garmin lacks."""

    def __init__(self, api_key: str) -> None:
        self.s = requests.Session()
        self.s.headers.update({"api-key": api_key, "Accept": "application/json"})

    def _req(self, method: str, path: str, **kw) -> dict:
        for attempt in range(4):
            r = self.s.request(method, f"{HEVY_URL}{path}", timeout=30, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** (attempt + 1))
                continue
            if not r.ok:
                raise RuntimeError(f"Hevy {method} {path} -> {r.status_code}: {r.text[:300]}")
            time.sleep(0.4)
            return r.json() if r.content else {}
        raise RuntimeError(f"Hevy {method} {path}: too many retries")

    def paged(self, path: str, key: str, page_size: int = 10, max_pages: int = 50):
        page = 1
        while page <= max_pages:
            data = self._req("GET", path, params={"page": page, "pageSize": page_size})
            yield from data.get(key, [])
            if page >= data.get("page_count", page):
                return
            page += 1

    def routines(self) -> list[dict]:
        return list(self.paged("/routines", "routines"))

    def recent_workouts(self, since: datetime) -> list[dict]:
        out = []
        for w in self.paged("/workouts", "workouts"):
            if parse_time(w.get("start_time")) < since:
                break
            out.append(w)
        return out

    def exercise_templates(self) -> list[dict]:
        return list(self.paged("/exercise_templates", "exercise_templates", page_size=100))

    def create_workout(self, workout: dict) -> dict:
        return self._req("POST", "/workouts", json={"workout": workout})

    def update_routine(self, routine_id: str, routine: dict) -> dict:
        return self._req("PUT", f"/routines/{routine_id}", json={"routine": routine})


def hevy_client() -> Hevy:
    key = os.environ.get("HEVY_API_KEY") or load_config().get("hevy_api_key")
    if not key:
        raise SystemExit("No Hevy API key (set it in the hevy2garmin dashboard or HEVY_API_KEY).")
    return Hevy(key)


def garmin_client():
    from hevy2garmin.garmin import get_client

    cfg = load_config()
    return get_client(cfg.get("garmin_email"), cfg.get("garmin_password"))


def parse_time(raw: str | None) -> datetime:
    """Parse Hevy ISO times and Garmin 'YYYY-MM-DD HH:MM:SS' (GMT) times to aware UTC."""
    if not raw:
        return datetime.min.replace(tzinfo=timezone.utc)
    raw = raw.strip().replace(" ", "T")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def garmin_key(title: str, template_id: str | None) -> tuple[str | None, str | None]:
    """(category, exerciseName) Garmin strings for a Hevy exercise."""
    cat, sub, _ = lookup_exercise(title, template_id)
    return fit_exercise_strings(cat, sub)

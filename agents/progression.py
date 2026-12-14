"""Agent 3 — carry each session's progress into the Hevy routines (double progression).

For every routine, take the most recent Hevy workout done from it (by routine_id or
title) that is newer than the routine's last update. For each exercise:
  * the routine's target weight becomes the heaviest weight you actually used;
  * if every working set reached the top of the rep range, add an increment
    (PROG_INC_KG, default 2.5 kg; PROG_INC_DUMBBELL_KG, default 2 kg, for dumbbells).
Bodyweight exercises (no weight logged) are left alone.
Then `hevy2garmin sync-routines` re-sends the updated routines to the watch.
"""

from __future__ import annotations

import argparse
import copy
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from common import hevy_client, parse_time, setup_logging

log = logging.getLogger("agents.progression")


def _norm(s: str | None) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def increment_for(title: str) -> float:
    if "dumbbell" in title.lower():
        return float(os.environ.get("PROG_INC_DUMBBELL_KG", "2"))
    return float(os.environ.get("PROG_INC_KG", "2.5"))


def last_session(routine: dict, workouts: list[dict]) -> dict | None:
    updated = parse_time(routine.get("updated_at"))
    for w in workouts:  # newest first
        same = w.get("routine_id") == routine["id"] or _norm(w.get("title")) == _norm(
            routine.get("title")
        )
        if same and parse_time(w.get("end_time")) > updated:
            return w
    return None


def progress_routine(routine: dict, workout: dict) -> tuple[dict | None, list[str]]:
    """Return (PUT body or None if unchanged, human-readable changes)."""
    done = {}
    for e in workout.get("exercises", []):
        done.setdefault(e["exercise_template_id"], []).extend(
            s for s in e.get("sets", []) if s.get("type") in (None, "normal", "failure", "dropset")
        )
    changes: list[str] = []
    new_ex = []
    for e in routine.get("exercises", []):
        e2 = copy.deepcopy(e)
        sets = done.get(e["exercise_template_id"]) or []
        weights = [s["weight_kg"] for s in sets if s.get("weight_kg")]
        if weights:
            target = max(weights)
            rr = next((s.get("rep_range") for s in e["sets"] if s.get("rep_range")), None)
            top = rr.get("end") if rr else None
            planned = [s for s in e["sets"] if s.get("type") != "warmup"]
            at_top = [s for s in sets if s.get("weight_kg") == target]
            if (
                top
                and len(sets) >= len(planned)
                and all((s.get("reps") or 0) >= top for s in at_top)
            ):
                target = round(target + increment_for(e["title"]), 2)
            old = next((s.get("weight_kg") for s in e["sets"] if s.get("type") != "warmup"), None)
            if old != target:
                changes.append(f"{e['title']}: {old or '—'} → {target} kg")
                for s in e2["sets"]:
                    if s.get("type") != "warmup":
                        s["weight_kg"] = target
        new_ex.append(
            {
                "exercise_template_id": e2["exercise_template_id"],
                "superset_id": e2.get("superset_id"),
                "rest_seconds": e2.get("rest_seconds"),
                "notes": e2.get("notes") or "",
                "sets": [
                    {
                        k: s[k]
                        for k in (
                            "type",
                            "weight_kg",
                            "reps",
                            "distance_meters",
                            "duration_seconds",
                            "rep_range",
                        )
                        if s.get(k) is not None
                    }
                    for s in e2["sets"]
                ],
            }
        )
    if not changes:
        return None, []
    return {
        "title": routine["title"],
        "notes": routine.get("notes") or "",
        "exercises": new_ex,
    }, changes


def run(dry_run: bool = False, days: int = 14) -> int:
    hevy = hevy_client()
    workouts = hevy.recent_workouts(datetime.now(timezone.utc) - timedelta(days=days))
    updated = 0
    for r in hevy.routines():
        w = last_session(r, workouts)
        if not w:
            continue
        body, changes = progress_routine(r, w)
        if not body:
            continue
        log.info("%s — %s", r["title"], "; ".join(changes))
        if dry_run:
            print(json.dumps(body, ensure_ascii=False, indent=1))
        else:
            hevy.update_routine(r["id"], body)
        updated += 1
    return updated


if __name__ == "__main__":
    setup_logging()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--days", type=int, default=14)
    a = p.parse_args()
    run(a.dry_run, a.days)

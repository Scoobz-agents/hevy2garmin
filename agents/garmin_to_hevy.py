"""Agent 2a — copy strength sessions logged on the Garmin watch into Hevy.

A Garmin strength activity is copied when:
  * it ended at least GRACE_MINUTES ago (gives Hevy time to sync if you logged there),
  * no Hevy workout overlaps it in time (if one does, Hevy is the source of truth and
    hevy2garmin's own sync merges it into the watch activity instead),
  * it has at least one ACTIVE set with an identified exercise.

Exercises are matched back to Hevy templates, preferring the routine the activity was
started from (the watch names the activity after the workout), then your other
routines, then your recent workouts, then Hevy's full exercise library.
Stateless: once copied, the new Hevy workout overlaps the activity, so it is skipped next run.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from common import env_int, garmin_client, garmin_key, hevy_client, iso_z, parse_time, setup_logging

from hevy2garmin.mapper import HEVY_TO_GARMIN

log = logging.getLogger("agents.garmin_to_hevy")
TAG = "Importé depuis la montre Garmin"


def _norm(s: str | None) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


class TemplateIndex:
    """Garmin (category, name) -> Hevy exercise_template_id, with priorities."""

    def __init__(self) -> None:
        self.by_pair: dict[tuple[str, str], str] = {}
        self.by_cat: dict[str, list[str]] = {}
        self.titles: dict[str, str] = {}

    def add(self, title: str, template_id: str, *, override: bool = False) -> None:
        cat, name = garmin_key(title, template_id)
        self.titles.setdefault(template_id, title)
        if not cat:
            return
        if name and (override or (cat, name) not in self.by_pair):
            self.by_pair[(cat, name)] = template_id
        lst = self.by_cat.setdefault(cat, [])
        if template_id not in lst:
            (lst.insert(0, template_id) if override else lst.append(template_id))

    def resolve(self, cat: str | None, name: str | None) -> str | None:
        if not cat:
            return None
        if name and (cat, name) in self.by_pair:
            return self.by_pair[(cat, name)]
        cands = self.by_cat.get(cat) or []
        return cands[0] if cands else None


def build_index(
    routine: dict | None, routines: list[dict], workouts: list[dict], templates: list[dict] | None
) -> TemplateIndex:
    idx = TemplateIndex()
    if routine:  # highest priority: the routine being performed
        for e in routine.get("exercises", []):
            idx.add(e["title"], e["exercise_template_id"], override=True)
    for r in routines:
        for e in r.get("exercises", []):
            idx.add(e["title"], e["exercise_template_id"])
    for w in workouts:
        for e in w.get("exercises", []):
            idx.add(e["title"], e["exercise_template_id"])
    if templates:  # Hevy library: only titles hevy2garmin knows how to map
        known = {_norm(t) for t in HEVY_TO_GARMIN}
        for t in templates:
            if _norm(t.get("title")) in known:
                idx.add(t["title"], t["id"])
    return idx


def pick_routine(activity: dict, routines: list[dict]) -> dict | None:
    name = _norm(activity.get("activityName"))
    for r in routines:
        if _norm(r.get("title")) and _norm(r.get("title")) in name:
            return r
    return None


def activity_window(activity: dict) -> tuple[datetime, datetime]:
    start = parse_time(activity.get("startTimeGMT"))
    dur = float(activity.get("elapsedDuration") or activity.get("duration") or 0)
    return start, start + timedelta(seconds=max(dur, 60))


def overlaps(
    a: tuple[datetime, datetime], b: tuple[datetime, datetime], slack_min: int = 15
) -> bool:
    slack = timedelta(minutes=slack_min)
    return a[0] - slack < b[1] and b[0] - slack < a[1]


def sets_to_exercises(exercise_sets: dict, idx: TemplateIndex) -> tuple[list[dict], list[str]]:
    """Group consecutive ACTIVE sets of the same exercise into Hevy exercises."""
    exercises: list[dict] = []
    unmapped: list[str] = []
    last_tid = None
    for s in exercise_sets.get("exerciseSets") or []:
        if s.get("setType") != "ACTIVE":
            continue
        cands = sorted(s.get("exercises") or [], key=lambda e: -(e.get("probability") or 0))
        cat, name = (cands[0].get("category"), cands[0].get("name")) if cands else (None, None)
        tid = idx.resolve(cat, name)
        reps = s.get("repetitionCount")
        weight_g = s.get("weight")
        weight = round(weight_g / 1000, 2) if weight_g and weight_g > 0 else None
        if tid is None:
            unmapped.append(f"{cat or '?'}/{name or '?'}: {reps or '?'} reps x {weight or 0} kg")
            continue
        new_set = {
            "type": "normal",
            "weight_kg": weight,
            "reps": int(reps) if reps else None,
            "distance_meters": None,
            "duration_seconds": None,
            "rpe": None,
        }
        if not reps:  # timed set (e.g. plank)
            new_set["duration_seconds"] = int(float(s.get("duration") or 0)) or None
        if tid != last_tid:
            exercises.append(
                {"exercise_template_id": tid, "superset_id": None, "notes": "", "sets": []}
            )
            last_tid = tid
        exercises[-1]["sets"].append(new_set)
    return exercises, unmapped


def run(dry_run: bool = False, days: int = 3) -> int:
    grace = env_int("G2H_GRACE_MINUTES", 30)
    now = datetime.now(timezone.utc)
    hevy = hevy_client()
    garmin = garmin_client()

    since = now - timedelta(days=days)
    acts = (
        garmin.get_activities_by_date(
            since.date().isoformat(), now.date().isoformat(), "strength_training"
        )
        or []
    )
    if not acts:
        log.info("Aucune activité de musculation Garmin récente.")
        return 0
    routines = hevy.routines()
    workouts = hevy.recent_workouts(since - timedelta(days=30))
    hevy_windows = [(parse_time(w["start_time"]), parse_time(w["end_time"])) for w in workouts]
    templates = None
    created = 0

    for act in acts:
        win = activity_window(act)
        label = f"{act.get('activityName')} ({act.get('startTimeLocal')})"
        if now - win[1] < timedelta(minutes=grace):
            log.info("%s: terminée il y a moins de %d min, on attend.", label, grace)
            continue
        if "hevy2garmin" in (act.get("description") or ""):
            continue  # this activity came from Hevy in the first place
        if any(overlaps(win, hw) for hw in hevy_windows):
            log.info("%s: déjà présente dans Hevy, rien à faire.", label)
            continue
        sets = garmin.get_activity_exercise_sets(act["activityId"]) or {}
        routine = pick_routine(act, routines)
        idx = build_index(routine, routines, workouts, None)
        exercises, unmapped = sets_to_exercises(sets, idx)
        if unmapped:
            templates = templates if templates is not None else hevy.exercise_templates()
            idx = build_index(routine, routines, workouts, templates)
            exercises, unmapped = sets_to_exercises(sets, idx)
        if not exercises:
            log.warning("%s: aucune série exploitable, ignorée.", label)
            continue
        desc = TAG
        if unmapped:
            desc += "\nSéries non reconnues :\n" + "\n".join(f"- {u}" for u in unmapped)
        workout = {
            "title": routine["title"] if routine else (act.get("activityName") or "Musculation"),
            "description": desc,
            "start_time": iso_z(win[0]),
            "end_time": iso_z(win[1]),
            "is_private": False,
            "exercises": exercises,
        }
        if dry_run:
            print(json.dumps(workout, ensure_ascii=False, indent=1))
        else:
            hevy.create_workout(workout)
            log.info("%s: copiée dans Hevy (%d exercices).", label, len(exercises))
        created += 1
    return created


if __name__ == "__main__":
    setup_logging()
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--days", type=int, default=int(os.environ.get("G2H_DAYS", "3")))
    a = p.parse_args()
    run(a.dry_run, a.days)

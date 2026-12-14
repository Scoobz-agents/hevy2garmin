"""Offline end-to-end test of agents/ (Garmin -> Hevy copy and routine progression)."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agents"))

import garmin_to_hevy as g2h
import progression as prog

from hevy2garmin.routine import routine_to_garmin_workout


def _watch_session(push: dict, start: datetime) -> tuple[dict, list[dict]]:
    """A strength activity as the watch records it after following the Push workout."""
    steps = [
        s
        for s in routine_to_garmin_workout(push)["workoutSegments"][0]["workoutSteps"]
        if s["stepType"]["stepTypeKey"] == "interval"
    ]
    plan = [(e, s) for e in push["exercises"] for s in e["sets"]]
    sets = []
    for (e, s), st in zip(plan, steps):
        top = s["rep_range"]["end"]
        reps = top if e["title"].startswith("Incline") else top - 2
        sets.append(
            {
                "setType": "ACTIVE",
                "repetitionCount": reps,
                "weight": (s["weight_kg"] or 20) * 1000,
                "duration": 40,
                "exercises": [
                    {"category": st["category"], "name": st["exerciseName"], "probability": 100}
                ],
            }
        )
        sets.append({"setType": "REST", "duration": 90, "exercises": []})
    sets.append(
        {
            "setType": "ACTIVE",
            "repetitionCount": 10,
            "weight": 0,
            "exercises": [{"category": "SLED", "name": "X", "probability": 60}],
        }
    )
    act = {
        "activityId": 123,
        "activityName": push["title"],
        "startTimeGMT": start.strftime("%Y-%m-%d %H:%M:%S"),
        "startTimeLocal": "x",
        "duration": 3600,
        "description": None,
    }
    return act, sets


class _FakeHevy:
    def __init__(self, routines):
        self._routines, self.workouts, self.updates = routines, [], []

    def routines(self):
        return self._routines

    def recent_workouts(self, since):
        return list(reversed(self.workouts))

    def exercise_templates(self):
        return []

    def create_workout(self, w):
        self.workouts.append(dict(w, id="new", routine_id=None))

    def update_routine(self, rid, body):
        self.updates.append((rid, body))


def test_watch_session_copied_to_hevy_then_routine_progresses(monkeypatch):
    routines = json.loads((ROOT / "tests/fixtures/agents_routines.json").read_text())
    for r in routines:
        r["updated_at"] = "2020-01-01T00:00:00Z"
    push = routines[1]
    act, sets = _watch_session(push, datetime.now(timezone.utc) - timedelta(hours=2))

    class _FakeGarmin:
        def get_activities_by_date(self, *a):
            return [act]

        def get_activity_exercise_sets(self, i):
            return {"exerciseSets": sets}

    hevy = _FakeHevy(routines)
    monkeypatch.setattr(g2h, "hevy_client", lambda: hevy)
    monkeypatch.setattr(g2h, "garmin_client", lambda: _FakeGarmin())
    monkeypatch.setattr(prog, "hevy_client", lambda: hevy)

    assert g2h.run() == 1
    w = hevy.workouts[0]
    assert w["title"] == push["title"]
    assert [e["exercise_template_id"] for e in w["exercises"]] == [
        e["exercise_template_id"] for e in push["exercises"]
    ]
    assert w["exercises"][0]["sets"][0]["weight_kg"] == 55.0
    assert w["exercises"][0]["sets"][0]["reps"] == 10
    assert "SLED/X" in w["description"]
    assert g2h.run() == 0  # no duplicate on the next run

    assert prog.run() == 1
    _, body = hevy.updates[0]
    assert body["exercises"][0]["sets"][0]["weight_kg"] == 57.5  # top of range: +2.5 kg
    assert body["exercises"][1]["sets"][0]["weight_kg"] == 45  # not reached: unchanged
    assert body["exercises"][0]["sets"][0]["rep_range"] == {"start": 6, "end": 10}


def test_routine_steps_show_rep_range():
    push = json.loads((ROOT / "tests/fixtures/agents_routines.json").read_text())[1]
    step = routine_to_garmin_workout(push)["workoutSegments"][0]["workoutSteps"][0]
    assert step["description"] == "6-10 reps"

"""The week as data. The page draws only what is in here, and every item says where it came from."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .settings import Work

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass
class Item:
    start: str
    end: str
    title: str
    source: str

    def __post_init__(self):
        for t in (self.start, self.end):
            if not HHMM.match(t):
                raise ValueError(f"time must be HH:MM, got {t!r}")

    @property
    def hour(self) -> int:
        return int(self.start[:2])


@dataclass
class Wind:
    knots: int
    side: str          # the spot's label, for example "N" or "S"
    kiteable: bool
    sky: str           # sun | cloud | drizzle | rain
    source: str
    temp: int | None = None   # the day's high in degrees Celsius, when the source has it
    deg: int | None = None    # the wind's bearing (where it comes from) at the day's strongest hour


@dataclass
class Snow:
    """One resort on one day: the forecast at its top and, on a day its own report covers, whether it is open.
    A number the source did not have is None, and the page shows it as unknown, never as zero."""
    resort: str                     # the resort's label in the settings
    source: str
    new_cm: int | None = None       # the snow forecast to fall in the day, in cm
    high: int | None = None         # the day's forecast highest and lowest temperature, in degrees Celsius
    low: int | None = None
    run: str | None = None          # the forecast model's run, YYYYMMDDHH in UTC
    status: str | None = None       # the resort's own words for the day, as reported ("CLOSED FOR SKIING")
    lifts_open: int | None = None
    lifts_total: int | None = None
    km_open: float | None = None    # length of runs open, and in all, in km
    km_total: float | None = None
    report: str | None = None       # why the resort's report gave nothing: "not updated" or "not read"


@dataclass
class Day:
    date: date
    items: list[Item] = field(default_factory=list)
    off: str | None = None          # a holiday name: no work band that day
    notes: list[str] = field(default_factory=list)
    wind: Wind | None = None
    snow: list[Snow] = field(default_factory=list)   # one per resort that answered; a missing resort is unknown
    work: Work | None = None        # this day's own work band, for a day spent in another time zone; None uses the page's


@dataclass
class Week:
    monday: date
    days: list[Day]
    notes: list[str] = field(default_factory=list)

    @classmethod
    def empty(cls, monday: date) -> "Week":
        if monday.weekday() != 0:
            raise ValueError(f"a week starts on a Monday, {monday} is not one")
        return cls(monday, [Day(monday + timedelta(i)) for i in range(7)])

    @property
    def title(self) -> str:
        sun = self.monday + timedelta(6)
        return f"{self.monday:%d/%m} - {sun:%d/%m}"

    def day(self, d: date) -> Day | None:
        return next((x for x in self.days if x.date == d), None)


def to_dict(w: Week) -> dict:
    out = asdict(w)
    out["monday"] = w.monday.isoformat()
    for d in out["days"]:
        d["date"] = d["date"].isoformat()
    return out


def _work(x: dict) -> Work:
    return Work(weekdays=list(x.get("weekdays", [])), core=tuple(x["core"]) if x.get("core") else None,
                flex=[tuple(f) for f in x.get("flex", [])])


def from_dict(d: dict) -> Week:
    days = [Day(date=date.fromisoformat(x["date"]),
                items=[Item(**i) for i in x.get("items", [])],
                off=x.get("off"), notes=list(x.get("notes", [])),
                wind=Wind(**x["wind"]) if x.get("wind") else None,
                snow=[Snow(**y) for y in x.get("snow", [])],
                work=_work(x["work"]) if x.get("work") else None) for x in d["days"]]
    return Week(date.fromisoformat(d["monday"]), days, list(d.get("notes", [])))


def save_week(w: Week, path: Path) -> None:
    Path(path).write_text(json.dumps(to_dict(w), indent=2, ensure_ascii=False) + "\n")


def load_week(path: Path) -> Week:
    return from_dict(json.loads(Path(path).read_text()))

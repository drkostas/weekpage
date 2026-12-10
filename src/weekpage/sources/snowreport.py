"""Snow at Greek ski resorts from snowreport.gr: its snow forecast for a point on the mountain, and each resort's
own report of whether it is open.

Each resort in `[[snow.resorts]]` gives the forecast point (`lat`, `lon` and `elevation`, best the top of the
resort) and its page name on the site as `snowreport` (the part of the address before `/indexen.html`). For every
day of the week in the snow season the source reads the snow forecast to fall and the lowest and highest
temperature, and on a day the resort's report covers, its status and how many lifts and km of runs are open.

A report the site says was not updated today is not used, because its dated sections then repeat old figures, so
those days stay unknown. A request that fails is a warning, and what it would have given stays unknown. The site
allows reading these pages. Keep the requests few, once a week per resort is enough."""
from __future__ import annotations

import html
import json
import re
from datetime import date
from typing import Callable

import httpx

from .. import __version__
from ..model import Snow, Week
from ..settings import Resort, Settings

FORECAST = "https://forecast.snowreport.gr/en/snow/snow_data.php"
REPORT = "https://www.snowreport.gr/{slug}/indexen.html"
HEADERS = {"User-Agent": f"weekpage/{__version__}"}
STALE = "it was not updated today"
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def forecast_params(resort: Resort) -> dict:
    p = {"latlon": f"{resort.lat},{resort.lon}", "dur": 0, "lang": "en"}
    if resort.elevation is not None:
        p["alt"] = resort.elevation
    return p


def fetch_forecast(resort: Resort) -> str:
    r = httpx.get(FORECAST, params=forecast_params(resort), headers=HEADERS, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.text


def fetch_report(slug: str) -> str:
    r = httpx.get(REPORT.format(slug=slug), headers=HEADERS, timeout=30, follow_redirects=True)
    r.raise_for_status()
    return r.text


def _whole(x) -> int | None:
    return None if x is None else round(x)


def forecast(text: str) -> tuple[dict[date, dict], str | None]:
    """The forecast's days: {date: {"new_cm", "high", "low"}} and the model run. The answer is JSON, sometimes a
    JSON string that holds the JSON. `snowtot`, `tmpmax` and `tmpmin` hold one value per day of `day_dates`; a
    column whose length does not match is left unknown rather than lined up with the wrong days."""
    d = json.loads(text)
    if isinstance(d, str):
        d = json.loads(d)
    days = [date.fromisoformat(x) for x in d["day_dates"]]
    col = lambda k: d[k] if isinstance(d.get(k), list) and len(d[k]) == len(days) else [None] * len(days)
    out = {day: {"new_cm": _whole(new), "high": _whole(high), "low": _whole(low)}
           for day, new, high, low in zip(days, col("snowtot"), col("tmpmax"), col("tmpmin"))}
    run = d.get("model_run")
    return out, str(run) if run else None


def _lines(page: str) -> list[str]:
    page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    return [x for x in (html.unescape(y).strip() for y in re.sub(r"(?s)<[^>]+>", "\n", page).split("\n")) if x]


def _km(line: str) -> float | None:
    m = re.fullmatch(r"([\d.]+)\s*km", line)
    return float(m.group(1)) if m else None


def report(page: str, week_days: list[date]) -> tuple[dict[date, dict], str | None]:
    """The report's dated sections that fall on `week_days`: {date: {"status", "lifts_open", ...}}, and why the
    report was not used when it was not. A section is a weekday, its DD/MM date, the status line, then LIFTS with
    open/total, then km open, "of total" and km in all."""
    lines = _lines(page)
    at = next((i for i, x in enumerate(lines) if x.startswith("Last Update")), None)
    if at is None or at + 1 >= len(lines):
        return {}, "it says nothing of when it was updated"
    if lines[at + 1].lower() == "not today":
        return {}, STALE
    by_md = {(d.day, d.month): d for d in week_days}
    out = {}
    for i, x in enumerate(lines[:-1]):
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", lines[i + 1])
        if x not in WEEKDAYS or not m or (int(m.group(1)), int(m.group(2))) not in by_md:
            continue
        day = by_md[(int(m.group(1)), int(m.group(2)))]
        if WEEKDAYS[day.weekday()] != x:
            continue                         # a date on another weekday is another year's, not this week's
        part = lines[i + 2:i + 12]
        got = {"status": None, "lifts_open": None, "lifts_total": None, "km_open": None, "km_total": None}
        if part and part[0] != "LIFTS":
            got["status"] = part[0]
        if "LIFTS" in part:
            j = part.index("LIFTS")
            lm = re.fullmatch(r"(\d+)/(\d+)", part[j + 1]) if j + 1 < len(part) else None
            if lm:
                got["lifts_open"], got["lifts_total"] = int(lm.group(1)), int(lm.group(2))
            if j + 4 < len(part) and part[j + 3] == "of total":
                got["km_open"], got["km_total"] = _km(part[j + 2]), _km(part[j + 4])
        out[day] = got
    return out, None


class SnowreportSource:
    name = "snow:snowreport"

    def __init__(self, fetch_forecast: Callable[[Resort], str] = fetch_forecast,
                 fetch_report: Callable[[str], str] = fetch_report):
        self.fetch_forecast, self.fetch_report = fetch_forecast, fetch_report

    def fill(self, week: Week, settings: Settings) -> list[str]:
        days = [d for d in week.days if settings.snow.shows(d.date)]
        if not days:
            return []          # no day of this week is in the season: nothing to ask
        warnings = []
        for resort in settings.snow.resorts:
            fc, run, rep, state = {}, None, {}, None
            try:
                fc, run = forecast(self.fetch_forecast(resort))
            except Exception as e:
                warnings.append(f"snow forecast {resort.label} could not be read: {e}")
            slug = resort.extra.get("snowreport")
            if slug:
                try:
                    rep, why = report(self.fetch_report(slug), [d.date for d in days])
                    if why:
                        warnings.append(f"snow report {resort.label} not used: {why}")
                        state = "not updated" if why == STALE else "not read"
                except Exception as e:
                    warnings.append(f"snow report {resort.label} could not be read: {e}")
                    state = "not read"
            for day in days:
                if day.date in fc or day.date in rep:
                    day.snow.append(Snow(resort=resort.label, source=self.name, run=run if day.date in fc else None,
                                         report=state, **fc.get(day.date, {}), **rep.get(day.date, {})))
        return warnings

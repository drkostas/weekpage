import json
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest

from weekpage.gather import default_sources
from weekpage.model import Snow, Week, Wind, from_dict, to_dict
from weekpage.render import banner, lifts, render_html, snow_run
from weekpage.settings import Resort, SnowRule, load_settings
from weekpage.sources.snowreport import HEADERS, SnowreportSource, forecast, forecast_params, report

ROOT = Path(__file__).parents[1]
S = load_settings(ROOT / "examples" / "settings.toml")
BOWL = Resort(label="Bowl", name="Upper bowl", lat=46.5, lon=8.0, elevation=2400, extra={"snowreport": "bowl"})
PINES = Resort(label="Pines", name="Pine ridge", lat=46.6, lon=8.1, elevation=1800, extra={"snowreport": "pines"})
SNOWY = replace(S, snow=SnowRule(resorts=[BOWL, PINES]))
WINTER = date(2026, 12, 14)      # a Monday in the default season
AUTUMN = date(2026, 10, 19)      # a Monday outside it


# Stand-ins in the shape the site answers in, with invented numbers. The forecast holds one value per day of
# day_dates in snowtot, tmpmax and tmpmin, and 3-hourly values (stamp, icon) that day_offsets and day_lengths
# index, which this source does not read.

def forecast_text(first: date, days: int = 17, run: str = "2026121306", twice: bool = False, **cols) -> str:
    dates = [(first + timedelta(i)).isoformat() for i in range(days)]
    d = {"day_dates": dates, "day_offsets": [i * 8 for i in range(days)], "day_lengths": [8] * days,
         "stamp": [1800000000 + 10800 * i for i in range(days * 8)], "icon": ["cloud.png"] * (days * 8),
         "snowtot": cols.get("snowtot", [round(0.6 * i, 4) for i in range(days)]),
         "tmpmax": cols.get("tmpmax", [-1.4 + 0.5 * i for i in range(days)]),
         "tmpmin": cols.get("tmpmin", [-6.6 + 0.5 * i for i in range(days)]),
         "description": {str(i): "<b>made-up words</b>" for i in range(days)}, "model_run": run}
    text = json.dumps(d)
    return json.dumps(text) if twice else text


def report_page(updated: str, sections: list[tuple]) -> str:
    """A resort page with its update line and dated sections: (weekday, "DD/MM", status or None, "open/total",
    km open, km in all)."""
    rows = "".join(f"<div><b>{wd}</b><span>{dm}</span></div>" + (f"<h4>{st}</h4>" if st else "")
                   + f"<p>LIFTS</p><p>{lf}</p><p>{a} km</p><small>of total</small><p>{b}  km</p><ul><li>A lift</li></ul>"
                   for wd, dm, st, lf, a, b in sections)
    return (f"<html><head><style>.x {{}}</style><script>var a = '<b>Monday</b>';</script></head><body>"
            f"<td>Last Update:</td><td>{updated}</td><p>About the resort.</p>{rows}</body></html>")


OPEN_AND_CLOSED = report_page("Today 08:15", [("Monday", "14/12", "CLOSED FOR SKIING", "0/9", "0", "6.5"),
                                              ("Tuesday", "15/12", "OPEN", "5/9", "3.5", "6.5")])


# settings

def test_the_season_runs_from_december_to_march_and_wraps_the_new_year():
    rule = SnowRule(resorts=[BOWL])
    assert rule.season == ((12, 1), (3, 31))
    assert [rule.in_season(date(2026, m, d)) for m, d in [(11, 30), (12, 1), (1, 15), (3, 31), (4, 1), (7, 1)]] == [
        False, True, True, True, False, False]


def test_a_season_inside_one_year_does_not_wrap():
    rule = SnowRule(season=((2, 1), (2, 28)), resorts=[BOWL])
    assert rule.in_season(date(2027, 2, 10)) and not rule.in_season(date(2026, 12, 10))


def test_without_resorts_no_day_shows_snow():
    assert SnowRule().in_season(WINTER) and not SnowRule().shows(WINTER)
    assert all(not S.snow.shows(d.date) for d in Week.empty(WINTER).days), "the example's [snow] is a comment"


def test_a_week_is_in_season_when_its_thursday_is():
    rule = SnowRule()
    assert rule.week_in_season(date(2026, 11, 30))       # Thursday 3 December
    assert not rule.week_in_season(date(2026, 11, 23))   # Thursday 26 November
    assert not rule.week_in_season(date(2027, 3, 29))    # Thursday 1 April


def test_the_snow_settings_load(tmp_path):
    (tmp_path / "s.toml").write_text('[snow]\nseason = ["11-15", "04-15"]\nbanner = "art/snow.png"\n'
                                     '[[snow.resorts]]\nlabel = "Bowl"\nname = "Upper bowl"\nlat = 46.5\nlon = 8.0\n'
                                     'elevation = 2400\nsnowreport = "bowl"\n')
    s = load_settings(tmp_path / "s.toml")
    assert s.snow.season == ((11, 15), (4, 15)) and s.snow.banner == tmp_path / "art" / "snow.png"
    assert s.snow.resorts == [BOWL]


def test_a_file_without_snow_keeps_the_defaults(tmp_path):
    (tmp_path / "s.toml").write_text("")
    assert load_settings(tmp_path / "s.toml").snow == SnowRule()


def test_a_season_date_that_is_not_a_day_is_refused(tmp_path):
    (tmp_path / "s.toml").write_text('[snow]\nseason = ["12-01", "02-30"]\n')
    with pytest.raises(ValueError):
        load_settings(tmp_path / "s.toml")


# the forecast

def test_the_forecast_is_asked_for_the_resorts_point_with_a_plain_user_agent():
    assert forecast_params(BOWL) == {"latlon": "46.5,8.0", "alt": 2400, "dur": 0, "lang": "en"}
    assert "alt" not in forecast_params(replace(BOWL, elevation=None))
    assert HEADERS["User-Agent"].startswith("weekpage/")


def test_a_forecast_sent_as_a_json_string_is_read_the_same():
    plain, twice = forecast(forecast_text(WINTER)), forecast(forecast_text(WINTER, twice=True))
    assert plain == twice and plain[1] == "2026121306"


def test_each_days_numbers_are_lined_up_by_its_date():
    days, run = forecast(forecast_text(date(2026, 12, 10), snowtot=[0.0, 0.0, 0.0, 0.0, 4.6397] + [0.0] * 12,
                                       tmpmax=[0.0] * 4 + [-3.6] + [0.0] * 12, tmpmin=[0.0] * 4 + [-9.4] + [0.0] * 12))
    assert days[WINTER] == {"new_cm": 5, "high": -4, "low": -9}, "the fifth day, 14 December, not the week's first"
    assert len(days) == 17 and min(days) == date(2026, 12, 10)


def test_a_column_that_does_not_match_the_days_stays_unknown():
    days, _ = forecast(forecast_text(WINTER, snowtot=[1.0] * 16))       # one value short: cannot be lined up
    assert all(v["new_cm"] is None for v in days.values()) and days[WINTER]["high"] is not None


# the report

def test_a_closed_and_an_open_section_fill_their_days():
    got, why = report(OPEN_AND_CLOSED, [WINTER + timedelta(i) for i in range(7)])
    assert why is None
    assert got[WINTER] == {"status": "CLOSED FOR SKIING", "lifts_open": 0, "lifts_total": 9, "km_open": 0.0,
                           "km_total": 6.5}
    assert got[WINTER + timedelta(1)] == {"status": "OPEN", "lifts_open": 5, "lifts_total": 9, "km_open": 3.5,
                                          "km_total": 6.5}
    assert len(got) == 2


def test_a_report_not_updated_today_is_not_used():
    page = OPEN_AND_CLOSED.replace("Today 08:15", "not today")
    assert report(page, [WINTER + timedelta(i) for i in range(7)]) == ({}, "it was not updated today")
    assert report("<p>nothing here</p>", [WINTER]) == ({}, "it says nothing of when it was updated")


def test_a_section_outside_the_week_or_on_another_weekday_is_left_out():
    page = report_page("Today 08:15", [("Sunday", "13/12", "OPEN", "3/9", "2", "6.5"),
                                       ("Wednesday", "14/12", "OPEN", "3/9", "2", "6.5")])
    assert report(page, [WINTER + timedelta(i) for i in range(7)]) == ({}, None)


# the source

def test_the_source_fills_each_resort_and_day_from_both_reads():
    asked = []

    def fc(resort):
        asked.append(("forecast", resort.label))
        return forecast_text(date(2026, 12, 13))

    def rp(slug):
        asked.append(("report", slug))
        return OPEN_AND_CLOSED
    w = Week.empty(WINTER)
    assert SnowreportSource(fc, rp).fill(w, SNOWY) == []
    assert asked == [("forecast", "Bowl"), ("report", "bowl"), ("forecast", "Pines"), ("report", "pines")]
    monday = w.days[0].snow
    assert [x.resort for x in monday] == ["Bowl", "Pines"] and monday[0].source == "snow:snowreport"
    assert (monday[0].new_cm, monday[0].run, monday[0].status, monday[0].lifts_open) == (1, "2026121306",
                                                                                       "CLOSED FOR SKIING", 0)
    assert w.days[2].snow[0].status is None and w.days[2].snow[0].new_cm == 2, "no report that day, a forecast"


def test_a_week_outside_the_season_asks_nothing():
    def boom(*a):
        raise AssertionError("asked outside the season")
    w = Week.empty(AUTUMN)
    assert SnowreportSource(boom, boom).fill(w, SNOWY) == []
    assert all(d.snow == [] for d in w.days)


def test_a_failed_read_is_a_warning_and_leaves_its_part_unknown():
    def down(*a):
        raise OSError("no route")
    w = Week.empty(WINTER)
    warnings = SnowreportSource(down, lambda slug: OPEN_AND_CLOSED).fill(w, replace(SNOWY, snow=SnowRule(resorts=[BOWL])))
    assert warnings == ["snow forecast Bowl could not be read: no route"]
    assert [len(d.snow) for d in w.days] == [1, 1, 0, 0, 0, 0, 0], "only the two reported days have anything"
    assert w.days[0].snow[0].new_cm is None and w.days[0].snow[0].run is None and w.days[0].snow[0].lifts_total == 9
    w = Week.empty(WINTER)
    warnings = SnowreportSource(down, down).fill(w, SNOWY)
    assert len(warnings) == 4 and all(d.snow == [] for d in w.days)


def test_each_reading_says_why_its_report_gave_nothing():
    fresh, stale = OPEN_AND_CLOSED, OPEN_AND_CLOSED.replace("Today 08:15", "not today")
    one = replace(SNOWY, snow=SnowRule(resorts=[BOWL]))

    def read(page):
        w = Week.empty(WINTER)
        SnowreportSource(lambda r: forecast_text(WINTER), page).fill(w, one)
        return {x.report for d in w.days for x in d.snow}

    def down(slug):
        raise OSError("no route")
    assert read(lambda slug: fresh) == {None}
    assert read(lambda slug: stale) == {"not updated"}
    assert read(down) == {"not read"}


def test_a_stale_report_is_a_warning_and_its_days_keep_the_forecast_only():
    w = Week.empty(WINTER)
    stale = OPEN_AND_CLOSED.replace("Today 08:15", "not today")
    warnings = SnowreportSource(lambda r: forecast_text(WINTER), lambda slug: stale).fill(
        w, replace(SNOWY, snow=SnowRule(resorts=[BOWL])))
    assert warnings == ["snow report Bowl not used: it was not updated today"]
    assert w.days[0].snow[0].status is None and w.days[0].snow[0].new_cm == 0


def test_the_source_runs_when_a_resort_names_its_page():
    names = lambda s: [x.name for x in default_sources(s)]
    assert "snow:snowreport" in names(SNOWY)
    assert "snow:snowreport" not in names(S)
    assert "snow:snowreport" not in names(replace(S, snow=SnowRule(resorts=[replace(BOWL, extra={})])))


def test_a_week_with_snow_round_trips():
    w = Week.empty(WINTER)
    w.days[2].snow.append(Snow(resort="Bowl", source="snow:snowreport", new_cm=12, high=-4, low=-9, run="2026121306",
                               status="OPEN", lifts_open=5, lifts_total=9, km_open=3.5, km_total=6.5))
    assert from_dict(to_dict(w)) == w
    old = to_dict(Week.empty(WINTER))
    for d in old["days"]:
        del d["snow"]
    assert from_dict(old) == Week.empty(WINTER), "a week saved before snow existed still loads"


# the page

def boxes(html: str) -> list[str]:
    """The day box of each day, in order."""
    return ["snow" if '<div class="snow">' in col.split('<div class="rows">')[0] else "wind"
            for col in html.split('<div class="abs col"')[1:]]


def day_box(html: str, i: int) -> str:
    return html.split('<div class="abs col"')[1 + i].split('<div class="rows">')[0]


def test_in_season_the_day_box_shows_snow_and_outside_it_the_wind():
    w = Week.empty(date(2027, 3, 29))         # Monday to Wednesday in season, Thursday 1 April on
    for d in w.days:
        d.wind = Wind(knots=20, side="N", kiteable=True, sky="sun", source="forecast")
    assert boxes(render_html(w, SNOWY)) == ["snow"] * 3 + ["wind"] * 4
    assert boxes(render_html(w, S)) == ["wind"] * 7, "without resorts the page is as it was"


def test_the_report_reads_as_closed_open_or_nothing():
    s = lambda **k: Snow(resort="Bowl", source="t", **k)
    assert lifts(s(status="CLOSED FOR SKIING", lifts_open=0, lifts_total=9)) == "closed"
    assert lifts(s(status="OPEN", lifts_open=5, lifts_total=9)) == "open 5/9"
    assert lifts(s(lifts_open=0, lifts_total=9)) == "lifts 0/9"
    assert lifts(s(new_cm=3)) == "", "a day the report does not cover says nothing about it"


def test_the_snow_line_shows_each_resorts_numbers():
    w = Week.empty(WINTER)
    w.days[0].snow = [Snow(resort="Bowl", source="t", new_cm=12, high=-4, low=-9, status="OPEN", lifts_open=5,
                           lifts_total=9),
                      Snow(resort="Pines", source="t", new_cm=None, high=1, low=None)]
    monday = day_box(render_html(w, SNOWY), 0)
    assert '>Bowl</span><span class="temp">-9/-4&deg;' in monday and "new 12cm &middot; open 5/9<" in monday
    assert '>Pines</span><span class="temp">?/1&deg;' in monday and "new ?cm<" in monday


def test_a_resort_with_no_reading_says_it_could_not_be_read():
    w = Week.empty(WINTER)
    w.days[0].snow = [Snow(resort="Bowl", source="t", new_cm=0, high=-4, low=-9)]
    html = render_html(w, SNOWY)
    assert day_box(html, 0).count("could not be read") == 1 and "new 0cm<" in day_box(html, 0)
    assert day_box(html, 1).count("could not be read") == 2, "no reading for either resort is unknown, never zero"


def test_only_the_first_two_resorts_fit_the_box():
    third = Resort(label="Third", name="A third", lat=46.0, lon=8.0)
    html = render_html(Week.empty(WINTER), replace(S, snow=SnowRule(resorts=[BOWL, PINES, third])))
    assert ">Pines<" in html and ">Third<" not in html


def test_the_legend_says_once_when_the_lift_reports_were_stale():
    w = Week.empty(WINTER)
    for d in w.days:
        d.snow = [Snow(resort=r, source="t", new_cm=0, run="2026121306", report="not updated") for r in ("Bowl", "Pines")]
    html = render_html(w, SNOWY)
    assert "forecast 13/12 06:00 UTC \u00b7 lift reports not updated at print" in html
    assert html.count("not updated at print") == 1, "said once for the page, not in every box"
    for d in w.days:
        for x in d.snow:
            x.report = None
    assert "lift reports" not in render_html(w, SNOWY), "a fresh report gives no note"
    w.days[0].snow[0].report = "not read"
    assert "forecast 13/12 06:00 UTC \u00b7 lift reports could not be read" in render_html(w, SNOWY)


def test_the_legend_names_the_newest_forecast_run():
    w = Week.empty(WINTER)
    w.days[0].snow = [Snow(resort="Bowl", source="t", run="2026121300")]
    w.days[1].snow = [Snow(resort="Bowl", source="t", run="2026121306"), Snow(resort="Pines", source="t")]
    assert snow_run(w) == "13/12 06:00 UTC" and "forecast 13/12 06:00 UTC" in render_html(w, SNOWY)
    assert snow_run(Week.empty(WINTER)) is None and 'class="run"' not in render_html(Week.empty(WINTER), SNOWY)


def test_the_banner_follows_the_season(tmp_path):
    snowy = replace(SNOWY, snow=replace(SNOWY.snow, banner=tmp_path / "snow.png"))
    assert banner(Week.empty(WINTER), snowy) == tmp_path / "snow.png"
    assert banner(Week.empty(AUTUMN), snowy) == S.art.banner
    assert banner(Week.empty(WINTER), SNOWY) == S.art.banner, "no season banner: the page's banner all year"


def test_the_snow_box_keeps_the_hour_rows_in_place_and_its_longest_lines_fit(tmp_path):
    """The hour labels at the left are placed for the wind box's height, so the snow box must be as tall. And the
    longest lines must fit the box, measured from the font file the PDF embeds, as the note rows are (Chromium on
    Linux rounds each character on screen, the printed PDF does not)."""
    import pymupdf as fitz
    from playwright.sync_api import sync_playwright
    from weekpage.render import FONTS, LOAD_FONTS
    long = [replace(BOWL, label="Northbowl"), replace(PINES, label="Pineridge")]     # nine letters, as README says
    w = Week.empty(date(2027, 3, 29))
    w.days[0].snow = [Snow(resort=r.label, source="t", new_cm=120, high=-14, low=-22, status="OPEN", lifts_open=17,
                           lifts_total=17, run="2027032906") for r in long]
    w.days[1].snow = [Snow(resort=r.label, source="t", report=k) for r, k in zip(long, ("not updated", "not read"))]
    html = tmp_path / "s.html"
    html.write_text(render_html(w, replace(SNOWY, snow=SnowRule(resorts=long))))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(html.as_uri())
        page.evaluate(LOAD_FONTS)
        rows, line, size, name, text, legend, box = page.evaluate("""() => {
            const rows = [...document.querySelectorAll('.rows')].map(r => r.getBoundingClientRect().top);
            const ln = document.querySelector('.snow .line');
            const nm = [...document.querySelectorAll('.snow .where')][1];
            const bx = document.querySelector('.snow');
            const lgb = document.querySelector('.legend').getBoundingClientRect();
            const lg = Math.max(...[...document.querySelectorAll('.legend > span')].map(e => e.getBoundingClientRect().right));
            const col = document.querySelector('.col').getBoundingClientRect().top;
            const bn = document.querySelector('.banner');
            return [rows, ln.clientWidth, parseFloat(getComputedStyle(ln).fontSize),
                    [nm.scrollWidth, nm.clientWidth], ln.textContent,
                    [lg, bn ? bn.getBoundingClientRect().left : 1e9, lgb.bottom, col],
                    [bx.scrollHeight, bx.clientHeight]] }""")
        browser.close()
    assert rows[0] == rows[3], f"the snow day's rows start at {rows[0]}, the wind day's at {rows[3]}"
    mono = fitz.Font(fontfile=str(FONTS / "IBMPlexMono-Regular.ttf"))
    assert text == "new 120cm · open 17/17"
    assert mono.text_length(text, fontsize=size) <= line, f"{text!r} is cut in a {line}px line"
    assert name[0] <= name[1], f"the resort's name is cut beside the temperatures: {name}"
    assert legend[0] <= legend[1], f"the legend with the forecast run runs under the banner: {legend}"
    assert legend[2] <= legend[3], f"the legend's snow line runs into the day columns: {legend}"
    assert box[0] <= box[1], f"the two resorts spill out of the box: {box[0]}px of content in {box[1]}px"

"""Week + Settings -> one HTML page -> an A4 landscape PDF, printed by Chromium."""
from __future__ import annotations

import base64
import mimetypes
import re
import textwrap
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .model import Week
from .settings import Settings
from .slots import place

HERE = Path(__file__).parent
TEMPLATES = HERE / "templates"
FONTS = HERE / "fonts"


NOTE_ROWS, NOTE_WIDTH = 3, 25  # the ruled rows under a day, and the characters a row of them holds
# (as Chromium draws them: test_a_full_note_row_fits_its_box measures it)


def note_rows(notes: list[str], rows: int = NOTE_ROWS, width: int = NOTE_WIDTH) -> list[str]:
    """A day's notes on its ruled rows. A row cuts off what does not fit, so a long note goes on over the next
    row, at a word. What no row is left for ends the last row in an ellipsis, so the page says something is missing."""
    out = [line for n in notes for line in textwrap.wrap(n, width) or [""]]
    if len(out) > rows:
        out = out[:rows]
        out[-1] = out[-1][:width - 1].rstrip() + "\u2026"
    return out + [""] * (rows - len(out))


#: every face of the page loaded, including the ones limited to a range of characters, which Chromium would
#: otherwise load only after first use, and so after the PDF is made or a row is measured
LOAD_FONTS = "Promise.all([...document.fonts].map(f => f.load())).then(() => document.fonts.ready)"


def _data_uri(p: Path | None) -> str | None:
    if not p:
        return None
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    return f"data:{mime};base64,{base64.b64encode(Path(p).read_bytes()).decode()}"


def banner(week: Week, s: Settings) -> Path | None:
    """The season's banner for a week in the snow season, when there is one, and the page's banner otherwise."""
    return s.snow.banner if s.snow.banner and s.snow.week_in_season(week.monday) else s.art.banner


def known(x) -> str:
    """A number for the page, or a question mark when the source did not have it, so unknown never reads as 0."""
    return "?" if x is None else str(x)


def lifts(x) -> str:
    """A resort's report for the day in a few words: "closed", "open 5/17", or nothing when it has no report."""
    if x.status and "closed" in x.status.lower():
        return "closed"
    if x.lifts_open is not None and x.lifts_total is not None:
        return f"open {x.lifts_open}/{x.lifts_total}" if x.lifts_open else f"lifts 0/{x.lifts_total}"
    return (x.status or "").lower()


REPORT_NOTES = {"not updated": "lift reports not updated at print", "not read": "lift reports could not be read"}


def snow_line(week: Week) -> str | None:
    """The legend's one line about the week's snow: the forecast run, and once for the whole page, that the resorts'
    reports were not used, so a box without a lift status is read as unknown rather than as no news."""
    states = {x.report for d in week.days for x in d.snow if x.report}
    parts = [f"forecast {run}"] if (run := snow_run(week)) else []
    parts += [REPORT_NOTES[k] for k in REPORT_NOTES if k in states]
    return " \u00b7 ".join(parts) or None


def snow_run(week: Week) -> str | None:
    """The newest forecast run on the week's snow, as "10/12 06:00 UTC", or None."""
    runs = sorted(x.run for d in week.days for x in d.snow if x.run and re.fullmatch(r"\d{10}", x.run))
    return f"{runs[-1][6:8]}/{runs[-1][4:6]} {runs[-1][8:10]}:00 UTC" if runs else None


def render_html(week: Week, s: Settings) -> str:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))
    env.globals["note_rows"] = note_rows
    env.globals["known"] = known
    env.globals["lifts"] = lifts
    css = env.get_template("page.css").render(fonts=FONTS.as_uri())
    return env.get_template("page.html.j2").render(
        week=week, s=s, css=css, icons=env.get_template("icons.svg.j2").render(),
        snow_line=snow_line(week) if any(s.snow.shows(d.date) for d in week.days) else None,
        rows=[place(d.items, s.hours) for d in week.days],
        pics={"banner": _data_uri(banner(week, s)), "left": _data_uri(s.art.left.image),
              "right": _data_uri(s.art.right.image)})


def render_pdf(week: Week, s: Settings, out: Path, browser=None) -> Path:
    """Print the week to `out`, with the page it was printed from beside it as `.html`. `browser` is a Playwright
    Chromium the caller has open, for several weeks in one browser or for a caller that starts and ends browsers its own
    way. It is left open. Without one, a browser is started for this print."""
    out = Path(out).resolve()          # Chromium opens the page by a file:// address, which must be absolute
    html = out.with_suffix(".html")
    html.write_text(render_html(week, s))
    if browser is not None:
        _print(browser, html, out)
        return out
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        _print(browser, html, out)
        browser.close()
    return out


def _print(browser, html: Path, out: Path) -> None:
    page = browser.new_page()
    try:
        page.goto(html.as_uri())
        page.evaluate(LOAD_FONTS)
        page.pdf(path=str(out), width="297mm", height="210mm", print_background=True,
                 margin={"top": "0", "right": "0", "bottom": "0", "left": "0"}, prefer_css_page_size=True)
    finally:
        page.close()

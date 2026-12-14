"""Write the website from manifest.json.

Every page is a whole page at its own clean URL (no frames), so any of them
can be linked, shared and indexed:

    index.html                    forecast table, with a navigation sidebar
    about/index.html              notes on the data
    games/<date>-<away>-<home>/   JavaScript image looper and link-preview card
    games/index.html              past games (from the archive; see archive.py)
    sitemap.xml, robots.txt       for search engines

Radar frames stay where the build renders them, games/<ESPN id>/fNNN.gif.
Pages from the old frames layout (main.html, about.html,
games/<id>/loop.html) become redirects, so links already shared still work.

Everything is generated from the manifest, so the HTML can be rebuilt without
re-rendering any plots:

    python -m football_weather.webpage site
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from collections import defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from .preview import conditions, write_card

EASTERN = ZoneInfo("America/New_York")
TITLE = "RRFS Forecasts for NFL Games"
STATIC = Path(__file__).parent / "static"   # site icons, copied to the site root

# Link previews need absolute URLs.  CI sets SITE_URL to the live address.
DEFAULT_SITE_URL = "https://kickoffwx.com"
X_HANDLE = "@kickoffwx"
SITE_DESCRIPTION = ("Hour-by-hour radar forecasts from NOAA's 3 km RRFS model for every "
                    "outdoor NFL game, from 2 hours before kickoff to the final whistle.")


# Team colours as (background, text): primary colour, with white or a secondary
# colour on top where white would be hard to read.
TEAM_COLORS = {
    "ARI": ("#97233F", "#FFFFFF"), "ATL": ("#A71930", "#FFFFFF"), "BAL": ("#241773", "#FFFFFF"),
    "BUF": ("#00338D", "#FFFFFF"), "CAR": ("#0085CA", "#FFFFFF"), "CHI": ("#0B162A", "#F26522"),
    "CIN": ("#FB4F14", "#000000"), "CLE": ("#311D00", "#FF3C00"), "DAL": ("#003594", "#FFFFFF"),
    "DEN": ("#FB4F14", "#002244"), "DET": ("#0076B6", "#FFFFFF"), "GB":  ("#203731", "#FFB612"),
    "HOU": ("#03202F", "#FFFFFF"), "IND": ("#002C5F", "#FFFFFF"), "JAX": ("#006778", "#FFFFFF"),
    "KC":  ("#E31837", "#FFFFFF"), "LV":  ("#000000", "#A5ACAF"), "LAC": ("#0080C6", "#FFC20E"),
    "LAR": ("#003594", "#FFD100"), "MIA": ("#008E97", "#FFFFFF"), "MIN": ("#4F2683", "#FFC62F"),
    "NE":  ("#002244", "#FFFFFF"), "NO":  ("#D3BC8D", "#101820"), "NYG": ("#0B2265", "#FFFFFF"),
    "NYJ": ("#125740", "#FFFFFF"), "PHI": ("#004C54", "#FFFFFF"), "PIT": ("#FFB612", "#101820"),
    "SF":  ("#AA0000", "#FFFFFF"), "SEA": ("#002244", "#69BE28"), "TB":  ("#D50A0A", "#FFFFFF"),
    "TEN": ("#0C2340", "#4B92DB"), "WSH": ("#5A1414", "#FFB612"),
}


def _team(team: str) -> str:
    bg, fg = TEAM_COLORS.get(team, ("#666666", "#FFFFFF"))
    return f'<SPAN CLASS="team" STYLE="background-color: {bg}; color: {fg}">{escape(team)}</SPAN>'


def _matchup(g: dict) -> str:
    return f'<SPAN CLASS="matchup">{_team(g["away"])} @ {_team(g["home"])}</SPAN>'


def _site_url() -> str:
    return (os.environ.get("SITE_URL") or DEFAULT_SITE_URL).rstrip("/")


def _preview_meta(url: str, title: str, description: str, image: str, alt: str,
                  large: bool, charset: bool = True) -> str:
    """Open Graph and X card tags.  url and image are absolute."""
    t, d, a = escape(title), escape(description), escape(alt)
    tags = [
        '<META CHARSET="utf-8">' if charset else "",
        f'<LINK REL="canonical" HREF="{escape(url)}">',
        f'<META NAME="description" CONTENT="{d}">',
        '<META PROPERTY="og:type" CONTENT="website">',
        '<META PROPERTY="og:site_name" CONTENT="Kickoff Weather">',
        f'<META PROPERTY="og:url" CONTENT="{escape(url)}">',
        f'<META PROPERTY="og:title" CONTENT="{t}">',
        f'<META PROPERTY="og:description" CONTENT="{d}">',
        f'<META PROPERTY="og:image" CONTENT="{escape(image)}">',
        f'<META PROPERTY="og:image:alt" CONTENT="{a}">',
        f'<META NAME="twitter:card" CONTENT="{"summary_large_image" if large else "summary"}">',
        f'<META NAME="twitter:site" CONTENT="{X_HANDLE}">',
    ]
    if large:
        tags[9:9] = ['<META PROPERTY="og:image:width" CONTENT="1200">',
                     '<META PROPERTY="og:image:height" CONTENT="630">']
    return "\n".join(t for t in tags if t) + "\n"


def _site_meta(page: str = "", charset: bool = True) -> str:
    base = _site_url()
    return _preview_meta(f"{base}/{page}", "Kickoff Weather: RRFS Forecasts for NFL Games",
                         SITE_DESCRIPTION, f"{base}/icon-512.png",
                         "Radar scope with a football at its center", large=False,
                         charset=charset)


def _icon_links(root: str = "") -> str:
    """<LINK> tags for the site icon; root is the relative path to the site root."""
    return (f'<LINK REL="icon" HREF="{root}favicon.ico" SIZES="any">\n'
            f'<LINK REL="icon" TYPE="image/png" HREF="{root}icon-192.png">\n'
            f'<LINK REL="apple-touch-icon" HREF="{root}apple-touch-icon.png">\n')


DO_NOT_EDIT = "<!-- NOTE: created by football_weather/webpage.py.  DO NOT EDIT THIS DIRECTLY.-->\n"

# Table cell colors by game status (class names in the style sheet below).
STATUS_CLASS = {"forecast": "r", "partial": "p", "waiting": "tf", "indoor": "x",
                "unknown_venue": "x"}

def _t(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def _unix_date(t: datetime) -> str:
    """Like the output of `date`: Sat Dec 12 22:56:22 EST 2026."""
    t = t.astimezone(EASTERN)
    return f"{t:%a %b} {t.day:2d} {t:%H:%M:%S %Z %Y}"


def _kick(g: dict) -> str:
    t = _t(g["kickoff"]).astimezone(ZoneInfo(g["tz"]) if g["tz"] else EASTERN)
    return f"{t:%a} {t:%I:%M %p %Z}".replace(" 0", " ")


def _cycle_name(iso: str, year: bool = True) -> str:
    init = _t(iso)
    return f"{init:%HZ %a} {init.day} {init:%b}" + (f" {init:%Y}" if year else "")


def _run_cell(g: dict) -> str:
    """RRFS run used for a game, and whether it will still be replaced."""
    c = g["cycle"]
    run = _t(c["init"])
    if c["final"]:
        return f"{run:%HZ %a} <FONT COLOR=#990033><B>FINAL</B></FONT>"
    return f"{run:%HZ %a} <FONT SIZE=-1>(until {_t(c['last_allowed']):%HZ})</FONT>"


def game_slug(g: dict) -> str:
    """URL name for a game: kickoff date (Eastern) and teams, e.g. 2026-12-13-nyg-sea.

    A team plays at most once a day, so this is unique."""
    day = _t(g["kickoff"]).astimezone(EASTERN).strftime("%Y-%m-%d")
    return f"{day}-{g['away']}-{g['home']}".lower()


def game_path(g: dict) -> str:
    """A game page's path from the site root, with the trailing slash."""
    return f"games/{game_slug(g)}/"


def write_site(out: Path, manifest: dict) -> None:
    out = Path(out)
    games = manifest["games"]
    days: dict[str, list[dict]] = defaultdict(list)
    for g in games:
        days[_t(g["kickoff"]).astimezone(EASTERN).strftime("%Y%m%d")].append(g)

    for f in STATIC.iterdir():
        if f.is_file():
            shutil.copyfile(f, out / f.name)
    (out / "index.html").write_text(_home(manifest, days))
    (out / "about").mkdir(exist_ok=True)
    (out / "about" / "index.html").write_text(_about())
    # Pages of the old frames layout, kept as redirects for links already out there.
    (out / "main.html").write_text(_redirect("./", _site_meta()))
    (out / "about.html").write_text(_redirect("about/", _site_meta("about/")))
    past = manifest.get("past", [])
    for g in games + past:
        if g["frames"]:
            page = out / game_path(g)
            page.mkdir(parents=True, exist_ok=True)
            if not (page / "card.png").exists():  # archived games bring their card
                write_card(out, g, _kickoff_frame(g), page / "card.png", X_HANDLE)
            (page / "index.html").write_text(_loop(manifest, g))
            old = out / "games" / g["id"] / "loop.html"
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_text(_redirect(f"../../{game_path(g)}", _game_meta(g)))
    (out / "games").mkdir(exist_ok=True)
    (out / "games" / "index.html").write_text(_past(manifest))
    (out / "sitemap.xml").write_text(_sitemap(manifest))
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {_site_url()}/sitemap.xml\n")


def _redirect(to: str, meta: str) -> str:
    """A page that sends visitors on to `to` (relative).  It keeps the link-preview
    tags of the new page, whose canonical URL tells search engines where it moved."""
    return f"""<!DOCTYPE html>
<HTML>
<HEAD>
<TITLE>Moved</TITLE>
{meta}<META NAME="robots" CONTENT="noindex">
<META http-equiv="REFRESH" content="0; url={to}">
</HEAD>
<BODY>This page has moved <A HREF="{to}">here</A>.</BODY>
</HTML>
"""


def _sitemap(manifest: dict) -> str:
    base = _site_url()
    lastmod = _t(manifest["generated"]).strftime("%Y-%m-%d")
    pages = [("", lastmod), ("about/", lastmod), ("games/", lastmod)]
    pages += [(game_path(g), lastmod) for g in manifest["games"] if g["frames"]]
    # A past game's page stopped changing when its final run came in.
    pages += [(game_path(g), _t(g["cycle"]["init"]).strftime("%Y-%m-%d"))
              for g in manifest.get("past", [])]
    urls = "\n".join(f"  <url><loc>{escape(base)}/{escape(p)}</loc><lastmod>{d}</lastmod></url>"
                     for p, d in pages)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{urls}
</urlset>
"""


def _day_heading(key: str) -> str:
    d = datetime.strptime(key, "%Y%m%d")
    return f"{d:%A} {d.day} {d:%B %Y}"


# The sidebar used to be its own frame; it now scrolls with the page on narrow
# screens and stays put beside the table on wide ones.
HOME_STYLE = """<STYLE type="text/css">
 BODY {margin: 0; background-color: #EEEEEE; font-family: "Times New Roman", serif;}
 #page {display: flex; align-items: flex-start;}
 #nav {flex: 0 0 150px; position: sticky; top: 0; max-height: 100vh; overflow-y: auto;
  text-align: center; padding: 8px 4px; box-sizing: border-box; border-right: 2px solid #CCCCDD;}
 #nav A {font-family: "Trebuchet MS", Helvetica; font-weight: bold; color: #333366;
  font-size: 12pt; text-decoration: none; line-height: 125%;}
 #nav A:hover {color: red;}
 #nav .head {color: #440044; font-size: 14pt;}
 #content {flex: 1; min-width: 0;}
 #status {background-color: #99CCFF; padding: 4px 8px; font-size: 12pt;}
 #main {padding: 0 8px 8px;}
 .tablewrap {overflow-x: auto;}
 H1 {text-align: center; color: #330033;}
 H2 {text-align: center; font-size: 14pt; color: #440044; scroll-margin-top: 8px;}
 H3 {text-align: center; font-size: 12pt; color: #440044; margin: 14px 0 4px;}
 TABLE.past {width: 100%; max-width: 960px;}
 TD {font-size: 12pt;}
 TH {background-color: #ABB4C4;}
 TD.r {background-color: #43EBCD;}
 TD.ri {background-color: #38E0C2;}
 TD.p {background-color: #BBEBEB;}
 TD.tf {background-color: #EEC4B4;}
 TD.x {background-color: #DDDDDD;}
 TD.k {background-color: #FFFF99;}
 @media (max-width: 700px) {
  #page {display: block;}
  #nav {position: static; max-height: none; border-right: none; border-bottom: 2px solid #CCCCDD;}
 }
 .matchup {white-space: nowrap;}
 .team {display: inline-block; min-width: 2.6em; text-align: center; padding: 0 4px;
  border-radius: 3px; font-family: "Trebuchet MS", Helvetica; font-weight: bold;
  font-size: 0.9em; line-height: 1.35;}
 A.game {text-decoration: none; color: #333366;}
</STYLE>
"""


def _nav(days: dict[str, list[dict]]) -> str:
    day_links = "\n".join(
        f'    <A HREF="#d{k}">{datetime.strptime(k, "%Y%m%d"):%a %b} {int(k[6:])}</A><br>'
        for k in days)
    game_links = "\n".join(
        f'    <A HREF="{game_path(g)}">{_matchup(g)}</A><br>'
        for gs in days.values() for g in gs if g["frames"])
    return f"""<NAV id="nav">
<span class="head">NFL Forecast Navigation</span>
<HR>
    <A HREF="#top">Top</A><br>
<HR>
<span class="head">Game Days</span><br>
{day_links}
<HR>
<span class="head">Loops</span><br>
{game_links or "    <I>none yet</I><br>"}
<HR>
    <A HREF="games/">Past Games</A><br>
    <A HREF="about/">About These Forecasts</A><br>
    <A HREF="https://x.com/kickoffwx">{X_HANDLE} on X</A><br>
    <A HREF="https://registry.opendata.aws/noaa-rrfs-ops/"><FONT COLOR=#990033>RRFS Data</FONT></A><br>
    <A HREF="manifest.json">manifest.json</A>
<HR>
</NAV>
"""


def _status(manifest: dict) -> str:
    runs = sorted({g["cycle"]["init"] for g in manifest["games"] if g.get("cycle")})
    runs_text = ", ".join(_cycle_name(r, year=False) for r in runs) or "none yet"
    n = sum(len(g["frames"]) for g in manifest["games"])
    return (f'<DIV id="status">RRFS runs in use: {runs_text} &nbsp;|&nbsp; {n} images'
            f' &nbsp;|&nbsp; built {_unix_date(_t(manifest["generated"]))}</DIV>\n')


def _summary(f: dict) -> str:
    s = f["at_stadium"]
    gust = f" G{s['gust_mph']}" if s["gust_mph"] > s["wind_mph"] + 5 else ""
    precip = "" if s["precip"] == "None" else f" {escape(s['precip']).lower()}"
    return f"{s['temp_f']}F {s['wind_dir']} {s['wind_mph']}{gust}{precip}"


def _kickoff_frame(g: dict) -> dict | None:
    """The frame closest to kickoff, if any."""
    if not g["frames"]:
        return None
    k = _t(g["kickoff"])
    return min(g["frames"], key=lambda f: abs((_t(f["valid"]) - k).total_seconds()))


def _home(manifest: dict, days: dict[str, list[dict]]) -> str:
    now = _t(manifest["generated"])
    spinup = manifest["settings"]["spinup"]
    ncols = max([len(g["frames"]) for g in manifest["games"]] + [1])
    sections = []
    for key, gs in days.items():
        rows = []
        for i, g in enumerate(gs):
            cls = STATUS_CLASS.get(g["status"], "x")
            if cls == "r" and i % 2:
                cls = "ri"
            venue = escape(g["venue"] or "?")
            first = (f'<TD class={cls}>{_matchup(g)}</TD>'
                     f"<TD class={cls}>{_kick(g)}</TD><TD class={cls}>{venue}</TD>")
            if g["frames"]:
                kf = _kickoff_frame(g)
                cells = []
                for f in g["frames"]:
                    c = "k" if f is kf else cls
                    cells.append(f'<TD class={c}><A HREF="{f["image"]}">{f["fhr"]}</A></TD>')
                cells += [f"<TD class={cls}></TD>"] * (ncols - len(g["frames"]))
                rows.append(
                    f'<TR>{first}<TD class={cls}><A HREF="{game_path(g)}">LOOP</A></TD>'
                    f"<TD class={cls}>{_run_cell(g)}</TD>"
                    + "".join(cells) + f"<TD class={cls}>{_summary(kf)}</TD></TR>")
            else:
                msg = escape(g["message"] or g["status"])
                rows.append(f"<TR>{first}<TD class={cls}></TD>"
                            f"<TD class={cls} COLSPAN={ncols + 2}><I>{msg}</I></TD></TR>")
        sections.append(f"""
<H2 id="d{key}">{_day_heading(key)}</H2>
<DIV class="tablewrap">
<TABLE BORDER=1 CELLSPACING=0 CELLPADDING=1 ALIGN=CENTER>
<TR>
 <TH>Game</TH><TH>Kickoff</TH><TH>Stadium</TH><TH>Loop</TH><TH>RRFS Run</TH><TH COLSPAN={ncols} ALIGN=CENTER>Forecast Hour</TH><TH>At Kickoff</TH>
</TR>
{chr(10).join(rows)}
</TABLE>
</DIV>
<BR>""")

    if not sections:
        sections.append("<P><CENTER><I>No games found in the next 8 days.</I></CENTER>")
    return f"""<!DOCTYPE html>
<HTML LANG="en">
<!-- As of {_unix_date(now)}, creating on github -->
{DO_NOT_EDIT * 4}<HEAD>
<TITLE>{TITLE}</TITLE>
{_site_meta()}{_icon_links()}<META NAME="viewport" CONTENT="width=device-width, initial-scale=1">
<META http-equiv="REFRESH" content="300">
<META http-equiv="Pragma" content="no-cache">
{HOME_STYLE}</HEAD>
<BODY>
<DIV id="page">
{_nav(days)}<DIV id="content">
{_status(manifest)}<MAIN id="main">
<H1 id="top">{TITLE}</H1>
<HR WIDTH=70%>
<FONT COLOR=#440044>LAST UPDATE:</FONT>
{_unix_date(now)}<P>
<FONT COLOR=#440044>MODEL:</FONT>
RRFS 3 km.  Each game uses the newest run that starts at least {spinup:g} hours before
kickoff, to leave time for model spin-up.  After that the game is
<FONT COLOR=#990033><B>FINAL</B></FONT> and stops updating.<P>
Click a forecast hour for the composite reflectivity plot at that hour, or LOOP for an
animation. The <FONT STYLE="background-color:#FFFF99">yellow</FONT> hour is closest to kickoff.
Indoor stadiums are not plotted.
<BR>
{"".join(sections)}
<HR WIDTH=70%>
<CENTER><FONT SIZE=-1>Plots made from NOAA operational RRFS output.
Not an official forecast.  Questions?  Open an issue on GitHub.</FONT></CENTER>
</MAIN>
</DIV>
</DIV>
</BODY>
</HTML>
"""


def _about() -> str:
    return f"""<!DOCTYPE html>
<HTML LANG="en">
<HEAD><TITLE>About These Forecasts</TITLE>
{_site_meta("about/")}{_icon_links("../")}<META NAME="viewport" CONTENT="width=device-width, initial-scale=1">
</HEAD>
<BODY BGCOLOR=#EEEEEE>
<CENTER><H1><FONT COLOR="#330033">About These Forecasts</FONT></H1></CENTER>
<HR WIDTH=70%>
<P>The plots show <B>composite reflectivity</B> (the strongest simulated radar echo in
the column) from NOAA's <B>Rapid Refresh Forecast System (RRFS)</B>, a 3 km model that
became operational on 3 November 2026.

<P>The 00, 06, 12 and 18 UTC runs go out 84 hours; the runs in between go out 18
hours.  A game shows up here once a run reaches about 4 hours past kickoff.  Until
then it says <I>Waiting for RRFS</I>.

<P>After that, each game switches to newer runs (every 3 hours) as they come in, but
only runs that start at least 4 hours before kickoff, so the model has time to spin
up.  For a 1 PM ET (18 UTC) kickoff the last run used is 12 UTC; for an 8:20 PM ET
game it is 21 UTC.  Once that run is in, the game is marked <B>FINAL</B>.  The site
checks for new runs every hour.

<P>Each game gets plots every hour from 2 hours before kickoff to about 4 hours
after.  Stadiums with domes or retractable roofs are skipped.

<P><B>At Kickoff</B> column: temperature (F), wind direction and speed (mph), gust if
much higher, and precipitation type at the model grid point nearest the stadium.

<P>Data: <A HREF="https://registry.opendata.aws/noaa-rrfs-ops/">NOAA RRFS on the AWS
Open Data Registry</A>.  Schedule: ESPN.
<HR WIDTH=70%>
<A HREF="../">Back to the forecast table</A>
</BODY>
</HTML>
"""


POSTSEASON = {1: "Wild Card Round", 2: "Divisional Round", 3: "Conference Championships",
              4: "Pro Bowl", 5: "Super Bowl"}


def _season_week(g: dict) -> tuple[int, str]:
    """(season, week heading).  The season is the year it started; ESPN restarts
    week numbers at 1 for the postseason, which is played in January and February."""
    k = _t(g["kickoff"]).astimezone(EASTERN)
    season = k.year if k.month >= 3 else k.year - 1
    week = g.get("week")
    if k.month <= 2 and week in POSTSEASON:
        return season, POSTSEASON[week]
    return season, f"Week {week}" if week else "Other games"


def weather_flags(g: dict) -> list[str]:
    """Short notes on weather that matters for a game, over its whole window."""
    kf = _kickoff_frame(g)
    s = [f["at_stadium"] for f in g["frames"]]
    flags = []
    precip = []
    for x in s:
        if x["precip"] != "None" and x["precip"] not in precip:
            precip.append(x["precip"])
    flags += precip
    if max(x["wind_mph"] for x in s) >= 15 or max(x["gust_mph"] for x in s) >= 25:
        flags.append(f"Wind (gusts to {max(x['gust_mph'] for x in s)} mph)")
    if kf["at_stadium"]["temp_f"] <= 32:
        flags.append(f"Freezing ({kf['at_stadium']['temp_f']}F)")
    return flags


def _past(manifest: dict) -> str:
    past = manifest.get("past", [])
    groups: dict[tuple[int, str], list[dict]] = defaultdict(list)
    for g in past:  # newest first, so groups come out newest first too
        groups[_season_week(g)].append(g)
    sections, season = [], None
    for (yr, week), gs in groups.items():
        if yr != season:
            season = yr
            sections.append(f'<H2 id="s{yr}">{yr} Season</H2>')
        rows = []
        for g in sorted(gs, key=lambda g: g["kickoff"]):
            flags = weather_flags(g)
            cls = "k" if flags else "r"
            rows.append(
                f'<TR><TD class={cls}><A CLASS="game" HREF="{game_slug(g)}/">{_matchup(g)}</A></TD>'
                f"<TD class={cls}>{_t(g['kickoff']).astimezone(EASTERN):%a %b} "
                f"{_t(g['kickoff']).astimezone(EASTERN).day}</TD>"
                f"<TD class={cls}>{escape(g['venue'] or '?')}</TD>"
                f"<TD class={cls}>{_summary(_kickoff_frame(g))}</TD>"
                f"<TD class={cls}>{escape(', '.join(flags)) or '&nbsp;'}</TD>"
                f"<TD class={cls}>{_cycle_name(g['cycle']['init'], year=False)}</TD></TR>")
        sections.append(f"""<H3>{week}</H3>
<DIV class="tablewrap">
<TABLE CLASS="past" BORDER=1 CELLSPACING=0 CELLPADDING=2 ALIGN=CENTER>
<TR><TH>Game</TH><TH>Date</TH><TH>Stadium</TH><TH>At Kickoff</TH><TH>Weather</TH><TH>RRFS Run</TH></TR>
{chr(10).join(rows)}
</TABLE>
</DIV>""")
    if not sections:
        sections.append("<P><CENTER><I>No past games yet: games are added here once "
                        "they have their final forecast.</I></CENTER>")
    base = _site_url()
    meta = _preview_meta(f"{base}/games/", "Past Games: Kickoff Weather",
                         "The final RRFS radar forecast for every outdoor NFL game, "
                         "kept after the game.", f"{base}/icon-512.png",
                         "Radar scope with a football at its center", large=False)
    return f"""<!DOCTYPE html>
<HTML LANG="en">
{DO_NOT_EDIT}<HEAD>
<TITLE>Past Games - {TITLE}</TITLE>
{meta}{_icon_links("../")}<META NAME="viewport" CONTENT="width=device-width, initial-scale=1">
{HOME_STYLE}</HEAD>
<BODY>
<MAIN id="main">
<H1>Past Games</H1>
<P ALIGN=CENTER>The final forecast for each outdoor game, as it stood at kickoff.
<FONT STYLE="background-color:#FFFF99">Yellow</FONT> rows had precipitation, wind,
or freezing temperatures in the forecast.  Click a game for its radar loop.
<BR><A HREF="../">Back to the forecast table</A></P>
{chr(10).join(sections)}
<HR WIDTH=70%>
<CENTER><A HREF="../">Back to the forecast table</A></CENTER>
</MAIN>
</BODY>
</HTML>
"""


def _game_meta(g: dict) -> str:
    base = _site_url()
    frame = _kickoff_frame(g)
    now, later = conditions(g, frame)
    description = f"At kickoff: {now}." + (f" {later}." if later else "")
    description += f" {g['venue']}, {g['city']}. NOAA RRFS 3 km radar forecast."
    # The card changes with each new run; a version keeps X from showing a stale cached one.
    version = _t(g["cycle"]["init"]).strftime("%Y%m%d%H") if g.get("cycle") else "0"
    return _preview_meta(
        f"{base}/{game_path(g)}", f"{g['name']}: Kickoff Weather Forecast",
        description, f"{base}/{game_path(g)}card.png?v={version}",
        f"Forecast radar near {g['venue']} at kickoff, with conditions at the stadium",
        large=True)


def _loop(manifest: dict, g: dict) -> str:
    frames = g["frames"]
    # Paths in the manifest are relative to the site root; this page is two levels down.
    images = ",\n".join(f'  "../../{f["image"]}"' for f in frames)
    labels = ",\n".join(f'  "F{f["fhr"]:03d}  {escape(f["label"])}"' for f in frames)
    frame_links = " ".join(
        f'<A HREF="javascript:go({i})">{f["fhr"]}</A>' for i, f in enumerate(frames))
    return f"""<!DOCTYPE html>
<HTML LANG="en">
<HEAD>
<TITLE>{escape(g["name"])} - RRFS Loop</TITLE>
{_game_meta(g)}{_icon_links("../../")}<SCRIPT LANGUAGE="JavaScript">
<!--
var images = new Array(
{images}
);
var labels = new Array(
{labels}
);
var delay = 500;
var current = 0;
var timer = null;
var pics = new Array();
for (var i = 0; i < images.length; i++) {{
  pics[i] = new Image();
  pics[i].src = images[i];
}}
function show() {{
  document.anim.src = pics[current].src;
  document.form1.frame.value = labels[current];
}}
function go(i) {{ stop(); current = i; show(); }}
function step() {{
  current = current + 1;
  if (current >= images.length) current = 0;
  show();
  timer = setTimeout("step()", current == images.length - 1 ? delay * 3 : delay);
}}
function start() {{ if (timer == null) step(); }}
function stop() {{ if (timer != null) {{ clearTimeout(timer); timer = null; }} }}
function fwd() {{ stop(); current = (current + 1) % images.length; show(); }}
function back() {{ stop(); current = (current + images.length - 1) % images.length; show(); }}
function first() {{ stop(); current = 0; show(); }}
function last() {{ stop(); current = images.length - 1; show(); }}
function faster() {{ if (delay > 100) delay = delay - 100; document.form1.speed.value = delay; }}
function slower() {{ delay = delay + 100; document.form1.speed.value = delay; }}
// -->
</SCRIPT>
<STYLE type="text/css">
 .matchup {{white-space: nowrap;}}
 .team {{display: inline-block; min-width: 2.6em; text-align: center; padding: 0 4px;
  border-radius: 3px; font-family: "Trebuchet MS", Helvetica; font-weight: bold;
  font-size: 0.9em; line-height: 1.35;}}
</STYLE>
</HEAD>
<BODY BGCOLOR="#FFFFFF" onLoad="show(); start();">
<CENTER>
<FONT SIZE=+2>{_matchup(g)}</FONT> &nbsp;
{escape(g["venue"] or "")} &nbsp; Kickoff {_kick(g)}<BR>
RRFS {_cycle_name(g["cycle"]["init"])} run{" (final)" if g["cycle"]["final"] else ""} - composite reflectivity
<FORM NAME="form1">
<INPUT TYPE=button VALUE=" |&lt; " onClick="first()">
<INPUT TYPE=button VALUE=" &lt; " onClick="back()">
<INPUT TYPE=button VALUE="Stop" onClick="stop()">
<INPUT TYPE=button VALUE="Start" onClick="start()">
<INPUT TYPE=button VALUE=" &gt; " onClick="fwd()">
<INPUT TYPE=button VALUE=" &gt;| " onClick="last()">
&nbsp; Speed:
<INPUT TYPE=button VALUE="Slower" onClick="slower()">
<INPUT TYPE=button VALUE="Faster" onClick="faster()">
<INPUT TYPE=text NAME="speed" VALUE="500" SIZE=4> ms
<BR>
<INPUT TYPE=text NAME="frame" VALUE="" SIZE=28>
</FORM>
<IMG NAME="anim" SRC="../../{frames[0]["image"]}" BORDER=0>
<BR>
Frames: {frame_links}
<HR WIDTH=70%>
<A HREF="../../">Back to NFL Forecasts</A> &nbsp;|&nbsp; <A HREF="../">Past Games</A>
</CENTER>
</BODY>
</HTML>
"""


def main(argv: list[str] | None = None) -> None:
    out = Path((argv or sys.argv[1:] or ["site"])[0])
    write_site(out, json.loads((out / "manifest.json").read_text()))
    print(f"wrote HTML in {out}")


if __name__ == "__main__":
    main()

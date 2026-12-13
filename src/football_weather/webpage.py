"""Write the old-fashioned frameset website from manifest.json.

Layout, in the tradition of university weather model pages:

    index.html   <FRAMESET>: nav on the left; status strip over the main page
    nav.html     left navigation frame
    status.html  thin status strip (which RRFS run is loaded)
    main.html    big table of games x forecast hours
    about.html   notes on the data
    games/<id>/loop.html   JavaScript image looper for one game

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


def _site_url() -> str:
    return (os.environ.get("SITE_URL") or DEFAULT_SITE_URL).rstrip("/")


def _preview_meta(url: str, title: str, description: str, image: str, alt: str,
                  large: bool, charset: bool = True) -> str:
    """Open Graph and X card tags.  url and image are absolute."""
    t, d, a = escape(title), escape(description), escape(alt)
    tags = [
        '<META CHARSET="utf-8">' if charset else "",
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
        tags[8:8] = ['<META PROPERTY="og:image:width" CONTENT="1200">',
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

MAIN_STYLE = """<STYLE type="text/css">
 H2 {text-align: center; font-size: 14pt; color: #440044}
 TD {font-size:12pt;}
 TH {background-color:#ABB4C4;}
 TD.r {background-color:#43EBCD;}
 TD.ri {background-color:#38E0C2;}
 TD.p {background-color:#BBEBEB;}
 TD.tf {background-color:#EEC4B4;}
 TD.x {background-color:#DDDDDD;}
 TD.k {background-color:#FFFF99;}
</STYLE>
"""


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


def write_site(out: Path, manifest: dict) -> None:
    out = Path(out)
    games = manifest["games"]
    days: dict[str, list[dict]] = defaultdict(list)
    for g in games:
        days[_t(g["kickoff"]).astimezone(EASTERN).strftime("%Y%m%d")].append(g)

    for f in STATIC.iterdir():
        if f.is_file():
            shutil.copyfile(f, out / f.name)
    (out / "index.html").write_text(_index())
    (out / "nav.html").write_text(_nav(days))
    (out / "status.html").write_text(_status(manifest))
    (out / "main.html").write_text(_main(manifest, days))
    (out / "about.html").write_text(_about())
    for g in games:
        if g["frames"]:
            path = out / "games" / g["id"] / "loop.html"
            path.parent.mkdir(parents=True, exist_ok=True)
            write_card(out, g, _kickoff_frame(g), path.parent / "card.png", X_HANDLE)
            path.write_text(_loop(manifest, g))


def _index() -> str:
    return f"""<HTML>
<HEAD>
<TITLE>{TITLE}</TITLE>
{_site_meta()}{_icon_links()}</HEAD>
<FRAMESET COLS = "150,*">
  <FRAME SRC = "nav.html" NAME = "nav" MARGINWIDTH = 0>
  <FRAMESET ROWS = "5%,*"  FRAMEBORDER=0>
    <FRAME SRC = "status.html" NAME = "status" SCROLLING="NO" MARGINHEIGHT=1 FRAMEBORDER=0>
    <FRAME SRC = "main.html" NAME = "main">
  </FRAMESET>
<NOFRAMES>
Your browser does not support frames.  Go to the <A HREF="main.html">forecast table</A>.
</NOFRAMES>
</FRAMESET>
</HTML>
"""


def _day_heading(key: str) -> str:
    d = datetime.strptime(key, "%Y%m%d")
    return f"{d:%A} {d.day} {d:%B %Y}"


def _nav(days: dict[str, list[dict]]) -> str:
    day_links = "\n".join(
        f'    <A TARGET = "main" HREF="main.html#d{k}">{datetime.strptime(k, "%Y%m%d"):%a %b} '
        f"{int(k[6:])}</A><br>" for k in days)
    game_links = []
    for k, gs in days.items():
        for g in gs:
            if g["frames"]:
                game_links.append(
                    f'    <A TARGET = "_top" HREF="games/{g["id"]}/loop.html">{escape(g["name"])}</A><br>')
    return f"""<html>
<HEAD>
<TITLE>Index Navigation</TITLE>
<STYLE type="text/css">
 A  {{text-align: center; font-family: "Trebuchet MS", Helvetica; font-weight: bold;
 color: #333366; font-size: 12pt; text-decoration: none; line-height: 125%;}}
 A:visited {{color: #333366;}}
 A:hover {{color: red;}}
</STYLE>
</HEAD>
<BODY BGCOLOR="#EEEEEE">
<CENTER><FONT COLOR=#440044 SIZE=+2>NFL Forecast Navigation</FONT>
<HR>
    <A TARGET = "_top" HREF="index.html">Home</A><br>
    <A TARGET = "main" HREF="main.html#top">Top</A><br>
<HR>
<FONT COLOR=#440044 SIZE=+1>Game Days</FONT><br>
{day_links}
<HR>
<FONT COLOR=#440044 SIZE=+1>Loops</FONT><br>
{chr(10).join(game_links) or "    <I>none yet</I><br>"}
<HR>
    <A TARGET = "main" HREF="about.html">About These Forecasts</A><br>
    <A TARGET = "_top" HREF="https://registry.opendata.aws/noaa-rrfs-ops/"><FONT COLOR=#990033>RRFS Data</FONT></A><br>
    <A TARGET = "_top" HREF="manifest.json">manifest.json</A>
<HR>
</CENTER>
</BODY>
</HTML>
"""


def _status(manifest: dict) -> str:
    runs = sorted({g["cycle"]["init"] for g in manifest["games"] if g.get("cycle")})
    runs_text = ", ".join(_cycle_name(r, year=False) for r in runs) or "none yet"
    n = sum(len(g["frames"]) for g in manifest["games"])
    return f"""<html>
<body bgcolor=#99CCFF>
<META http-equiv='REFRESH' content='150'>
<STYLE type='text/css'>
TD {{font-size: 12pt; font-weight: normal; color:#000000;}}
TD.done {{color:#000000;}}
TD.wait {{background-color:#B3B09E; color:#000000;}}
</STYLE>
<table><tr>
<td><a target='_top' href='index.html'>RRFS</a></td>
<td class=done>runs in use: {runs_text}</td>
<td>&nbsp;|&nbsp;</td><td class=done>{n} images</td>
<td>&nbsp;|&nbsp;</td><td class=done>built {_unix_date(_t(manifest["generated"]))}</td>
</tr></table></BODY></HTML>
"""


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


def _main(manifest: dict, days: dict[str, list[dict]]) -> str:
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
            first = (f'<TD class={cls}><B>{escape(g["name"])}</B></TD>'
                     f"<TD class={cls}>{_kick(g)}</TD><TD class={cls}>{venue}</TD>")
            if g["frames"]:
                kf = _kickoff_frame(g)
                cells = []
                for f in g["frames"]:
                    c = "k" if f is kf else cls
                    cells.append(f'<TD class={c}><A HREF="{f["image"]}">{f["fhr"]}</A></TD>')
                cells += [f"<TD class={cls}></TD>"] * (ncols - len(g["frames"]))
                rows.append(
                    f"<TR>{first}<TD class={cls}><A HREF=\"games/{g['id']}/loop.html\">LOOP</A></TD>"
                    f"<TD class={cls}>{_run_cell(g)}</TD>"
                    + "".join(cells) + f"<TD class={cls}>{_summary(kf)}</TD></TR>")
            else:
                msg = escape(g["message"] or g["status"])
                rows.append(f"<TR>{first}<TD class={cls}></TD>"
                            f"<TD class={cls} COLSPAN={ncols + 2}><I>{msg}</I></TD></TR>")
        sections.append(f"""
<a name='d{key}'>
<H2> {_day_heading(key)}</A></H2>
<TABLE BORDER=1 CELLSPACING=0 CELLPADDING=1 ALIGN=CENTER>
<TR>
 <TH>Game</TH><TH>Kickoff</TH><TH>Stadium</TH><TH>Loop</TH><TH>RRFS Run</TH><TH COLSPAN={ncols} ALIGN=CENTER>Forecast Hour</TH><TH>At Kickoff</TH>
</TR>
{chr(10).join(rows)}
</TABLE>
<BR>""")

    if not sections:
        sections.append("<P><CENTER><I>No games found in the next 8 days.</I></CENTER>")
    return f"""<!DOCTYPE html>
<HTML>
<!-- As of {_unix_date(now)}, creating on github -->
{DO_NOT_EDIT * 4}<BASE TARGET="_top" >
<HEAD>
<TITLE> {TITLE}</TITLE>
{_site_meta("main.html", charset=False)}{_icon_links()}<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<META http-equiv="REFRESH" content="300">
<META http-equiv="Pragma" content="no-cache">
{MAIN_STYLE}</HEAD>
<BODY BGCOLOR=#EEEEEE>
<a name="top">
<CENTER><H1><FONT COLOR="#330033"> {TITLE}</FONT></H1></CENTER>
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
</BODY>
</HTML>
"""


def _about() -> str:
    return f"""<HTML>
<HEAD><TITLE>About These Forecasts</TITLE>
{_site_meta("about.html")}{_icon_links()}</HEAD>
<BODY BGCOLOR=#EEEEEE>
<CENTER><H2><FONT COLOR="#330033">About These Forecasts</FONT></H2></CENTER>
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
<A HREF="main.html">Back to the forecast table</A>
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
        f"{base}/games/{g['id']}/loop.html", f"{g['name']}: Kickoff Weather Forecast",
        description, f"{base}/games/{g['id']}/card.png?v={version}",
        f"Forecast radar near {g['venue']} at kickoff, with conditions at the stadium",
        large=True)


def _loop(manifest: dict, g: dict) -> str:
    frames = g["frames"]
    # Paths in the manifest are relative to the site root; this page is two levels down.
    images = ",\n".join(f'  "../../{f["image"]}"' for f in frames)
    labels = ",\n".join(f'  "F{f["fhr"]:03d}  {escape(f["label"])}"' for f in frames)
    frame_links = " ".join(
        f'<A HREF="javascript:go({i})">{f["fhr"]}</A>' for i, f in enumerate(frames))
    return f"""<HTML>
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
</HEAD>
<BODY BGCOLOR="#FFFFFF" onLoad="show(); start();">
<CENTER>
<FONT COLOR="#330033" SIZE=+2>{escape(g["name"])}</FONT> &nbsp;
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
<A HREF="../../index.html">Back to NFL Forecasts</A>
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

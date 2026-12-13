"""Build the static site: fetch the schedule, render forecasts, write manifest.json.

    football-weather-build --out site

Each game uses the newest RRFS run that covers its whole window (2 h before to
4 h after kickoff) and starts at least `spinup` hours before kickoff. Once that
cutoff passes, the game keeps the same run: the build is stateless, so it just
keeps choosing it, and old runs stay on AWS.

Loops over (run, forecast hour) rather than games: each hour's fields cover all
of CONUS, so one download serves every game valid at that hour. The GRIB data is
deleted as soon as it's decoded (see rrfs.fetch_hour).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import shutil
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import archive, rrfs
from .render import Crop, kickoff_label, make_crop, render_frame
from .schedule import Game, upcoming_games
from .stadiums import Stadium, find_stadium
from .webpage import write_site

log = logging.getLogger("football_weather")

# Status values written to manifest.json (the page shows a message for each).
FORECAST, WAITING, INDOOR, UNKNOWN_VENUE = "forecast", "waiting", "indoor", "unknown_venue"


@dataclass(frozen=True)
class Settings:
    pre: float = 2  # hours before kickoff to plot
    post: float = 4  # hours after kickoff to plot
    spinup: float = 4  # never use a run that starts less than this many hours before kickoff
    cycle_step: int = 3  # consider runs every this many hours (00, 03, 06, ... UTC)


@dataclass
class GamePlan:
    game: Game
    stadium: Stadium | None
    status: str
    message: str = ""
    init: datetime | None = None  # RRFS run used for this game
    final: bool = False  # True once no later run will be used (spin-up cutoff passed)
    fhrs: list[int] = field(default_factory=list)  # forecast hours to render
    frames: list[dict] = field(default_factory=list)
    crop: Crop | None = None


def window_hours(kickoff: datetime, pre: float, post: float) -> list[datetime]:
    """Whole UTC hours covering [kickoff - pre, kickoff + post]."""
    start = (kickoff - timedelta(hours=pre)).replace(minute=0, second=0, microsecond=0)
    end = kickoff + timedelta(hours=post)
    n = math.ceil((end - start).total_seconds() / 3600)
    return [start + timedelta(hours=i) for i in range(n + 1)]


def floor_cycle(t: datetime, step: int) -> datetime:
    """Latest cycle time (a multiple of `step` hours UTC) at or before t."""
    t = t.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return t - timedelta(hours=t.hour % step)


def last_allowed_cycle(kickoff: datetime, s: Settings) -> datetime:
    """The final run a game will use: the latest one at least `spinup` h before kickoff."""
    return floor_cycle(kickoff - timedelta(hours=s.spinup), s.cycle_step)


def first_covering_cycle(window_end: datetime) -> datetime:
    """Earliest extended cycle whose f084 reaches `window_end`."""
    need = window_end - timedelta(hours=rrfs.MAX_FHR)
    init = need.replace(minute=0, second=0, microsecond=0)
    init += timedelta(hours=(-init.hour) % 6)
    if init < need:
        init += timedelta(hours=6)
    return init


class Availability:
    """Cached checks of which forecast hours have been published."""

    def __init__(self, session):
        self.session, self.cache = session, {}

    def __call__(self, init: datetime, fhr: int) -> bool:
        key = (init, fhr)
        if key not in self.cache:
            self.cache[key] = rrfs.is_available(init, fhr, self.session)
        return self.cache[key]


def choose_cycle(hours: list[datetime], kickoff: datetime, now: datetime, s: Settings,
                 available: Availability, forced: datetime | None = None) -> datetime | None:
    """Newest published run that covers every hour in the window and starts at
    least `spinup` hours before kickoff. None if no run covers the window yet."""
    if forced is not None:
        candidates = [forced]
    else:
        latest = min(floor_cycle(now, s.cycle_step), last_allowed_cycle(kickoff, s))
        candidates = [latest - timedelta(hours=s.cycle_step * i)
                      for i in range(rrfs.MAX_FHR // s.cycle_step + 1)]
    for init in candidates:
        fhrs = [round((h - init).total_seconds() / 3600) for h in hours]
        if fhrs[0] < 0 or fhrs[-1] > rrfs.max_fhr(init):
            continue  # this run doesn't cover the whole game window
        if available(init, fhrs[-1]):
            return init
    return None


def plan_game(game: Game, now: datetime, s: Settings, available: Availability,
              forced: datetime | None = None) -> GamePlan:
    stadium = find_stadium(game.home, game.venue_name, game.neutral_site)
    if stadium is None:
        return GamePlan(game, None, UNKNOWN_VENUE,
                        f"No forecast: {game.venue_name or 'venue'} is not in stadiums.csv"
                        " (international games are outside the RRFS domain).")
    if not stadium.is_outdoor:
        roof = "a retractable roof" if stadium.roof == "retractable" else "a dome"
        return GamePlan(game, stadium, INDOOR, f"Indoors: {stadium.name} has {roof}.")

    hours = window_hours(game.kickoff, s.pre, s.post)
    init = choose_cycle(hours, game.kickoff, now, s, available, forced)
    if init is None:
        cyc = first_covering_cycle(hours[-1])
        return GamePlan(game, stadium, WAITING,
                        f"Waiting for RRFS to come into range (expected with the "
                        f"{cyc:%HZ %a %b} {cyc.day} run).")
    fhrs = [round((h - init).total_seconds() / 3600) for h in hours]
    final = init == last_allowed_cycle(game.kickoff, s)
    return GamePlan(game, stadium, FORECAST, "", init, final, fhrs)


def plan_signature(games: list[dict]) -> dict:
    """What the page shows for each game, for deciding whether to rebuild."""
    return {g["id"]: (g["status"], g["kickoff"], (g.get("cycle") or {}).get("init"))
            for g in games}


def build(out: Path, now: datetime, s: Settings, days: int, forced: datetime | None = None,
          only: set[str] | None = None, published_url: str | None = None,
          archive_dir: Path | None = None) -> dict | None:
    """Build the site into `out`. Returns the manifest, or None if skipped.

    With `published_url` (the live site's manifest.json), the build is skipped
    when that site already shows the same run for every game.

    With `archive_dir`, past games are copied from that archive into the site,
    and games that now have their final run are added to it (see archive.py).
    """
    session = rrfs.make_session()
    games = upcoming_games(now, days=days, game_hours=s.post, session=session)
    if only:
        games = [g for g in games if g.id in only or g.home in only or g.away in only]
    available = Availability(session)
    plans = [plan_game(g, now, s, available, forced) for g in games]
    for p in plans:
        run = f"{p.init:%d %HZ}{' (final)' if p.final else ''}" if p.init else "-"
        log.info("%-10s %-9s run %s", p.game.name, p.status, run)

    entries = [_game_entry(p, s) for p in plans]
    if published_url:
        published = _published_games(published_url, session)
        if published is not None and plan_signature(published) == plan_signature(entries):
            log.info("%s already shows these runs; nothing to do", published_url)
            return None

    by_hour: dict[tuple[datetime, int], list[GamePlan]] = defaultdict(list)
    for p in plans:
        for f in p.fhrs:
            by_hour[(p.init, f)].append(p)

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    grid = None
    for init, fhr in sorted(by_hour):
        log.info("%s f%03d: %d game(s)", f"{init:%d %HZ}", fhr, len(by_hour[(init, fhr)]))
        fields = rrfs.fetch_hour(init, fhr, session=session, grid=grid)
        grid = fields.grid
        for p in by_hour[(init, fhr)]:
            if p.crop is None:
                p.crop = make_crop(grid, p.stadium)
            rel = Path("games") / p.game.id / f"f{fhr:03d}.gif"
            summary = render_frame(fields, p.crop, p.game, p.stadium, out / rel)
            p.frames.append({
                "fhr": fhr,
                "valid": fields.valid.isoformat(),
                "label": kickoff_label(fields.valid, p.game.kickoff),
                "image": rel.as_posix(),
                "at_stadium": summary,
            })
        del fields  # free this hour's arrays before fetching the next

    current = [_game_entry(p, s) for p in plans]
    past = (archive.restore(archive_dir, out, {g["id"] for g in current})
            if archive_dir else [])
    manifest = {
        "generated": now.isoformat(),
        "settings": asdict(s),
        "games": current,
        "past": past,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    write_site(out, manifest)
    if archive_dir and forced is None:  # a forced test run is not the real forecast
        archive.update(archive_dir, out, current)
    log.info("wrote %s", out)
    return manifest


def _published_games(url: str, session) -> list[dict] | None:
    """Games in the live site's manifest, or None if it can't be read."""
    try:
        resp = session.get(url, timeout=30)
        resp.raise_for_status()
        return resp.json()["games"]
    except Exception as exc:  # first deploy, site down, bad JSON: just rebuild
        log.info("could not read %s (%s); building", url, exc)
        return None


def _game_entry(p: GamePlan, settings: Settings) -> dict:
    g, s = p.game, p.stadium
    cycle = None
    if p.init is not None:
        cycle = {"init": p.init.isoformat(), "final": p.final,
                 "last_allowed": last_allowed_cycle(g.kickoff, settings).isoformat()}
    return {
        "id": g.id, "name": g.name, "away": g.away, "home": g.home, "week": g.week,
        "kickoff": g.kickoff.isoformat(),
        "venue": s.name if s else g.venue_name,
        "city": f"{s.city}, {s.state}" if s else g.venue_city,
        "lat": s.lat if s else None, "lon": s.lon if s else None,
        "roof": s.roof if s else None, "tz": s.tz if s else None,
        "status": p.status, "message": p.message, "cycle": cycle,
        "frames": sorted(p.frames, key=lambda f: f["fhr"]),
    }


def main(argv: list[str] | None = None) -> None:
    d = Settings()
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("site"), help="output directory (replaced)")
    ap.add_argument("--cycle", help="use this RRFS run (YYYYMMDDHH) for every game, for testing")
    ap.add_argument("--days", type=int, default=8, help="days of schedule to include")
    ap.add_argument("--pre", type=float, default=d.pre, help="hours before kickoff to plot")
    ap.add_argument("--post", type=float, default=d.post, help="hours after kickoff to plot")
    ap.add_argument("--spinup", type=float, default=d.spinup,
                    help="stop updating a game with runs that start less than this many hours "
                         "before kickoff")
    ap.add_argument("--cycle-step", type=int, default=d.cycle_step, choices=(1, 3, 6),
                    help="hours between RRFS runs considered (6 = extended runs only)")
    ap.add_argument("--only", help="comma-separated game ids or team abbreviations (for testing)")
    ap.add_argument("--skip-if-published", metavar="URL",
                    help="live manifest.json URL; skip the build if every game already shows "
                         "the run it would get")
    ap.add_argument("--archive", type=Path, metavar="DIR",
                    help="past-games archive (in CI, a checkout of the archive branch): "
                         "past games are kept on the site and final games are added to it")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    forced = (datetime.strptime(args.cycle, "%Y%m%d%H").replace(tzinfo=timezone.utc)
              if args.cycle else None)
    only = set(args.only.split(",")) if args.only else None
    settings = Settings(args.pre, args.post, args.spinup, args.cycle_step)
    manifest = build(args.out, datetime.now(timezone.utc), settings, args.days, forced, only,
                     args.skip_if_published, args.archive)
    # In GitHub Actions, tell later steps whether there is a new site to deploy.
    if gh_output := os.environ.get("GITHUB_OUTPUT"):
        with open(gh_output, "a") as f:
            f.write(f"built={'true' if manifest is not None else 'false'}\n")


if __name__ == "__main__":
    main()

"""Past games: keep each game's final forecast after it leaves the schedule.

The build starts from an empty site every time, so finished games would vanish.
Instead, once a game has its final RRFS run (the one it keeps through kickoff),
its frames, preview card and manifest entry are copied into an archive folder.
In CI that folder is a checkout of the repository's `archive` branch, which the
workflow commits and pushes, so the archive has full history.

    archive/
      games.json              manifest entries of archived games, oldest first
      games/<ESPN id>/        fNNN.gif frames and card.png

Entries are only ever added or refreshed, never removed.  To redraw archived
preview cards after changing their design, delete the card.png files: the next
build draws any that are missing.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from .webpage import game_path

log = logging.getLogger("football_weather")

INDEX = "games.json"
README = """# kickoffwx past-games archive

Written by the site build (football_weather/archive.py); do not edit by hand.
Each game's final RRFS forecast: frames and preview card in games/<ESPN id>/,
manifest entries in games.json.
"""


def load(archive: Path) -> list[dict]:
    path = Path(archive) / INDEX
    return json.loads(path.read_text()) if path.exists() else []


def is_final(g: dict) -> bool:
    """A game whose forecast will not change again."""
    return bool(g["frames"]) and g["status"] == "forecast" and bool((g.get("cycle") or {}).get("final"))


def restore(archive: Path, site: Path, current_ids: set[str]) -> list[dict]:
    """Copy archived games that are no longer on the schedule into the site.

    Returns their manifest entries, newest first."""
    archive, site = Path(archive), Path(site)
    past = [g for g in load(archive) if g["id"] not in current_ids]
    for g in past:
        src = archive / "games" / g["id"]
        dest = site / "games" / g["id"]
        dest.mkdir(parents=True, exist_ok=True)
        for f in src.glob("f*.gif"):
            shutil.copyfile(f, dest / f.name)
        if (src / "card.png").exists():
            page = site / game_path(g)
            page.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / "card.png", page / "card.png")
    log.info("restored %d past game(s) from %s", len(past), archive)
    return sorted(past, key=lambda g: g["kickoff"], reverse=True)


def update(archive: Path, site: Path, games: list[dict]) -> list[str]:
    """Add the site's final games to the archive.  Returns the ids added or changed."""
    archive, site = Path(archive), Path(site)
    archive.mkdir(parents=True, exist_ok=True)
    entries = {g["id"]: g for g in load(archive)}
    changed = []
    for g in games:
        if not is_final(g) or entries.get(g["id"]) == g:
            continue
        dest = archive / "games" / g["id"]
        dest.mkdir(parents=True, exist_ok=True)
        for f in g["frames"]:
            shutil.copyfile(site / f["image"], dest / Path(f["image"]).name)
        card = site / game_path(g) / "card.png"
        if card.exists():
            shutil.copyfile(card, dest / "card.png")
        entries[g["id"]] = g
        changed.append(g["id"])
    if changed:
        ordered = sorted(entries.values(), key=lambda g: (g["kickoff"], g["id"]))
        (archive / INDEX).write_text(json.dumps(ordered, indent=1) + "\n")
        (archive / "README.md").write_text(README)
        log.info("archived %s", ", ".join(entries[i]["name"] for i in changed))
    return changed

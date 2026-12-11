#!/usr/bin/env python3
"""
Build data/ga_rooms.json: the classrooms at Illinois that a student can walk
into, from the Registrar's official list, and the room files built from it.

The Registrar publishes "General Assignment Classroom Capacities by Building":
every centrally scheduled classroom, with its own seat count and room type.
  https://registrar.illinois.edu/faculty-staff/course-catalog-and-scheduling/classroom-capacities/

Course Explorer lists every room a class meets in, which includes departmental
labs and studios nobody outside the department may use. A free-room list built
from it would list rooms you can't enter, so only the official rooms are kept.

Usage:
    python3 scripts/build_illinois_ga.py   # fetch the page, write data/ga_rooms.json
"""
import html
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GA_FILE = ROOT / "data" / "ga_rooms.json"
URL = "https://registrar.illinois.edu/faculty-staff/course-catalog-and-scheduling/classroom-capacities/"
EXPECT_AT_LEAST = 250  # fewer means the page changed; keep the old list

# The Registrar's building name -> the name the map and class data use, where they differ.
# Anything not here is used as written; a building that doesn't join is reported, not guessed.
REGISTRAR_ALIASES = {
    "School of Information Sciences Building": "Graduate School of Library and Information Science",
    "Speech & Hearing Science Building": "Speech and Hearing Science Building",
    "Wymer Hall": "Steven S. Wymer Hall",
}
NOTE = ("Only the university's general assignment classrooms (centrally scheduled by the "
        "Registrar) are included. Departmental labs and studios belong to someone else and "
        "are left out. Seats are the room's official capacity. Hours each room is taken by "
        "a scheduled class, per weekday; a room not listed as busy has NO CLASS SCHEDULED, "
        "which is not the same as unlocked.")


def norm_room(n):
    return re.sub(r"^0+(?=.)", "", str(n).strip().upper())


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0 (campusquiet.com room roster)"})
    s = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
    rows = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", s, flags=re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, flags=re.S)]
        if len(cells) >= 5 and cells[3].isdigit():
            rows.append(cells)
    buildings = {}
    for name, code, room, cap, kind in (c[:5] for c in rows):
        name = REGISTRAR_ALIASES.get(name, name)
        b = buildings.setdefault(name, {"code": re.sub(r"^1", "", code), "rooms": {}})
        b["rooms"][norm_room(room)] = {"capacity": int(cap), "type": kind}
    return buildings


def main():
    b = fetch()
    n = sum(len(x["rooms"]) for x in b.values())
    if n < EXPECT_AT_LEAST:
        sys.exit(f"only {n} rooms found; the page changed shape, keeping the old list")
    GA_FILE.write_text(json.dumps({"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                   "source": URL, "buildings": b}, indent=1) + "\n")
    print(f"{n} general assignment rooms in {len(b)} buildings -> {GA_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

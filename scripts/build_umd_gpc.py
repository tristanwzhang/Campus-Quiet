#!/usr/bin/env python3
"""
Build data/umd/gpc_rooms.json: which of Maryland's classrooms a student can
actually walk into, and filter data/umd/rooms.json down to them.

Why this exists. Testudo lists every room a class meets in -- 721 of them. Only
about half are General Purpose Classrooms (GPCs), the centrally scheduled rooms
the Registrar says are "unlocked during standard operating hours". The rest are
departmental labs, studios, offices and seminar rooms that belong to someone
else. A "free room" list that includes a chemistry teaching lab or a
graduate-assistant office is listing rooms nobody could possibly be allowed to
use, which is the complaint this fixes.

Source: UMD's 25Live public location search (the system the Provost and the
Registrar name as the classroom scheduling system). Each room carries an
official category ("General Purpose Classroom", "TERP Classroom", "Computer
Classroom") and the room's MAXIMUM CAPACITY, which is the room's own seat count
and not a section cap, so it is safe to print.

    https://25live.collegenet.com/25live/data/umd/run/list/listdata.json

Only a room 25Live calls a General Purpose or Computer Classroom is kept. A room
25Live does not list at all is left out: unknown beats wrong. Residence-hall
seminar rooms (Prince Frederick) are card access and are left out too.

Usage:
    python3 scripts/build_umd_gpc.py            # fetch 25Live, then filter rooms.json
    python3 scripts/build_umd_gpc.py --offline  # re-filter rooms.json from the committed roster
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GPC_FILE = ROOT / "data" / "umd" / "gpc_rooms.json"
ROOMS_FILE = ROOT / "data" / "umd" / "rooms.json"
CODES_FILE = ROOT / "data" / "umd" / "building_codes.json"

ENDPOINT = "https://25live.collegenet.com/25live/data/umd/run/list/listdata.json"
# A fetch that finds far fewer rooms than this means the endpoint changed shape
# or started refusing us, and writing the result would empty the room list.
EXPECT_AT_LEAST = 250
NOTE = ("Only the university's general-purpose classrooms (centrally scheduled, "
        "listed in 25Live) are included. Departmental labs, studios, offices and "
        "residence-hall rooms belong to someone else and are left out. ")


def norm(item_name):
    """'SQH 1101' -> 'SQH1101', the id Testudo-derived data uses."""
    return re.sub(r"\s+", "", item_name).upper()


def is_gpc(category, formal_name):
    """A General Purpose or Computer Classroom. One Martin Hall room carries a
    region tag and no category but is named 'GP Classrm', so the name counts."""
    return ("General Purpose Classroom" in category
            or "Computer Classroom" in category
            or bool(re.search(r"\bGP Classrm\b", formal_name or "")))


def fetch_building(prefix):
    q = dict(compsubject="location", order="asc", sort="name", page=1, page_size=1000,
             obj_cache_accl=0, caller="pro-ListService.getData", name=prefix)
    req = urllib.request.Request(f"{ENDPOINT}?{urllib.parse.urlencode(q)}",
                                 headers={"User-Agent": "Mozilla/5.0 (campusquiet.com room roster)"})
    return json.loads(urllib.request.urlopen(req, timeout=40).read())


def build_roster():
    codes = sorted(json.loads(CODES_FILE.read_text())["codes"])
    rooms, seen = {}, 0
    for code in codes:
        data = fetch_building(code)
        for r in data.get("rows", []):
            row = r["row"]
            seen += 1
            fid = norm(row[0]["itemName"])
            category, formal = row[2] or "", row[1] or ""
            if not is_gpc(category, formal):
                continue
            cap = row[5] if isinstance(row[5], int) and row[5] > 0 else None
            rooms[fid] = {"category": category.replace("> ", "").strip(", "), "capacity": cap}
        time.sleep(0.15)
    return rooms, seen


def apply_to_rooms_file(path=None):
    """Drop every room that is not a general-purpose classroom, give the rest the
    room's official capacity, and keep each building's entry so the app can say
    why a building has no list instead of pretending nothing is scheduled there.
    Safe to run twice; safe to call after the class sweep rewrites rooms.json."""
    path = path or ROOMS_FILE
    gpc = json.loads(GPC_FILE.read_text())["rooms"]
    doc = json.loads(path.read_text())
    kept = dropped = 0
    for name, b in doc["buildings"].items():
        keep = {}
        for fid, room in b["rooms"].items():
            g = gpc.get(norm(fid))
            if not g:
                dropped += 1
                continue
            room = {**room}
            if g["capacity"]:
                room["capacity"] = g["capacity"]
            keep[fid] = room
            kept += 1
        b["rooms"] = keep
        if keep:
            b.pop("note", None)
        else:
            b["note"] = "No general-purpose classrooms in this building."
    doc["note"] = (NOTE + "Hours each room is taken by a scheduled class, per weekday. "
                   "A room not listed as busy has NO CLASS SCHEDULED, which is not the "
                   "same as unlocked. Seats are the room's official maximum capacity.")
    doc["gpc_only"] = True
    path.write_text(json.dumps(doc, indent=1) + "\n")
    return kept, dropped


def main():
    offline = "--offline" in sys.argv
    if not offline:
        rooms, seen = build_roster()
        print(f"25Live rows read: {seen}; general-purpose classrooms: {len(rooms)}")
        if len(rooms) < EXPECT_AT_LEAST:
            print(f"only {len(rooms)} rooms (expected at least {EXPECT_AT_LEAST}) -- "
                  f"25Live changed or refused us; roster NOT written", file=sys.stderr)
            return 1
        GPC_FILE.write_text(json.dumps({
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "University of Maryland 25Live public location search",
            "sourceUrl": ENDPOINT,
            "rule": "category contains General Purpose Classroom or Computer Classroom",
            "rooms": dict(sorted(rooms.items())),
        }, indent=1) + "\n")
    kept, dropped = apply_to_rooms_file()
    print(f"rooms.json: kept {kept}, left out {dropped} departmental/other rooms")
    return 0


if __name__ == "__main__":
    sys.exit(main())

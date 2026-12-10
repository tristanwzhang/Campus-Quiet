#!/usr/bin/env python3
"""
Build data/osu/ga_rooms.json: which of Ohio State's classrooms a student can
actually walk into, and filter the room files down to them.

The class API lists every room a class meets in -- about 880 of them. The
Registrar's "General Assignment Rooms" pages list the ~330 centrally scheduled
classrooms. The rest are departmental labs, studios and seminar rooms that
belong to someone else, so a free-room list that includes them lists rooms
nobody outside the department may use.

Source (one page per term, official, with each room's capacity):
  https://registrar.osu.edu/staff-resources/class-catalog-and-space/general-assignment-rooms/<term>-general-assignment-rooms/

Usage:
    python3 scripts/build_osu_ga.py            # fetch the pages, then filter every rooms file
    python3 scripts/build_osu_ga.py --offline  # re-filter from the committed roster
"""
import html
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GA_FILE = ROOT / "data" / "osu" / "ga_rooms.json"
# roster key -> (page slug, rooms file)
TERMS = {
    "autumn2026": ("autumn-2026", ROOT / "data/osu/rooms.json"),
    "spring2027": ("spring-2027", ROOT / "data/osu/rooms.spring2027.json"),
}
PAGE = ("https://registrar.osu.edu/staff-resources/class-catalog-and-space/"
        "general-assignment-rooms/{}-general-assignment-rooms/")
EXPECT_AT_LEAST = 250  # fewer means the page changed shape; don't empty the list
NOTE = ("Only the university's general assignment classrooms (centrally scheduled by "
        "the Registrar) are included. Departmental labs, studios and seminar rooms "
        "belong to someone else and are left out. ")


def fetch(slug):
    req = urllib.request.Request(PAGE.format(slug), headers={"User-Agent": "Mozilla/5.0 (campusquiet.com room roster)"})
    text = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
    text = html.unescape(re.sub(r"<[^>]+>", "\n", re.sub(r"<script.*?</script>|<style.*?</style>", "", text, flags=re.S)))
    rooms = {}
    for m in re.finditer(r"ID:\s*([A-Z]{2,4}\d{3,4}[A-Z]?)\s*Capacity:\s*(\d+)", text):
        rooms[m.group(1)] = int(m.group(2))
    return rooms


def build_roster():
    doc = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "terms": {}}
    for key, (slug, _) in TERMS.items():
        try:
            rooms = fetch(slug)
        except Exception as e:  # a term not posted yet is normal
            print(f"{key}: not fetched ({e})", file=sys.stderr)
            continue
        if len(rooms) < EXPECT_AT_LEAST:
            print(f"{key}: only {len(rooms)} rooms found, page changed? keeping the old list", file=sys.stderr)
            continue
        doc["terms"][key] = rooms
        print(f"{key}: {len(rooms)} general assignment rooms")
    old = json.loads(GA_FILE.read_text())["terms"] if GA_FILE.exists() else {}
    for k, v in old.items():
        doc["terms"].setdefault(k, v)
    GA_FILE.write_text(json.dumps(doc, indent=1) + "\n")


def apply_to_rooms_file(path, key=None):
    """Drop every room that is not a general assignment classroom and use the
    Registrar's capacity. Safe to run twice and after a class sweep."""
    if key is None:
        key = next((k for k, (_, p) in TERMS.items() if p == path), None)
    terms = json.loads(GA_FILE.read_text())["terms"]
    ga = terms.get(key) or terms.get("autumn2026")
    doc = json.loads(path.read_text())
    kept = dropped = 0
    for b in doc["buildings"].values():
        keep = {}
        for fid, room in b["rooms"].items():
            if fid not in ga:
                dropped += 1
                continue
            keep[fid] = {**room, "capacity": ga[fid]}
            kept += 1
        b["rooms"] = keep
        if keep:
            b.pop("note", None)
        else:
            b["note"] = "No general assignment classrooms in this building."
    doc["note"] = (NOTE + "Hours each room is taken by a scheduled class, per weekday. A room "
                   "not listed as busy has NO CLASS SCHEDULED, which is not the same as unlocked. "
                   "Seats are the room's official capacity.")
    doc["gpc_only"] = True
    path.write_text(json.dumps(doc, indent=1) + "\n")
    return kept, dropped


if __name__ == "__main__":
    if "--offline" not in sys.argv:
        build_roster()
    for key, (_, path) in TERMS.items():
        if path.exists():
            print(key, "kept %d, left out %d" % apply_to_rooms_file(path, key))

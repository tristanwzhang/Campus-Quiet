#!/usr/bin/env python3
"""
Build Maryland building hours into data/umd/building_hours.json, in the same
shape build_hours.py produces for Illinois and build_osu_hours.py for Columbus,
so app.js can read any of the three.

**Maryland publishes no per-building hours spreadsheet** — nothing like
Illinois' Facilities file or Ohio State's registrar classroom-pool schedule. It
DOES publish one campus-wide rule, which an earlier version of this file missed
because it was looking for a table. UMPD Building Security Services, the office
that controls the door locks ("Locking/unlocking is controlled by remote
electronic programming"), states:

    Campus academic and administrative facilities are generally open to the
    public from 7:00am to 9:00pm Monday through Friday during the academic
    year. Unless specifically requested, these facilities are closed on
    weekends and University holidays. [...] Regularly scheduled classes and
    exams [...] exterior doors to the appropriate facilities will be unlocked
    during the scheduled period.
    https://umpd.umd.edu/about-us/our-units/building-security-systems

That is applied below to the buildings that are plainly academic, with each
building's own scheduled classes added on top, because the same page says the
doors unlock for them. It is a GENERAL rule, not a per-building schedule, and
the entries say so (`generalRule`) rather than posing as one.

Everything else rides the class-timetable fallback in app.js.

The sources, each checked live on 2026-10-16 and again on 2026-10-19:

  1. **University Libraries, via LibCal** — the best hours feed on any of the
     three campuses. Key-less, and it answers with DATED hours eight weeks
     ahead, where the Illinois and Ohio State feeds publish seven days.
         https://umd.libcal.com/api_hours_grid.php?iid=0&format=json&weeks=N
     Only McKeldin and Hornbake are buildings in their own right. The
     Architecture, Art, Performing Arts and STEM libraries are tenants inside
     other buildings, and a tenant's hours are not its building's hours — the
     same call Columbus made for its in-building libraries.

  2. **Stamp Student Union** — a weekly table that states its own validity
     ("Fall Semester 2026 Hours, August 27 through December 20") plus dated
     exception tables for Labor Day, Fall Break, Thanksgiving and Winter Break.
     That is the only published source on this campus for break-day hours.
         https://stamp.umd.edu/visit/hours_operation

  3. **RecWell**, on its per-facility pages. NOT on
     /facilities/todays-facility-hours, which renders empty and has no API
     behind it either — verified in a browser with the network log open. The
     four tables on a facility page are the four terms, and the labels are
     `data-title` attributes rather than visible text, which is why a naive
     text scrape sees four identical unlabelled tables.

What is deliberately NOT here:

  * **Dining venues that are tenants.** The cafes in McKeldin, Tawes, Iribe and
    the rest publish hours, but a cafe's hours are not its building's hours.
    Only the three dining HALLS, which are buildings in their own right, are
    used. (An earlier version of this file said Dining publishes no hours at
    all. It does — they load a few seconds after the page does, from a public
    Google Sheet the page itself reads, which a first look at the page missed.)
  * Any hours derived from the class timetable. Ohio State's registrar proxy
    earns its `classDerived` flag by being a published schedule; inventing one
    here from our own class data would be circular.

Usage:
  python3 scripts/build_umd_hours.py
  python3 scripts/build_umd_hours.py --print-skipped   # also list what was dropped
"""

import argparse
import html as htmllib
import json
import re
import sys
import time
import urllib.request
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "data" / "umd" / "building_hours.json"
CLASS_FILE = ROOT / "data" / "umd" / "class_activity.json"
TENANTS_FILE = ROOT / "data" / "umd" / "tenants.json"

UA = {"User-Agent": "Mozilla/5.0 (campusquiet.com hours build)"}
WEEKS = 10                      # LibCal served 8 happily; ask for the whole term

LIBCAL = "https://umd.libcal.com/api_hours_grid.php?iid=0&format=json&weeks=%d"
LIBCAL_SOURCE = "University of Maryland Libraries hours"
LIBCAL_URL = "https://www.lib.umd.edu/visit/hours"

DINING_PAGE = "https://dining.umd.edu/hours/open-now"
DINING_SOURCE = "UMD Dining Services published hours"
# The page's own script names the sheet and the tab, so they are read from it
# rather than trusted as constants. These are only the fallback if that fails.
DINING_SHEET_FALLBACK = ("1vdWskGO2-aJfKLSW8-3zMaj_nx4SBJHF3OvMEy4-ZNo", "479022338")
# Hall label in the sheet's first column -> the building the map uses. 251 North
# is the Denton Area Dining Hall (the printed campus directory pairs them:
# "251 NORTH/DENTON AREA DINING HALL"); Yahentamitsi is its class-data name.
DINING_HALLS = {
    "South Campus": "South Campus Dining Hall",
    "251 North": "Denton Area Dining Hall",
    "Yahentamitsi": "Yahentamitsi Dining Hall",
}

HEALTH_URL = "https://health.umd.edu/your-visit/hours-and-location"
HEALTH_SOURCE = "University Health Center published hours"
HEALTH_BUILDING = "University Health Center"

UMPD_URL = "https://umpd.umd.edu/about-us/our-units/building-security-systems"
UMPD_SOURCE = "UMD Police Building Security Services \u2014 general academic building hours"
DIRECTORY_FILE = ROOT / "data" / "umd" / "directory.json"
ROOMS_FILE = ROOT / "data" / "umd" / "rooms.json"

STAMP_URL = "https://stamp.umd.edu/visit/hours_operation"
STAMP_SOURCE = "Adele H. Stamp Student Union published hours"

RECWELL_SOURCE = "UMD RecWell facility hours"

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# LibCal location id -> the building name the map uses, which is the name
# Testudo's class data uses, because that is what the two files join on.
# Hornbake's official scheduling name is "Undergraduate Library"; everyone
# calls it Hornbake, and BUILDINGS_UMD carries the friendly label.
LIBCAL_BUILDINGS = {
    13231: ("McKeldin Library", "MCK"),
    17964: ("Undergraduate Library", "HBK"),
}

# RecWell facility page -> (building name the map uses, code, the row in the
# table that IS the building rather than something inside it).
#
# The row matters: Eppley's table lists the Natatorium, the Member Services
# Desk and Sneakers Cafe alongside the building, and those are tenants. Taking
# the first row would have given the building the swimming pool's hours.
RECWELL = {
    "https://recwell.umd.edu/eppley-recreation-center-0":
        ("Eppely Recreation Center", "ERC", "Eppley Recreation Center"),
    "https://recwell.umd.edu/reckord-armory":
        ("Armory (Reckord)", "ARM", "Reckord Armory Gym"),
    # No classes meet in Ritchie, so it has no scheduling code; it is joined to
    # the register by number (004) through GIS_ALIASES_UMD, as Stamp is. The page
    # was once described as old, but its Fall Semester tab matches Eppley's
    # exactly and RecWell's dated /facility-alerts table lists both on the same
    # hours, so the two agree.
    "https://recwell.umd.edu/ritchie-coliseum-0":
        ("Ritchie Coliseum", None, "Ritchie Coliseum"),
}
POOL_URL = "https://recwell.umd.edu/outdoor-aquatic-center"

# ── event venues ──
# Maryland Athletics publishes an iCalendar feed per sport (Sidearm Sports). The
# stadium has no hours, only games, so the feed is the whole of what is known.
ATHLETICS_ICS = "https://umterps.com/calendar.ashx/calendar.ics?sport_id=%d"
ATHLETICS_SPORT_IDS = (1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 16, 17, 19, 30)   # the ids that return events
STADIUM_SCHEDULE_URL = "https://umterps.com/sports/football/schedule"
STADIUM_SOURCE = "Maryland Athletics schedule"
STADIUM_BUILDING = "SECU Stadium"  # register name: "Maryland Stadium Building Upper Deck", #368

COLE_BUILDING = "Cole Student Activities Building"   # directory #162, "Key Places of Interest"
BIKE_SHOP_URL = "https://recwell.umd.edu/programs-activities/adventure-program/bike-shop"
DRISKELL_URL = "https://driskellcenter.umd.edu/visit"
# The register calls it "Aquatic Center" (building 399); RecWell calls it the
# Outdoor Aquatic Center and places it "on the west end of Eppley Recreation
# Center". The directory puts both in map grid D7. The identification is an
# inference from that — there is no other standalone aquatic building — and is
# flagged as one in docs/maryland.md.
POOL_BUILDING = "Aquatic Center"
RECWELL_TERM = "Fall Semester"          # which data-title tab to read

# Stamp is not in the class data at all — no classes meet there — so it has no
# scheduling code. It is carried as a building in its own right, the way
# Illinois carries the Illini Union, and GIS_ALIASES_UMD points its name at the
# register's building number (163, per MD iMAP).
STAMP_BUILDING = "Stamp Student Union"

# Days the UNIVERSITY is shut, from its own staff holiday calendar — the
# observed column, not the earned one, because that is the day the doors are
# locked. https://uhr.umd.edu/employee-resources/holiday-calendar
#
# This is the distinction the Ohio State work turned on: a day with no classes
# is not the same as a day with locked doors, and only the second belongs here.
# Two published sources agree on the one that is easy to get wrong — HR lists
# 12 October as "Indigenous Peoples Day - Fall Break", and Stamp's own hours
# page independently prints that Monday as Closed while showing the Tuesday
# open until 6pm.
#
# Election Day is earned on 3 November 2026 but OBSERVED on 17 March 2027, so
# it is not a closure this term; Veteran's Day and President's Day are likewise
# observed in the December break rather than on the date they are named for.
CAMPUS_CLOSED = [
    "2026-09-07",   # Labor Day
    "2026-10-12",   # Indigenous Peoples Day / Fall Break
    "2026-11-26",   # Thanksgiving Day
    "2026-11-27",   # Thanksgiving Holiday
    "2026-12-25",   # Christmas Day
    "2026-12-28",   # President's Day, observed
    "2026-12-29",   # Winter Break
    "2026-12-30",   # Veteran's Day, observed
    "2026-12-31",   # Winter Break
    # Spring 2027, same calendar, OBSERVED column (read 2026-12-10): New Year's Day, Martin Luther King
    # Day, and the three Spring Break days HR calls university holidays (Mar 15 and 16, plus Election Day
    # observed Mar 17). Presidents' Day is observed on Dec 27, 2027, so Feb 15 closes nothing.
    "2027-01-01", "2027-01-18", "2027-03-15", "2027-03-16", "2027-03-17",
]

# No classes, but the university is open and the doors are very likely
# unlocked. On these days the class-timetable fallback has run out of ground to
# stand on and app.js makes it say nothing rather than guess shut — the same
# treatment Ohio State's "Academic Holidays (no classes, offices open)" get.
#
# Derived by subtracting the holiday calendar above from the registrar's
# no-class days, which is two published sources rather than a judgement:
# Fall Break is 12-13 October and only the 12th is a holiday; the Thanksgiving
# recess starts Wednesday the 25th and only the 26th and 27th are holidays.
CLASSES_OUT = ["2026-10-13", "2026-11-25",
               # Spring: the rest of Spring Break's weekdays (offices open) and the reading day, May 12.
               "2027-03-18", "2027-03-19", "2027-05-12"]

TERM = "2026/fall"
TERM_RANGE = ["2026-08-31", "2026-12-11"]    # first and last day of classes
FINALS_END = "2026-12-21"                    # last day of final examinations

# Spring 2027, from the catalog's semester calendar (read 2026-12-10).
SPRING = ["2027-01-27", "2027-05-11"]        # first and last day of classes
SPRING_FINALS_END = "2027-05-20"             # last day of final examinations
SPRING_BREAK = ["2027-03-14", "2027-03-21"]  # RecWell prints no hours for it, so it is left unknown
BETWEEN = ["2026-12-22", "2027-01-26"]       # after Fall finals, before Spring classes: not "the academic year"
SPRING_TAB = "Spring Semester"
ROOMS_SPRING = ROOT / "data" / "umd" / "rooms.spring2027.json"
CLASS_SPRING = ROOT / "data" / "umd" / "class_activity.spring2027.json"


def fetch(url, tries=4, timeout=30):
    """GET with short retries. These hosts sit behind an edge that refuses a
    connection outright now and then — all three refused once on 2026-10-16 and
    answered seconds later — so a single attempt is not a verdict."""
    for attempt in range(tries):
        try:
            return urllib.request.urlopen(
                urllib.request.Request(url, headers=UA), timeout=timeout
            ).read().decode("utf-8", "replace")
        except Exception as err:
            if attempt == tries - 1:
                print(f"  giving up on {url}: {type(err).__name__}", file=sys.stderr)
                return None
            time.sleep(3 * (attempt + 1))
    return None


# ── time parsing ──────────────────────────────────────────────────────────────
# One parser for all three sources, because they write the same clock three
# ways: "8am", "7 a.m.", "Noon", "midnight", "1:30 a.m.".

_TIME = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?$", re.I)


def clock(text):
    """'1:30 a.m.' -> 1.5, 'noon' -> 12, 'midnight' -> 24. None if unreadable.

    Midnight is 24 rather than 0 because every use of it here is the END of a
    range that started the same day. A start-of-day midnight is handled by the
    caller, which knows which side of the range it is reading.
    """
    t = (text or "").strip().lower().replace("–", "-").replace("\xa0", " ")
    t = re.sub(r"\s+", " ", t).strip(" .")
    if t in ("midnight", "12 midnight"):
        return 24.0
    if t in ("noon", "12 noon"):
        return 12.0
    m = _TIME.match(t + ("" if t.endswith((".", "m")) else ""))
    if not m:
        m = _TIME.match(t)
    if not m:
        return None
    hour = int(m.group(1)) % 12
    if m.group(3).lower() == "p":
        hour += 12
    return hour + int(m.group(2) or 0) / 60


def span(text):
    """'7 a.m. to 1:30 a.m.' -> [7, 25.5]. None when either end is unreadable.

    A closing time at or before the opening time is the next morning, so it
    gets 24 added: Stamp really is open until 1:30am on a Friday, and recording
    that as [7, 1.5] would make the building read as shut all evening.
    """
    t = (text or "").replace("–", "-").replace("—", "-").replace("\xa0", " ")
    t = re.sub(r"\s+", " ", t).strip()
    if re.fullmatch(r"(?i)closed", t):
        return []
    if re.fullmatch(r"(?i)24\s*hours?", t):
        return [0.0, 24.0]
    parts = re.split(r"\s+to\s+|\s*-\s*|\s*–\s*", t, maxsplit=1)
    if len(parts) != 2:
        return None
    a, b = clock(parts[0]), clock(parts[1])
    if a is None or b is None:
        return None
    if a == 24.0:                       # a range that OPENS at midnight starts at 0
        a = 0.0
    if b <= a:
        b += 24
    return [a, b]


# ── day-group parsing ─────────────────────────────────────────────────────────
# Every source writes these differently, and RecWell writes them differently on
# each page: "Monday to Friday", "Monday through Friday", "MON though THURS"
# (their typo), "SAT and SUN", "Saturday & Sunday". Anything unrecognised is
# reported rather than guessed at — a mis-read day group silently moves a
# building's hours onto the wrong day.

_DAY_WORDS = {
    "mon": "monday", "monday": "monday", "tue": "tuesday", "tues": "tuesday",
    "tuesday": "tuesday", "wed": "wednesday", "weds": "wednesday",
    "wednesday": "wednesday", "thu": "thursday", "thur": "thursday",
    "thurs": "thursday", "thursday": "thursday", "fri": "friday",
    "friday": "friday", "sat": "saturday", "saturday": "saturday",
    "sun": "sunday", "sunday": "sunday",
}


def day_group(text):
    """'Monday through Thursday' -> the four weekday names. None if unreadable."""
    t = (text or "").lower().replace("\xa0", " ")
    t = re.sub(r"[–—]", "-", t)
    # "though" is RecWell's own typo for "through", on the Armory page.
    t = re.sub(r"\b(through|thru|though|to|-)\b", "-", t)
    t = re.sub(r"\b(and|&)\b", "+", t)
    t = re.sub(r"[^a-z+\-]+", " ", t).strip()
    words = [w for w in re.split(r"[\s]+", t) if w]
    if not words:
        return None

    # A range: two day words with a '-' between them.
    if "-" in words:
        i = words.index("-")
        a = _DAY_WORDS.get(words[i - 1]) if i > 0 else None
        b = _DAY_WORDS.get(words[i + 1]) if i + 1 < len(words) else None
        if not a or not b:
            return None
        ia, ib = DAYS.index(a), DAYS.index(b)
        return DAYS[ia:ib + 1] if ia <= ib else DAYS[ia:] + DAYS[:ib + 1]

    named = [_DAY_WORDS[w] for w in words if w in _DAY_WORDS]
    extra = [w for w in words if w not in _DAY_WORDS and w != "+"]
    if not named or extra:
        return None
    return named


def rows_of(table):
    out = []
    for tr in re.findall(r"<tr.*?</tr>", table, re.S):
        cells = [re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<t[hd].*?</t[hd]>", tr, re.S)]
        out.append([c for c in cells if c])
    return [r for r in out if r]


def empty_week():
    return {d: [] for d in DAYS}


def as_ranges(one):
    """span() returns a single [open, close]; the file format is a LIST of
    them, because a building can shut for the afternoon and reopen. Closed is
    an empty list, which is a positive claim, not a missing one."""
    return [one] if one else []


# ── 1. the libraries ──────────────────────────────────────────────────────────

def libcal(skipped):
    raw = fetch(LIBCAL % WEEKS)
    if not raw:
        return {}
    grid = json.loads(raw)
    out = {}
    for loc in grid.get("locations", []):
        pair = LIBCAL_BUILDINGS.get(loc.get("lid"))
        if not pair:
            continue                 # a tenant library, or not a building
        name, code = pair
        dates = {}
        for week in loc.get("weeks", []):
            for _weekday, day in week.items():
                iso = day.get("date")
                times = day.get("times") or {}
                if not iso:
                    continue
                status = times.get("status")
                if status == "closed":
                    dates[iso] = []
                    continue
                if status == "24hours":
                    # A round-the-clock day carries no `hours` array at all.
                    # McKeldin runs 35 of the next 70 days this way, so reading
                    # the missing array as "unparseable" threw away half its
                    # calendar and left the main library reading "hours
                    # unknown" on the nights it is most useful.
                    dates[iso] = [[0.0, 24.0]]
                    continue
                ranges = []
                bad = False
                for h in times.get("hours") or []:
                    # The feed writes a 24-hour day as from 12am to 12am.
                    s = span(f"{h.get('from')} to {h.get('to')}")
                    if s is None:
                        bad = True
                        break
                    if s:
                        ranges.append(s)
                if bad or not ranges:
                    # Some other status with nothing readable in it — LibCal
                    # also serves a free-text day ("by appointment"), which is
                    # not an opening time and must not be turned into one.
                    skipped.append(f"{name} {iso}: status={status!r} "
                                   f"{str(times.get('rendered', ''))[:40]!r}")
                    continue
                dates[iso] = ranges          # already a LIST of ranges; as_ranges() is for ONE
        if not dates:
            continue
        days = sorted(dates)
        out[name] = {
            "source": LIBCAL_SOURCE,
            "sourceUrl": LIBCAL_URL,
            "code": code,
            "dates": dates,
            "valid": [days[0], days[-1]],
        }
    return out


# ── 2. Stamp ──────────────────────────────────────────────────────────────────

def stamp(skipped):
    raw = fetch(STAMP_URL)
    if not raw:
        return {}

    # Heading -> table, in document order. The first table is the building's
    # regular week; the ones under a named heading are dated exceptions.
    blocks = []
    heading = None
    for m in re.finditer(r"<h([2-4])[^>]*>(.*?)</h\1>|(<table.*?</table>)", raw, re.S):
        if m.group(2) is not None:
            heading = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
        else:
            blocks.append((heading, m.group(3)))
    if not blocks:
        return {}

    weekly, valid, dates = empty_week(), None, {}
    first_heading, first_table = blocks[0]

    # The heading states the validity: "Fall Semester 2026 HoursAugust 27
    # through December 20". Taken from the page rather than assumed from the
    # term, because the union opens before classes start and closes after.
    rng = re.search(r"([A-Z][a-z]+ \d{1,2})\s*(?:through|to|-|–)\s*([A-Z][a-z]+ \d{1,2})",
                    first_heading or "")
    if rng:
        a, b = (as_iso(rng.group(1), 2026), as_iso(rng.group(2), 2026))
        if a and b:
            valid = [a, b]

    for row in rows_of(first_table):
        if len(row) < 2 or row[0].lower() == "day":
            continue
        group, ranges = day_group(row[0]), span(row[1])
        if not group or ranges is None:
            skipped.append(f"Stamp weekly {row[0]!r} -> {row[1]!r}")
            continue
        for d in group:
            weekly[d] = as_ranges(ranges)

    # Dated exceptions. Only tables whose rows name a real date are read, which
    # is what keeps the dozen tenant tables ("Stamp Centers", "Student
    # Involvement Suite") out: those are weekly, and they are not the building.
    for heading, table in blocks[1:]:
        for row in rows_of(table):
            if len(row) < 2:
                continue
            for iso in dates_in(row[0]):
                ranges = span(row[1])
                if ranges is None:
                    # "TBD (Based on home football start time.)" and friends.
                    # A guess here is a locked door someone walked to.
                    skipped.append(f"Stamp {heading} {row[0]!r} -> {row[1]!r}")
                    continue
                dates[iso] = as_ranges(ranges)

    if not any(weekly.values()):
        return {}
    entry = {
        "source": STAMP_SOURCE,
        "sourceUrl": STAMP_URL,
        "weekly": weekly,
        "valid": valid or TERM_RANGE,
    }
    if dates:
        entry["dates"] = dates
    else:
        # Without the exception tables the weekly pattern would claim the union
        # keeps ordinary hours through Thanksgiving, so fall back to the
        # campus-closure list rather than to the pattern.
        entry["followsCampusClosures"] = True
    return {STAMP_BUILDING: entry}


_MONTHS = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], 1)}


def as_iso(text, year):
    m = re.search(r"([A-Za-z]+)\s+(\d{1,2})", text or "")
    if not m or m.group(1).lower() not in _MONTHS:
        return None
    return f"{year:04d}-{_MONTHS[m.group(1).lower()]:02d}-{int(m.group(2)):02d}"


def dates_in(text):
    """Every date a Stamp row's first cell names.

    Handles "Monday, September 7", "Friday, December 25 - Sunday, January 3"
    and "October 10-October 11". The WEEKDAY WORD IS IGNORED: the page prints
    "Sunday, November 30" and November 30 2026 is a Monday, so trusting the
    word would shift a closure onto the wrong day. The date is the data.

    A range that runs backwards through the calendar has crossed into January,
    which is how the winter-break row is read.
    """
    t = re.sub(r"\s+", " ", (text or "").replace("–", "-").replace("—", "-"))
    found = re.findall(r"([A-Za-z]+)\s+(\d{1,2})", t)
    stamps = [(mo.lower(), int(d)) for mo, d in found if mo.lower() in _MONTHS]
    if not stamps:
        return []
    year = 2026
    parsed = []
    for mo, d in stamps:
        # December then January means the next year.
        if parsed and _MONTHS[mo] < _MONTHS[parsed[-1][0]]:
            year += 1
        parsed.append((mo, d, year))
    if len(parsed) == 1:
        mo, d, y = parsed[0]
        return [f"{y:04d}-{_MONTHS[mo]:02d}-{d:02d}"]
    # A range: walk it day by day.
    (mo1, d1, y1), (mo2, d2, y2) = parsed[0], parsed[-1]
    try:
        start = Date(y1, _MONTHS[mo1], d1)
        end = Date(y2, _MONTHS[mo2], d2)
    except ValueError:
        return []
    if end < start or (end - start).days > 40:
        return []
    out, cur = [], start
    while cur <= end:
        out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


# ── 3. RecWell ────────────────────────────────────────────────────────────────

def recwell(skipped):
    out = {}
    for url, (name, code, row_name) in RECWELL.items():
        raw = fetch(url)
        if not raw:
            continue
        # The term tabs are `data-title` attributes, not visible text, and they
        # carry a trailing space on some pages.
        panels = re.findall(r'<div data-title="([^"]*)">(.*?)(?=<div data-title="|\Z)', raw, re.S)
        panel = next((body for title, body in panels if title.strip() == RECWELL_TERM), None)
        if panel is None:
            skipped.append(f"{name}: no {RECWELL_TERM!r} tab (saw {[t.strip() for t, _ in panels]})")
            continue
        table = re.search(r"<table.*?</table>", panel, re.S)
        if not table:
            skipped.append(f"{name}: {RECWELL_TERM} tab has no table")
            continue
        rows = rows_of(table.group(0))
        if not rows:
            continue
        header, weekly, got = rows[0], empty_week(), False
        # Column 0 of the header is the word "Facility"; the rest are day groups.
        groups = [day_group(h) for h in header[1:]]
        for i, g in enumerate(groups):
            if g is None:
                skipped.append(f"{name}: unreadable day column {header[1 + i]!r}")
        for row in rows[1:]:
            if row[0].strip().lower() != row_name.lower():
                continue                       # a tenant: the pool, the cafe, the desk
            for i, cell in enumerate(row[1:]):
                if i >= len(groups) or groups[i] is None:
                    continue
                # Cells carry free-text caveats: "3pm to midnight (limited
                # availability beginning at 6pm when Intramural Sports begin)".
                # The parenthetical is advice about what is open inside, not a
                # second range, so the hours are read from the part before it.
                ranges = span(re.sub(r"\s*\(.*?\)\s*", " ", cell).strip())
                if ranges is None:
                    skipped.append(f"{name} {header[1 + i]!r} -> {cell[:48]!r}")
                    continue
                for d in groups[i]:
                    weekly[d] = as_ranges(ranges)
                got = True
        if not got:
            skipped.append(f"{name}: no row called {row_name!r} (saw {[r[0] for r in rows[1:]]})")
            continue
        out[name] = {
            "source": RECWELL_SOURCE,
            "sourceUrl": url,
            "code": code,
            "weekly": weekly,
            "valid": TERM_RANGE,
            # A term pattern, not dated hours. RecWell publishes dated
            # exceptions only on /facility-alerts, which on 2026-10-19 still
            # showed the week of 9-13 October — it is an occasional-notice
            # page, not a feed, so it cannot carry a weekly job. Without it the
            # pattern would claim the gym keeps ordinary hours on Thanksgiving.
            "followsCampusClosures": True,
        }
    return out


# ── 4. Dining halls ───────────────────────────────────────────────────────────

def merge_ranges(ranges):
    """[[7,10.5],[10.5,16],[16,21]] -> [[7,21]]. Meals that touch are one stretch
    of open doors, which is what the map is asking about."""
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def dining(skipped):
    """The three dining halls, DATED, from the sheet dining.umd.edu itself reads.

    The hours do not appear in the page's HTML: a script fetches them from a
    public Google Sheet a few seconds after load, which is why a first read of
    the page (and a plain scrape of it) shows every cell empty. The page names
    the sheet and the tab in its own code, so both are taken from there; the tab
    is then checked by its CONTENT (rows called "South Campus | Breakfast")
    rather than trusted by number.

    One column per calendar day, a year ahead, so this is dated hours like the
    libraries' — no weekly pattern to reason from and nothing to guess at breaks.
    """
    sheet, gid = DINING_SHEET_FALLBACK
    page = fetch(DINING_PAGE)
    if page:
        m = re.search(r"diningUrl\s*=\s*'https://docs\.google\.com/spreadsheets/d/([\w-]+)/gviz/tq\?gid=(\d+)'", page)
        if m:
            sheet, gid = m.group(1), m.group(2)
        else:
            skipped.append("dining page no longer names its sheet; using the last known one")
    raw = fetch(f"https://docs.google.com/spreadsheets/d/{sheet}/gviz/tq?gid={gid}&tqx=out:json")
    if not raw:
        return {}
    m = re.search(r"setResponse\((.*)\);?\s*$", raw, re.S)
    if not m:
        skipped.append("dining sheet: unrecognised response")
        return {}
    table = json.loads(m.group(1)).get("table", {})
    rows = table.get("rows", [])

    def text(c):
        return ((c or {}).get("f") or (c or {}).get("v") or "")

    if not rows:
        return {}
    header = [str(text(c)).strip() for c in rows[0]["c"]]
    isodates = {}
    for i, h in enumerate(header[1:], 1):
        mo = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", h)
        if mo:
            isodates[i] = f"{int(mo.group(3)):04d}-{int(mo.group(1)):02d}-{int(mo.group(2)):02d}"

    # meal rows per hall: {hall: [row, row, row]}
    halls = {}
    for r in rows[1:]:
        cells = r["c"]
        label = str(text(cells[0])).strip() if cells else ""
        hall = label.split("|")[0].strip()
        if hall in DINING_HALLS and "|" in label:
            halls.setdefault(hall, []).append(cells)
    if set(halls) != set(DINING_HALLS):
        skipped.append(f"dining sheet: expected halls {sorted(DINING_HALLS)}, found {sorted(halls)}")

    out = {}
    for hall, meal_rows in halls.items():
        dates = {}
        for i, iso in isodates.items():
            if iso < "2026-08-17":
                continue                     # the rest of the year behind us
            ranges, bad = [], False
            for cells in meal_rows:
                cell = str(text(cells[i]) if i < len(cells) else "").strip()
                if not cell:
                    bad = True               # a blank is not the same as Closed
                    break
                sp = span(cell)
                if sp is None:
                    bad = True               # "TBD" and friends: say nothing
                    break
                if sp:
                    ranges.append(sp)
            if bad:
                skipped.append(f"{DINING_HALLS[hall]} {iso}: blank or TBD")
                continue
            dates[iso] = merge_ranges(ranges)
        if not dates:
            continue
        keys = sorted(dates)
        out[DINING_HALLS[hall]] = {
            "source": DINING_SOURCE,
            "sourceUrl": DINING_PAGE,
            "dates": dates,
            "valid": [keys[0], keys[-1]],
        }
    return out


# ── 5. University Health Center ───────────────────────────────────────────────

# Closures the Health Center prints in its own holiday table, as dates. Labor
# Day and the Thanksgiving recess are named; the registrar's calendar gives the
# recess as Wednesday 25 to Sunday 29 November. Christmas to New Year's is
# outside this term. Fall Break is NOT in its table: HR lists 12 October as a
# university holiday, but the Health Center never says it closes, so that day
# is left unknown rather than assumed either way.
HEALTH_CLOSED = ["2026-09-07", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29"]


def health(skipped):
    raw = fetch(HEALTH_URL)
    if not raw:
        return {}
    tables = re.findall(r"<table.*?</table>", raw, re.S)
    # The first table is FALL/SPRING for the building; the later ones are the
    # pharmacy, the lab, summer and the holiday list, none of which are the
    # building's public hours.
    first = rows_of(tables[0]) if tables else []
    if not first or "FALL" not in first[0][0].upper():
        skipped.append("Health Center: first table is not FALL/SPRING any more")
        return {}
    weekly = empty_week()
    for row in first[1:]:
        if len(row) < 2:
            continue
        group = day_group(row[0].rstrip(": "))
        # "8:00am - 5:00pm, plus limited evening services from 5:00 - 7:00pm by
        # appointment only." The evening sessions are by appointment, not
        # public hours, so only the range before the comma is read.
        cell = re.split(r",\s*plus\b", row[1], maxsplit=1)[0]
        ranges = span(cell)
        if group is None or ranges is None:
            skipped.append(f"Health Center {row[0]!r} -> {row[1][:48]!r}")
            continue
        for d in group:
            # A later row for the same weekday would overwrite an earlier one,
            # and the Monday/Tuesday/Thursday row repeats Monday-Friday.
            weekly[d] = as_ranges(ranges)
    if not any(weekly.values()):
        return {}
    return {HEALTH_BUILDING: {
        "source": HEALTH_SOURCE,
        "sourceUrl": HEALTH_URL,
        "weekly": weekly,
        "valid": ["2026-08-31", "2026-12-21"],
        "closedDates": HEALTH_CLOSED,
        "unknownDuring": [["2026-10-12", "2026-10-12"]],
    }}


# ── Spring 2027, layered on the Fall entries as dated periods ─────────────────

_RANGE_ROW = re.compile(r"^([A-Za-z]+) (\d{1,2})\s+to\s+(?:([A-Za-z]+) )?(\d{1,2})$")


def _cell_ranges(cell):
    """'3pm to 5:30pm and 9pm to 11pm' -> [[15, 17.5], [21, 23]]; one range or Closed as span() reads it;
    None when any part cannot be read."""
    text = re.sub(r"\s*\(.*?\)\s*", " ", cell).strip()
    parts = [t.strip() for t in re.split(r"\s+and\s+", text)]
    got = [span(t) for t in parts]
    if any(g is None for g in got):
        return None
    return [g for g in got if g]


def recwell_spring(skipped):
    """RecWell's Spring Semester tab for Eppley, Ritchie and the Armory, as periods per building. Eppley
    and Ritchie have one row per facility that holds all term; the Armory has one row per DATE RANGE, and
    the gap between its ranges stays unknown."""
    out = {}
    for url, (name, code, row_name) in RECWELL.items():
        raw = fetch(url)
        panels = re.findall(r'<div data-title="([^"]*)">(.*?)(?=<div data-title="|\Z)', raw or "", re.S)
        panel = next((body for title, body in panels if title.strip() == SPRING_TAB), None)
        table = re.search(r"<table.*?</table>", panel or "", re.S)
        rows = rows_of(table.group(0)) if table else []
        if len(rows) < 2:
            skipped.append(f"{name}: no {SPRING_TAB!r} table")
            continue
        header = rows[0]
        dated = any(_RANGE_ROW.match(r[0]) for r in rows[1:])
        periods = []
        if dated:
            groups = [day_group(h) for h in (header if len(header) == len(rows[1]) - 1 else header[1:])]
            for row in rows[1:]:
                m = _RANGE_ROW.match(row[0].strip())
                if not m:
                    continue
                start = as_iso(f"{m.group(1)} {m.group(2)}", 2027)
                end = as_iso(f"{m.group(3) or m.group(1)} {m.group(4)}", 2027)
                weekly, ok = empty_week(), True
                for i, cell in enumerate(row[1:]):
                    rs = _cell_ranges(cell)
                    if i >= len(groups) or groups[i] is None or rs is None:
                        skipped.append(f"{name} {row[0]!r} -> {cell[:34]!r}")
                        ok = False
                        continue
                    for d in groups[i]:
                        weekly[d] = rs
                if start and end and ok:
                    periods.append({"start": start, "end": end, "weekly": weekly})
        else:
            groups = [day_group(h) for h in header[1:]]
            weekly, got = empty_week(), False
            for row in rows[1:]:
                if row[0].strip().lower() != row_name.lower():
                    continue
                for i, cell in enumerate(row[1:]):
                    rs = _cell_ranges(cell)
                    if i < len(groups) and groups[i] is not None and rs is not None:
                        for d in groups[i]:
                            weekly[d] = rs
                        got = True
                    else:
                        skipped.append(f"{name} spring {header[1 + i] if i + 1 < len(header) else i}: {cell[:34]!r}")
            if got:
                periods.append({"start": SPRING[0], "end": SPRING_FINALS_END, "weekly": weekly})
        if periods:
            out[name] = {"periods": periods, "unknownDuring": [list(SPRING_BREAK)]}
    return out


def add_spring(buildings, skipped, own):
    """Spring 2027 on top of the Fall entries. Each source is only added where it says what it says: a
    published Spring table, or a statement that covers both terms. Anything else stays unknown."""
    # The campus-wide rule, with the SPRING class windows from rooms.spring2027.json. "During the academic
    # year" covers Spring but not the weeks between terms (those are past the Fall `valid` end, so unknown),
    # and Spring Break's open weekdays are left unknown; the holiday closures already shut these buildings.
    spring_rule = umpd_rule(own, skipped, ROOMS_SPRING, CLASS_SPRING, quiet=True)
    for name, e in spring_rule.items():
        period = {"start": SPRING[0], "end": SPRING_FINALS_END, "weekly": e["weekly"]}
        entry = buildings.get(name)
        if entry is None:
            entry = buildings[name] = {**e, "valid": [SPRING[0], SPRING[0]], "weekly": empty_week()}
        elif not entry.get("generalRule"):
            continue                    # it has a source of its own; the rule is only a fallback
        entry.setdefault("periods", []).append(period)
        entry["unknownDuring"] = (entry.get("unknownDuring") or []) + [list(SPRING_BREAK)]
    if not spring_rule:
        skipped.append("campus rule: no Spring rooms/class files yet, so Spring is unknown for rule buildings")

    for name, extra in recwell_spring(skipped).items():
        entry = buildings.get(name)
        if entry is None:
            continue
        entry.setdefault("periods", []).extend(extra["periods"])
        entry["unknownDuring"] = (entry.get("unknownDuring") or []) + extra["unknownDuring"]

    # The Health Center's first table is headed FALL/SPRING: one pattern for both terms. Its own holiday table
    # does not list Dec 25 - Jan 1, MLK Day or the Spring Break holidays, so those stay unknown, not closed.
    hc = buildings.get(HEALTH_BUILDING)
    if hc:
        hc["valid"] = [hc["valid"][0], SPRING_FINALS_END]
        hc["unknownDuring"] = (hc.get("unknownDuring") or []) + [
            list(BETWEEN), ["2027-01-18", "2027-01-18"], ["2027-03-15", "2027-03-17"]]

    # The pool: RecWell's Winter Session tab says "Closed for the season" and the Spring tab says
    # "Season Opening April 25" with 11am to 6pm every day. Two published statements bound the closure.
    pool_entry = buildings.get(POOL_BUILDING)
    if pool_entry:
        spring_week = {d: [[11.0, 18.0]] for d in DAYS}
        pool_entry.setdefault("periods", []).extend([
            {"start": "2026-12-12", "end": "2027-04-24", "weekly": empty_week()},
            {"start": "2027-04-25", "end": SPRING[1], "weekly": spring_week},
        ])
        pool_entry["valid"] = [pool_entry["valid"][0], SPRING[1]]


# ── 6. The outdoor pool ───────────────────────────────────────────────────────

def pool(skipped):
    """Rows are DATE RANGES, not weekday groups, so it becomes `periods`."""
    raw = fetch(POOL_URL)
    if not raw:
        return {}
    panels = re.findall(r'<div data-title="([^"]*)">(.*?)(?=<div data-title="|\Z)', raw, re.S)
    panel = next((body for title, body in panels if title.strip() == RECWELL_TERM), None)
    table = re.search(r"<table.*?</table>", panel or "", re.S)
    if not table:
        skipped.append("Aquatic Center: no Fall Semester table")
        return {}
    rows = rows_of(table.group(0))
    header, periods = rows[0], []
    groups = [day_group(h) for h in header[1:]]
    for row in rows[1:]:
        m = re.fullmatch(r"([A-Za-z]+ \d{1,2})\s+to\s+([A-Za-z]+ \d{1,2})", row[0])
        start, end = (as_iso(m.group(1), 2026), as_iso(m.group(2), 2026)) if m else (None, None)
        if not (start and end):
            skipped.append(f"Aquatic Center date range {row[0]!r}")
            continue
        weekly = empty_week()
        for i, cell in enumerate(row[1:]):
            ranges = span(cell)
            if i >= len(groups) or groups[i] is None or ranges is None:
                skipped.append(f"Aquatic Center {row[0]!r} -> {cell[:30]!r}")
                continue
            for d in groups[i]:
                weekly[d] = as_ranges(ranges)
        periods.append({"start": start, "end": end, "weekly": weekly})
    if not periods:
        return {}
    return {POOL_BUILDING: {
        "source": RECWELL_SOURCE,
        "sourceUrl": POOL_URL,
        "periods": periods,
        "weekly": empty_week(),
        "valid": [periods[0]["start"], periods[-1]["end"]],
        "noExtension": True,
    }}


# ── 7. The campus-wide rule, for the academic buildings ───────────────────────

# Class buildings the directory does not list but that are plainly academic:
# the Computer Science Instructional Center opened after the directory was
# printed. Anything added here needs a reason, because the rule is "academic and
# administrative" and a wrong inclusion shows a building open to the public that
# is not.
ACADEMIC_NOT_IN_DIRECTORY = {"Computer Science Instructional Center"}

# In the directory's "University Buildings" but not academic or administrative in
# the sense the rule means, so they keep the class-timetable fallback instead.
NOT_GENERAL_ACADEMIC = {
    "Cambridge Community Center": "a housing community centre, open to residents",
    "Leonardtown Community Center": "a housing community centre, open to residents",
    "Preinkert Field House": "an athletics building",
    "Avrum Gudelsky Veterinary Center": "a clinical veterinary facility with its own hours",
}


# Buildings that publish their OWN door hours, found by searching each college's
# site. They replace the general rule where they say more than it does, and the
# fact that they disagree with it (Kim and Clark close at 8pm, not 9pm; Iribe at
# 10pm) is the reason the rule can only ever be a default.
#
# Both engineering pages were read directly, not taken from a search summary.
# Clark Hall has a conflict: its policy page says 6:30am, and a newer reservation
# form is reported (not verified: it returns 403 to a script) to say 8:00am.
PUBLISHED_DOORS = {
    "Jeong H. Kim Engineering Building": {
        "open": 6.5, "close": 20.0,
        "url": "https://clarknet.eng.umd.edu/reservation-policies",
        "text": "Kim Building exterior doors are open from 6:30am-8:00pm, Monday through Friday",
        "source": "College of Engineering building policy",
    },
    "A James Clark Hall": {
        "open": 6.5, "close": 20.0,
        "url": "https://clarknet.eng.umd.edu/policies-clark-hall-reservable-spaces",
        "text": "Clark Hall exterior doors are open from 6:30am-8:00pm, Monday through Friday",
        "source": "College of Engineering building policy",
    },
    # The Brin Mathematics Research Center's visitor page gives its address as
    # "4146 CSIC Bldg. #406" -- the Computer Science Instructional Center -- and
    # says "The building is unrestricted from 7:30AM to 10:30PM Monday through
    # Friday during the fall and spring semesters" (5:30pm in summer). A statement
    # about the whole building, by a tenant that lives in it.
    "Computer Science Instructional Center": {
        "open": 7.5, "close": 22.5,
        "url": "https://brinmrc.umd.edu/information-for-visitors/",
        "text": "The building is unrestricted from 7:30AM to 10:30PM Monday through Friday during the fall and spring semesters",
        "source": "Brin Mathematics Research Center visitor information (CSIC)",
    },
    # The English Department's page for Ulrich Recital Hall: "The main doors to
    # Tawes are open between 7:00 a.m. and 9:00 p.m., Monday through Friday." It
    # agrees with the general rule exactly; it is carried as published because a
    # building-specific statement is a different kind of evidence from a default,
    # even when the numbers coincide. A department page, so it may lag the policy.
    "Tawes Fine Arts Bldg.": {
        "open": 7.0, "close": 21.0,
        "url": "https://intranet.english.umd.edu/spaces/ulrich",
        "text": "The main doors to Tawes are open between 7:00 a.m. and 9:00 p.m., Monday through Friday",
        "source": "English Department building information (Tawes)",
    },
}
# Only a closing time is published; the opening comes from the general rule.
PUBLISHED_CLOSING = {
    "Brendan Iribe Center": {
        "close": 22.0,
        "url": "https://www.cs.umd.edu/meeting-event-request",
        "text": "the Iribe Center closes at 10:00 p.m.",
    },
}


def umpd_rule(existing, skipped, rooms_file=None, class_file=None, quiet=False):
    """Mon-Fri 7am-9pm, plus the hours classes are scheduled, for each academic
    building that has no hours of its own.

    Which buildings is decided by the university's own directory, not by name:
    its printed section for a building is "University Buildings" (academic,
    administrative, research, service), "Key Places of Interest" (libraries, the
    stadium, the health center — all of which keep their own hours) or "Campus
    Housing". Eight residence halls host classes and would otherwise have been
    shown open to the public at 7am; they are the reason this reads the
    directory at all.

    The class windows are exact, from rooms.json (a 9:30 class is 9.5, not the
    whole of hour 9), because the rule says the doors unlock for "the scheduled
    period", not for the clock hour it touches.
    """
    rooms_file, class_file = rooms_file or ROOMS_FILE, class_file or CLASS_FILE
    if not (DIRECTORY_FILE.exists() and rooms_file.exists() and class_file.exists()):
        skipped.append(f"campus rule: needs data/umd/{{directory,{rooms_file.name},{class_file.name}}}")
        return {}
    directory = json.loads(DIRECTORY_FILE.read_text())["buildings"]
    rooms = json.loads(rooms_file.read_text())["buildings"]
    classes = json.loads(class_file.read_text())["buildings"]

    out, why = {}, {"housing": [], "places": [], "unlisted": [], "excluded": [], "has own hours": []}
    for name, v in sorted(classes.items()):
        section = (directory.get(v.get("number")) or {}).get("section")
        if name in existing:
            why["has own hours"].append(name)
            continue
        if name in NOT_GENERAL_ACADEMIC:
            why["excluded"].append(f"{name} ({NOT_GENERAL_ACADEMIC[name]})")
            continue
        if section == "housing":
            why["housing"].append(name)
            continue
        if section == "places":
            why["places"].append(name)
            continue
        if section is None and name not in ACADEMIC_NOT_IN_DIRECTORY:
            why["unlisted"].append(name)
            continue

        weekly = empty_week()
        for d in DAYS:
            spans = [[a, b] for r in (rooms.get(name, {}).get("rooms") or {}).values()
                     for a, b in (r.get("busy") or {}).get(d, [])]
            base = [[7.0, 21.0]] if d in DAYS[:5] else []
            if name in PUBLISHED_DOORS and d in DAYS[:5]:
                base = [[PUBLISHED_DOORS[name]["open"], PUBLISHED_DOORS[name]["close"]]]
            elif name in PUBLISHED_CLOSING and d in DAYS[:5]:
                base = [[7.0, PUBLISHED_CLOSING[name]["close"]]]
            weekly[d] = merge_ranges(base + spans)
        entry = {
            "source": UMPD_SOURCE,
            "sourceUrl": UMPD_URL,
            "code": v.get("code"),
            "weekly": weekly,
            "valid": ["2026-08-31", "2026-12-21"],
            "followsCampusClosures": True,
            "generalRule": True,
            "weeklyNote": "7am-9pm on weekdays plus the hours classes are scheduled; "
                          "closed weekends and university holidays unless something is scheduled",
        }
        if name in PUBLISHED_DOORS:
            # A schedule the building's own college publishes, in full: no longer
            # a general rule, so it is no longer marked as one.
            d_ = PUBLISHED_DOORS[name]
            entry.update({
                "source": d_["source"],
                "sourceUrl": d_["url"], "generalRule": False,
                "weeklyNote": f'"{d_["text"]}"; weekends by arrangement, plus the hours classes are scheduled',
            })
        elif name in PUBLISHED_CLOSING:
            c_ = PUBLISHED_CLOSING[name]
            entry["source"] = UMPD_SOURCE + " (closing time from the Computer Science department)"
            entry["weeklyNote"] = f'7am to {c_["text"].split("closes at ")[-1].rstrip(".")} on weekdays: opening from the general rule, closing published by CS'
            entry["closingSourceUrl"] = c_["url"]
        out[name] = entry
    for reason, names in why.items():
        if names and not quiet:
            skipped.append(f"campus rule not applied [{reason}]: {', '.join(names)}")
    return out



# ── 8. SECU Stadium: games, not hours ─────────────────────────────────────────

def ics_events(text):
    """Minimal iCalendar reader: [{start, end, location, summary}] with raw values.
    Folded lines (a continuation starts with a space or tab) are joined first."""
    text = re.sub(r"\r?\n[ \t]", "", text)
    out = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        def field(name):
            m = re.search(rf"^{name}[^:\n]*:(.*)$", block, re.M)
            return (m.group(1).strip() if m else "").replace("\\,", ",").replace("\\n", " ")
        out.append({"start": field("DTSTART"), "end": field("DTEND"),
                    "location": field("LOCATION"), "summary": field("SUMMARY")})
    return out


# Venues the athletics feeds name EXPLICITLY, by the pattern each one is spelled
# with there -> the building the map uses. Only an explicit location counts: many
# basketball and softball games list just "College Park, MD", and which building
# that is would be a guess, so those are left out rather than assigned.
ATHLETICS_VENUES = [
    (r"SECU Stadium", "SECU Stadium"),
    (r"XFINITY Center|Schanwald Pavilion", "XFINITY Center"),   # the pavilion is inside it
    (r"Turtle.{0,3} Smith Stadium", 'Bob "Turtle" Smith Stadium'),
    (r"Field Hockey & Lacrosse Complex", "Field Hockey & Lacrosse Complex"),
    (r"Ludwig Field", "Kehoe Track at Ludwig Field"),
]
ATHLETICS_ALL = "https://umterps.com/calendar.ashx/calendar.ics"


def athletics_venues(skipped):
    """Games at each athletic venue, from the athletics calendar feeds.

    Three honest limits, each of which shapes what the map is allowed to say:

      * The feed's end time is a placeholder (typically kickoff + 3h), not an end
        anyone announced. It is used as published and not stretched.
      * Some games are listed by DATE only, with no start time yet. Those days are
        "a game is scheduled, time not announced" -- never an open window.
      * The schedule lists games and nothing else. A venue may host other events,
        so a day with no game is "probably closed", not "closed".

    The all-sports feed and the per-sport feeds cover DIFFERENT windows (112 events
    in the per-sport feeds are absent from the all-sports one, and 107 the other
    way), so both are read and de-duplicated.
    """
    from zoneinfo import ZoneInfo
    local = ZoneInfo("America/New_York")
    feeds = [ATHLETICS_ALL] + [ATHLETICS_ICS % n for n in ATHLETICS_SPORT_IDS]
    per = {}                                   # building -> {dates, events, tba}
    seen = set()
    for url in feeds:
        raw = fetch(url)
        if not raw:
            skipped.append(f"athletics feed unreachable: {url.rsplit('/', 1)[-1]}")
            continue
        for ev in ics_events(raw):
            building = next((b for pat, b in ATHLETICS_VENUES if re.search(pat, ev["location"], re.I)), None)
            if not building:
                continue
            title = re.sub(r"^\[[A-Z]\]\s*", "", ev["summary"]).strip()
            key = (ev["start"], title)
            if key in seen:
                continue
            seen.add(key)
            slot = per.setdefault(building, {"dates": {}, "events": {}, "tba": []})
            if re.fullmatch(r"\d{8}", ev["start"]):
                iso = f"{ev['start'][:4]}-{ev['start'][4:6]}-{ev['start'][6:]}"
                if iso >= "2026-08-31":
                    slot["tba"].append(iso)
                    slot["events"].setdefault(iso, []).append(f"{title} · start time not announced yet")
                continue
            try:
                a = datetime.strptime(ev["start"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(local)
                b = datetime.strptime(ev["end"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(local)
            except ValueError:
                skipped.append(f"athletics event {ev['start']!r} {title[:40]!r}")
                continue
            iso = a.date().isoformat()
            if iso < "2026-08-31":
                continue
            start, end = a.hour + a.minute / 60, b.hour + b.minute / 60
            if end <= start:
                end += 24
            slot["dates"].setdefault(iso, []).append([start, end])
            clock12 = a.strftime("%-I:%M%p").lower().replace(":00", "")
            slot["events"].setdefault(iso, []).append(f"{title} · {clock12}")

    out = {}
    for building, slot in per.items():
        if not (slot["dates"] or slot["tba"]):
            continue
        dates = {d: merge_ranges(r) for d, r in slot["dates"].items()}
        last = max(list(dates) + slot["tba"])
        out[building] = {
            "source": STADIUM_SOURCE,
            "sourceUrl": STADIUM_SCHEDULE_URL,
            "eventVenue": True,
            "weekly": empty_week(),
            "dates": dates,
            "events": {d: " ; ".join(t) for d, t in slot["events"].items()},
            "unknownDuring": [[d, d] for d in sorted(set(slot["tba"]) - set(dates))],
            "valid": ["2026-08-31", last],
            "noExtension": True,
        }
    return out


def hours_text(weekly):
    """{'monday': [[12, 18]], ...} -> 'noon-6pm Mon-Fri'. Only the shapes these
    pages actually use; anything stranger returns None rather than a guess."""
    def f(h):
        hh = int(h) % 24
        label = "noon" if hh == 12 and h == 12 else "midnight" if h in (0, 24) else \
            f"{(hh % 12) or 12}{'pm' if hh >= 12 else 'am'}"
        return label
    open_days = [d for d in DAYS if weekly.get(d)]
    if open_days == DAYS[:5] and len({json.dumps(weekly[d]) for d in open_days}) == 1:
        a, b = weekly[open_days[0]][0]
        return f"{f(a)}-{f(b)} Mon-Fri"
    return None


def cole_tenants(skipped):
    """What inside Cole publishes hours. The building itself does not, and cannot:
    the university describes a mixed-use building (Maryland Football's performance
    center with an indoor field, a sports medicine centre with a public
    orthopedics clinic, an innovation academy, the Driskell Center, the RecWell
    Bike Shop) with separate entrances. A tenant's hours are not the building's,
    so these are shown as what is INSIDE, never as the building being open.
    """
    tenants = []

    raw = fetch(BIKE_SHOP_URL)
    if raw:
        panels = re.findall(r'<div data-title="([^"]*)">(.*?)(?=<div data-title="|\Z)', raw, re.S)
        panel = next((body for title, body in panels if title.strip() == RECWELL_TERM), None)
        table = re.search(r"<table.*?</table>", panel or "", re.S)
        weekly = empty_week()
        if table:
            rows = rows_of(table.group(0))
            groups = [day_group(h) for h in rows[0][1:]] if rows else []
            for row in rows[1:]:
                if row[0].strip().lower() != "bike shop":
                    continue
                for i, cell in enumerate(row[1:]):
                    ranges = span(cell)
                    if i < len(groups) and groups[i] and ranges is not None:
                        for d in groups[i]:
                            weekly[d] = as_ranges(ranges)
        # The Spring Semester tab, read the same way, becomes a dated period over the Fall pattern.
        spring_panel = next((body for title, body in panels if title.strip() == SPRING_TAB), None)
        spring_table = re.search(r"<table.*?</table>", spring_panel or "", re.S)
        spring_week = empty_week()
        if spring_table:
            srows = rows_of(spring_table.group(0))
            sgroups = [day_group(h) for h in srows[0][1:]] if srows else []
            for row in srows[1:]:
                if row[0].strip().lower() != "bike shop":
                    continue
                for i, cell in enumerate(row[1:]):
                    ranges = _cell_ranges(cell)
                    if i < len(sgroups) and sgroups[i] and ranges is not None:
                        for d in sgroups[i]:
                            spring_week[d] = ranges
        if any(weekly.values()):
            shop = {
                "name": "RecWell Bike Shop", "where": "Room 0249",
                "weekly": weekly, "hoursText": hours_text(weekly),
                "valid": [TERM_RANGE[0], TERM_RANGE[1]], "followsCampusClosures": True,
                "caveat": "Hours change during finals and breaks.",
                "sourceUrl": BIKE_SHOP_URL,
            }
            if any(spring_week.values()):
                shop["periods"] = [{"start": SPRING[0], "end": SPRING_FINALS_END, "weekly": spring_week}]
                shop["unknownDuring"] = [list(SPRING_BREAK)]
            tenants.append(shop)
        else:
            skipped.append("Cole: no Bike Shop hours found in the Fall Semester tab")

    raw = fetch(DRISKELL_URL)
    if raw:
        text = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", "", raw, flags=re.S))))
        m = re.search(r"open during exhibitions only\s+(\d{1,2}(?::\d{2})? ?[ap]\.m\.)\s*[-–]\s*(\d{1,2}(?::\d{2})? ?[ap]\.m\.)\s+Monday\s*[-–]\s*Friday", text)
        gallery = span(f"{m.group(1)} to {m.group(2)}") if m else None
        if gallery:
            weekly = empty_week()
            for d in DAYS[:5]:
                weekly[d] = [gallery]
            tenants.append({
                "name": "Driskell Center gallery", "where": "Cole, triple doors under the Driskell sign",
                "weekly": weekly, "hoursText": hours_text(weekly),
                "valid": [TERM_RANGE[0], SPRING_FINALS_END],
                # Not "the academic year" between the two terms, and Spring Break is a break.
                "unknownDuring": [list(BETWEEN), list(SPRING_BREAK)],
                # "closed during university-observed holidays and breaks"
                "closedDates": sorted(set(CAMPUS_CLOSED + CLASSES_OUT + ["2026-11-25"])),
                "caveat": "Open during exhibitions only.",
                "sourceUrl": DRISKELL_URL,
            })
        else:
            skipped.append("Cole: Driskell gallery hours not found on the visit page")
    return tenants


def event_venues(skipped):
    out = {COLE_BUILDING: {
        "source": "University of Maryland campus directory",
        "eventVenue": True, "noStandingHours": True,
        "headline": "No hours for the building as a whole",
        "note": "Several separate programs share this building, and none of them "
                "publishes hours for the building itself.",
    }}
    tenants = cole_tenants(skipped)
    if tenants:
        out[COLE_BUILDING]["tenants"] = tenants
    return out


# ── 9. What is INSIDE each building ───────────────────────────────────────────
# A cafe, a branch library or a pool inside a building publishes its own hours,
# and a tenant's hours are not the building's. They are written to their own file
# and shown in the panel as "Inside this building", never merged into the
# building's open/closed state. The file is loaded after the map is up, so it
# costs nothing on first paint.

# The dining page's own venue lists say which building each venue is in, using
# its own wording ("community"). This maps that wording to the name the map uses.
TENANT_BUILDING = {
    "Clarice Smith Performing Arts Center": "Clarice Smith Performing Arts Center",
    "Brendan Iribe Center for Computer Science and Engineering": "Brendan Iribe Center",
    "Stamp Student Union": "Stamp Student Union",
    "Tawes Hall": "Tawes Fine Arts Bldg.",
    "E.A. Fernandez IDEA Factory": "E.A. Fernandez IDEA Factory",
    "Kirwan Hall": "William E. Kirwan Hall",
    "Edward St. John Learning & Teaching Center": "Edward St. John Learning and Teaching Center",
    "McKeldin Library": "McKeldin Library",
    "Physical Science Complex": "Physical Sciences Complex",
    "Van Munching Hall": "Van Munching Hall",
    "H. J. Patterson Hall": "H.J. Patterson Hall",
    "Eppley Recreation Center": "Eppely Recreation Center",
}
# Each sheet tab's own venue array on the page, and which building a tab implies
# when its venues name a spot INSIDE one building ("Food Court", "Baltimore Room").
TENANT_TABS = {"cafesVenues": ("cafesUrl", None), "shopsVenues": ("shopsUrl", None),
               "stampVenues": ("stampUrl", "Stamp Student Union"),
               "kirwanVenues": ("kirwanUrl", "William E. Kirwan Hall")}

# Branch libraries inside other buildings. LibCal publishes each as its own
# location with DATED hours; the building they sit in is stated by the
# Libraries' own location pages.
LIBCAL_TENANTS = {
    17168: ("William E. Kirwan Hall", "STEM Library"),
    17166: ("Parren J. Mitchell Art-Sociology Bldg.", "Art Library"),
    18760: ("Architecture Bldg.", "Architecture Library"),
    17167: ("Clarice Smith Performing Arts Center", "Michelle Smith Performing Arts Library"),
}


def read_sheet(sheet, gid):
    raw = fetch(f"https://docs.google.com/spreadsheets/d/{sheet}/gviz/tq?gid={gid}&tqx=out:json")
    if not raw:
        return None, []
    m = re.search(r"setResponse\((.*)\);?\s*$", raw, re.S)
    if not m:
        return None, []
    rows = json.loads(m.group(1)).get("table", {}).get("rows", [])
    if not rows:
        return None, []
    cell = lambda c: str(((c or {}).get("f") or (c or {}).get("v") or "")).strip()
    header = [cell(c) for c in rows[0]["c"]]
    iso = {}
    for i, h in enumerate(header[1:], 1):
        mo = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", h)
        if mo:
            iso[i] = f"{int(mo.group(3)):04d}-{int(mo.group(1)):02d}-{int(mo.group(2)):02d}"
    body = [(cell(r["c"][0]), [cell(c) for c in r["c"]]) for r in rows[1:] if r.get("c")]
    return iso, body


def tenants(skipped):
    out = {}

    def add(building, tenant):
        lst = out.setdefault(building, [])
        if not any(t["name"] == tenant["name"] for t in lst):
            lst.append(tenant)

    # -- food, from the dining sheet the page itself reads --
    page = fetch(DINING_PAGE)
    if page:
        sheet = re.search(r"spreadsheets/d/([\w-]+)/gviz", page)
        urls = dict(re.findall(r"const (\w+Url)\s*=\s*'[^']*gid=(\d+)'", page))
        arrays = dict(re.findall(r"const (\w+Venues)\s*=\s*(\[.*?\]);", page, re.S))
        if sheet:
            for array, (url_var, fixed) in TENANT_TABS.items():
                gid, venues = urls.get(url_var), arrays.get(array)
                if not (gid and venues):
                    skipped.append(f"tenants: dining page no longer defines {array}/{url_var}")
                    continue
                iso, rows = read_sheet(sheet.group(1), gid)
                if not iso:
                    continue
                # The sheet writes Rudy’s and Sneaker’s with a curly apostrophe and the
                # page's script with a straight one; matching on the raw strings lost both.
                squash = lambda t: t.replace("\u2019", "'").replace("\u2018", "'").strip()
                by_label = {squash(label): cells for label, cells in rows}
                for m in re.finditer(r"name:\s*(['\"])(.*?)\1,\s*community:\s*(['\"])(.*?)\3", venues):
                    name, where = m.group(2), m.group(4)
                    building = fixed or TENANT_BUILDING.get(where)
                    if not building:
                        continue            # a venue in a residential community, or off the map
                    cells = by_label.get(squash(name))
                    if not cells:
                        skipped.append(f"tenants: {name!r} has no row in its sheet tab")
                        continue
                    dates = {}
                    for i, d in iso.items():
                        if d < "2026-08-31" or i >= len(cells) or not cells[i]:
                            continue
                        sp = span(cells[i])
                        if sp is None:
                            continue        # TBD
                        dates[d] = as_ranges(sp)
                    if dates:
                        ks = sorted(dates)
                        add(building, {"name": name, "kind": "food", "where": where if fixed else None,
                                       "dates": dates, "valid": [ks[0], ks[-1]], "sourceUrl": DINING_PAGE})

    # -- branch libraries, from LibCal --
    raw = fetch(LIBCAL % WEEKS)
    if raw:
        for loc in json.loads(raw).get("locations", []):
            pair = LIBCAL_TENANTS.get(loc.get("lid"))
            if not pair:
                continue
            dates = {}
            for week in loc.get("weeks", []):
                for _wd, day in week.items():
                    iso, t = day.get("date"), day.get("times") or {}
                    if not iso:
                        continue
                    if t.get("status") == "closed":
                        dates[iso] = []
                    elif t.get("status") == "24hours":
                        dates[iso] = [[0.0, 24.0]]
                    else:
                        rs = [span(f"{h.get('from')} to {h.get('to')}") for h in t.get("hours") or []]
                        if rs and all(r is not None for r in rs):
                            dates[iso] = [r for r in rs if r]
            if dates:
                ks = sorted(dates)
                add(pair[0], {"name": pair[1], "kind": "library", "dates": dates,
                              "valid": [ks[0], ks[-1]], "sourceUrl": LIBCAL_URL})
    return out


def check_shapes(buildings, tenants_by_building):
    """Every hours value must be a LIST of [open, close] pairs, with open < close.

    A list wrapped one level too deep ([[[7, 22]]] instead of [[7, 22]]) is not an
    error to the JSON writer and not to the browser's parser; it is a building the
    map silently reads as closed, because destructuring [open, close] from [[7, 22]]
    gives an array and undefined. That happened to Hornbake (closed every day) and to
    McKeldin (closed whenever it was not open 24 hours) when a fix for a different
    nesting bug was applied too widely, and it went unseen for a day. This is the
    check that would have stopped it.
    """
    def ok(rs):
        return isinstance(rs, list) and all(
            isinstance(r, list) and len(r) == 2 and all(isinstance(x, (int, float)) for x in r) and r[0] < r[1]
            for r in rs)
    problems = []
    def scan(label, entry):
        for iso, rs in (entry.get("dates") or {}).items():
            if not ok(rs): problems.append(f"{label} dates[{iso}] = {rs!r}")
        for day, rs in (entry.get("weekly") or {}).items():
            if not ok(rs): problems.append(f"{label} weekly[{day}] = {rs!r}")
        for per in entry.get("periods") or []:
            for day, rs in per["weekly"].items():
                if not ok(rs): problems.append(f"{label} period weekly[{day}] = {rs!r}")
        for t in entry.get("tenants") or []:
            scan(f"{label} / {t['name']}", t)
    for name, entry in buildings.items():
        scan(name, entry)
    for name, lst in tenants_by_building.items():
        for t in lst:
            scan(f"{name} / {t['name']}", t)
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--print-skipped", action="store_true")
    args = ap.parse_args()

    skipped = []
    buildings = {}
    for label, got in (("libraries", libcal(skipped)),
                       ("Stamp", stamp(skipped)),
                       ("RecWell", recwell(skipped)),
                       ("dining", dining(skipped)),
                       ("health", health(skipped)),
                       ("pool", pool(skipped)),
                       ("athletics", athletics_venues(skipped)),
                       ("venues", event_venues(skipped))):
        print(f"{label:<10} {len(got)} building(s): {', '.join(got) or '—'}")
        buildings.update(got)
    # Last, and never over a building that publishes its own: the campus rule is
    # the fallback for academic buildings, not a rival to a real schedule.
    own = dict(buildings)        # the buildings that publish their own hours, before the rule is added
    got = umpd_rule(buildings, skipped)
    print(f"{'campus rule':<10} {len(got)} building(s)")
    buildings.update(got)
    add_spring(buildings, skipped, own)

    if not buildings:
        print("no hours from any source; leaving the existing file alone", file=sys.stderr)
        return 1

    # Carry the weekly patterns across the gap between the last day of classes
    # and the end of finals, which is exactly when people most want to know.
    # The dated feeds need no help: they publish past it already.
    for entry in buildings.values():
        if ("weekly" in entry and not entry.get("noExtension") and not entry.get("generalRule")
                and not entry.get("dates") and entry.get("valid", [None, None])[1] <= TERM_RANGE[1]):
            entry["extendedThrough"] = FINALS_END

    # Sanity-check the join before writing: an entry keyed on a name the class
    # data does not use would be invisible on the map, which is the failure
    # mode that would be hardest to notice.
    class_names = set()
    if CLASS_FILE.exists():
        class_names = set(json.loads(CLASS_FILE.read_text())["buildings"])
    off_join = [n for n in buildings if n not in class_names]

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps({
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "campus": "Maryland — College Park",
        "term": TERM,
        "campusClosedDates": CAMPUS_CLOSED,
        "classesOutDates": CLASSES_OUT,
        "buildings": buildings,
    }, indent=1) + "\n")

    inside = tenants(skipped)
    problems = check_shapes(buildings, inside)
    if problems:
        print(f"REFUSING TO WRITE: {len(problems)} hours value(s) are mis-shaped, e.g.:", file=sys.stderr)
        for line in problems[:5]:
            print("   " + line, file=sys.stderr)
        return 1
    TENANTS_FILE.write_text(json.dumps({
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "What is inside each building and publishes its own hours. A tenant's "
                "hours are not the building's; the map shows these separately.",
        "buildings": inside,
    }, separators=(",", ":")) + "\n")
    print(f"tenants:    {sum(len(v) for v in inside.values())} venues in {len(inside)} buildings -> "
          f"{TENANTS_FILE.relative_to(ROOT)} ({TENANTS_FILE.stat().st_size // 1024} KB)")

    dated = sum(1 for v in buildings.values() if v.get("dates"))
    print(f"\nwritten:    {len(buildings)} buildings ({dated} with dated hours, "
          f"{len(buildings) - dated} with a weekly pattern)")
    print(f"skipped:    {len(skipped)} unparseable entries"
          f"{' (--print-skipped to list)' if skipped and not args.print_skipped else ''}")
    if args.print_skipped:
        for s in skipped:
            print(f"   {s}")
    if off_join:
        # Buildings with no classes: each needs a GIS_ALIASES_UMD entry in
        # app.js to be placed, and a BUILDINGS_UMD entry to be known at all.
        print(f"no class data (need GIS_ALIASES_UMD + BUILDINGS_UMD entries): "
              f"{', '.join(off_join)}")
    print(f"-> {OUT_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

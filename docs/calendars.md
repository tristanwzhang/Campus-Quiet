# Academic calendars, Fall 2026 - Spring 2027

Each campus has an `ACADEMIC_CALENDAR_*` object in `app.js`: a list of `terms` (classes start, last
class day, last exam day, and a `dataTag` naming that term's class-data files) plus `periods` (breaks,
holidays, reading days, finals). `calendarPeriod(date)` reads them; anything between two terms is
"Between semesters", and any day after a term's last class day, until its last exam day, is finals.
Dates were read from the official pages on **2026-12-10**; "tentative" is the university's word.

| | Illinois | Ohio State | Maryland | U of T St. George |
|---|---|---|---|---|
| Fall classes end / last exam | Dec 9 / Dec 17 | Dec 9 / Dec 17 | Dec 11 / Dec 21 | Dec 7 / Dec 22 |
| Winter closure | Dec 24-Jan 3 (buildings), Jan 18 MLK | Dec 24-25, Jan 1 (offices) ; Jan 18 MLK | Dec 25-31, Jan 1; Jan 18 MLK | Dec 24-Jan 5 |
| Spring/Winter classes | Jan 19-May 5 | Jan 11-Apr 26 | Jan 27-May 11 | Jan 11-Apr 12 |
| Break | Spring Break Mar 13-21 | Spring Break Mar 15-19 | Spring Break Mar 14-21 (closed Mar 15-17) | Family Day Feb 15, study break Feb 15-19, Good Friday Mar 26 |
| Reading day | May 6 | none listed | May 12 | none listed |
| Final exams | May 7-13 (weekdays) | Apr 28-May 4 | May 13-20 | Apr 15-29 (Engineering window) |

Sources: registrar.illinois.edu (Spring 2027, Winter 2027; closures from Facilities & Services' Winter
Break sheet, which `scripts/build_hours.py` also reads); registrar.osu.edu 5-year view ("last updated
November 18, 2026"); academiccatalog.umd.edu semester calendar and uhr.umd.edu holiday calendar (the
OBSERVED column: Presidents' Day Feb 15 is observed Dec 27, 2027 so it closes nothing this spring);
engineering.calendar.utoronto.ca/sessional-dates (Fall 2026 and Winter 2027, includes Arts & Science).

## Things to recheck
- **Illinois Spring 2027** says "all dates are tentative until closer to the beginning of the semester."
- **U of T exams:** the Engineering page gives Apr 15-29 and says other faculties' exams may fall outside
  it. Arts & Science's own Winter exam dates were not found. Dec 8 "Makeup Monday" is still not modelled.
- Ohio State lists nothing for Dec 28-31, so no closure is claimed there.

## Spring data, built 2026-12-10

| | Spring/Winter class data | Hours for the rest of the year |
|---|---|---|
| Illinois | `class_activity.spring2027.json`: 68 buildings, 9,574 meetings (95% of Fall's volume) | Facilities' four sheets: Fall, **Final Exam (Dec 11-17, new)**, Winter Break, Spring. `scripts/build_hours.py` now reads the links off the Daily Event Summaries page. Regular Spring hours are in the Spring sheet. |
| Ohio State | `class_activity.spring2027.json` + `rooms.spring2027.json`: 95 buildings, 893 rooms (99% of Autumn's volume) | Winter Break pool page read as dated periods (46 buildings). **The Spring 2027 pool page was not posted yet (404)**; `build_osu_hours.py` reads it automatically once it is. MLK Day and Spring Break are in the closure lists meanwhile. |
| Maryland | `class_activity.spring2027.json` + `rooms.spring2027.json`: 64 buildings, 326 general-purpose rooms, 8,523 meetings | RecWell Spring Semester tabs (Eppley, Ritchie, Armory), pool (closed to Apr 24, then 11am-6pm), Health Center, Cole tenants, and the UMPD rule with Spring class windows. Between terms (Dec 22 - Jan 26) and Spring Break's open weekdays are left unknown. RecWell's Winter Session hours have no dates, so they are not used. |
| U of T | `class_activity.winter2027.json` (+ `meetings.winter2027.json`): 6,122 meetings, 64 buildings | Library feeds are dated 84 days ahead; Good Friday and the Winter Study Break are in the closure lists. |

Commands (each writes next to the first term's file, and the page loads it by date):
```
python3 scripts/build_class_estimates.py --term 2027/spring --suffix .spring2027          # Illinois, ~3 min
python3 scripts/build_osu_class_estimates.py --term 1272 --label 2027/spring --suffix .spring2027 --cache
python3 scripts/build_umd_class_estimates.py --term 202701 --label 2027/spring --suffix .spring2027   # ~1 h
python3 scripts/build_utsg_class_estimates.py --session 20271 --suffix .winter2027 && python3 scripts/build_utsg_buildings.py
```
After a Maryland sweep, rebuild `build_umd_gpc.py --offline`-filtered rooms (the sweep does it) and `build_umd_buildings.py`.
`build_utsg_buildings.py` once dropped a library record (`PR`) on a flaky map-service call; diff it before committing.

## The hours refresh was broken from Nov 22 to Dec 10

The Illinois rebuild was the first, non-optional step of `weekly-hours.yml`. When the facilities office
re-uploaded every sheet under new names (Dec 10), the old links 404'd and the whole job failed in seconds,
so no campus refreshed for ~2.5 weeks. Fixed three ways: links are read off the page, each campus step is
`continue-on-error`, and a last step turns the run red if any rebuild failed. Check Actions after any
university website redesign.

## Class data by term
`class_activity.json` and `rooms.json` are the first term's files. A later term's are
`class_activity.<tag>.json` / `rooms.<tag>.json` (`.spring2027`, `.winter2027`). The page loads the tag of
today's term, or of the next term when today falls between terms; if that file does not exist yet it
falls back to the first term's (`loadTermJson`). Spring classes begin Jan 11 (Ohio State, U of T), Jan 19
(Illinois) and Jan 27 (Maryland): the tagged files must be committed before then, or the map estimates
Spring busyness from Fall's schedule.

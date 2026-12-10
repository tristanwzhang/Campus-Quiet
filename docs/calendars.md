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

## Class data by term
`class_activity.json` and `rooms.json` are the first term's files. A later term's are
`class_activity.<tag>.json` / `rooms.<tag>.json` (`.spring2027`, `.winter2027`). The page loads the tag of
today's term, or of the next term when today falls between terms; if that file does not exist yet it
falls back to the first term's (`loadTermJson`). Spring classes begin Jan 11 (Ohio State, U of T), Jan 19
(Illinois) and Jan 27 (Maryland): the tagged files must be committed before then, or the map estimates
Spring busyness from Fall's schedule.

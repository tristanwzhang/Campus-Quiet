// Room bookings for the general-purpose classrooms, proxied from the university's
// own room-booking system (25Live), for one day at a time.
//
// Why: the free-room list was built only from the registrar's weekly class
// pattern, which knows nothing about what is booked on a particular day. 25Live
// does: review sessions, supplemental instruction, student presentations, private
// reservations, rooms taken out of service, and, from the last day of class,
// every final exam ("EXAM: ..." bookings; 526 on one Monday of finals week).
//
// It needs a proxy for the same reason api/rooms.mjs does: the service sends no
// CORS headers, so a browser on campusquiet.com cannot read it. It is public
// (no login) and one call returns every room for a day, so the cost is one
// request per date per five minutes however many people look.
//
// What a booking means: someone reserved the room. A room with no booking is not
// guaranteed unlocked or empty, so the client says "nothing booked", not "free".
// Event titles are not passed on; only the kind of booking is.

const UPSTREAM = 'https://25live.collegenet.com/25live/data/umd/run/availability/availabilitydata.json';
const ZONE = 'America/New_York';
const WINDOW_MS = 5 * 60 * 1000;
const cache = new Map();   // date -> { at, body }

// 25Live event_type_id -> what the booking is. Measured 2026-12-03 across all 334 rooms:
// 22/24/25 are class sections (910 + 224 + 67 on a Thursday), 23 is a final exam, 75 an
// exam during the term, 39 a room taken out of service, and everything else (review
// sessions, supplemental instruction, office hours, student orgs, presentations) is a
// reservation. A booking titled "(Private)" has no type; its details are hidden.
const KIND = { 22: 'class', 24: 'class', 25: 'class', 23: 'exam', 75: 'exam', 39: 'offline' };

export function kindOf(item) {
  if (item.itemName === 'Closed') return 'closed';
  const known = KIND[item.event_type_id];
  if (known) return known;
  if (item.itemName === '(Private)') return 'private';
  return 'event';
}

/** The id the rest of the site uses: "SQH 1101 (40)" -> "SQH1101". */
export function roomId(name) {
  return String(name).split(' (')[0].replace(/\s+/g, '').toUpperCase();
}

/** 25Live's availability JSON -> { room id: [[start, end, kind], ...] }, rooms with bookings only. */
export function transform(upstream) {
  const rooms = {};
  let bookings = 0;
  for (const subject of upstream?.subjects ?? []) {
    const spans = [];
    for (const item of subject.items ?? []) {
      const kind = kindOf(item);
      if (kind === 'closed') continue;   // the room's overnight closing, not a booking
      const start = Number(item.start), end = Number(item.end);
      if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue;
      spans.push([Math.round(start * 1000) / 1000, Math.round(end * 1000) / 1000, kind]);
    }
    if (!spans.length) continue;
    spans.sort((a, b) => a[0] - b[0]);
    rooms[roomId(subject.itemName)] = spans;
    bookings += spans.length;
  }
  return { rooms, bookings, roomCount: (upstream?.subjects ?? []).length };
}

function dayIn(zone, when = new Date()) {
  return new Intl.DateTimeFormat('en-CA', { timeZone: zone }).format(when);   // YYYY-MM-DD
}

export default async function handler(req, res) {
  const campus = String(req.query?.campus ?? '').toLowerCase();
  if (campus !== 'umd') {
    res.status(404).json({ error: 'unknown campus' });
    return;
  }
  const today = dayIn(ZONE);
  const date = String(req.query?.date ?? today);
  // Yesterday to six weeks ahead: the page only ever asks for a day inside the term, and an
  // unbounded date would let anyone make us fan out arbitrary requests upstream.
  const lo = dayIn(ZONE, new Date(Date.now() - 86400000));
  const hi = dayIn(ZONE, new Date(Date.now() + 42 * 86400000));
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || date < lo || date > hi) {
    res.status(400).json({ error: 'date must be YYYY-MM-DD, from yesterday to six weeks ahead' });
    return;
  }

  res.setHeader('Cache-Control', 'public, s-maxage=300, stale-while-revalidate=600');
  const hit = cache.get(date);
  if (hit && Date.now() - hit.at < WINDOW_MS) {
    res.status(200).json({ ...hit.body, cached: true });
    return;
  }

  try {
    const q = new URLSearchParams({
      obj_cache_accl: '0', start_dt: `${date}T00:00:00`, comptype: 'availability',
      compsubject: 'location', page_size: '500',
      include: 'closed blackouts pending related empty',
      caller: 'pro-AvailabilityService.getData',
    });
    const r = await fetch(`${UPSTREAM}?${q}`, {
      headers: { 'User-Agent': 'Mozilla/5.0 (campusquiet.com room bookings)' },
      signal: AbortSignal.timeout(20000),
    });
    if (!r.ok) throw new Error(`upstream ${r.status}`);
    const { rooms, bookings, roomCount } = transform(await r.json());
    // A date the booking system has nothing for yet (a term not loaded, a far-off day)
    // looks like "every room free". Say so instead of returning an empty answer
    // that reads as one; the page then falls back to the weekly pattern.
    const body = {
      campus, date, asOf: new Date().toISOString(), roomCount, bookings,
      available: bookings >= 50, rooms: bookings >= 50 ? rooms : null,
    };
    cache.set(date, { at: Date.now(), body });
    res.status(200).json(body);
  } catch (err) {
    res.status(502).json({ error: 'the room booking system did not answer', detail: String(err.message ?? err) });
  }
}

"""
Lector mínimo de calendarios iCal (.ics) — pensado para la "dirección secreta en formato iCal" de Google Calendar.
Solo librería estándar. Expande eventos recurrentes (RRULE) dentro de una ventana de tiempo.
"""
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
LINK_RE = re.compile(r"https://(?:[\w-]+\.)?(?:meet\.google\.com|zoom\.us|teams\.microsoft\.com|"
                     r"teams\.live\.com|whereby\.com|meet\.jit\.si|webex\.com)/[^\s<>\"\\,]+")


def local_tz():
    return datetime.now().astimezone().tzinfo


def get_tz(tzid):
    if tzid and ZoneInfo:
        try:
            return ZoneInfo(tzid)
        except Exception:
            pass
    return local_tz()


def unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text).splitlines()


def unescape(v):
    return (v.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\"))


def parse_line(line):
    if ":" not in line:
        return None, {}, ""
    head, value = line.split(":", 1)
    # cuidado con parámetros entre comillas que contienen ':'
    while head.count('"') % 2 == 1 and ":" in value:
        extra, value = value.split(":", 1)
        head += ":" + extra
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def parse_dt(value, params):
    """Devuelve (datetime con tz | date, es_todo_el_dia)."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return date(int(value[:4]), int(value[4:6]), int(value[6:8])), True
    m = re.fullmatch(r"(\d{8})T(\d{6})(Z?)", value)
    if not m:
        raise ValueError(value)
    d, t, z = m.groups()
    naive = datetime(int(d[:4]), int(d[4:6]), int(d[6:8]), int(t[:2]), int(t[2:4]), int(t[4:6]))
    if z:
        return naive.replace(tzinfo=timezone.utc), False
    return naive.replace(tzinfo=get_tz(params.get("TZID"))), False


def parse_duration(v):
    m = re.fullmatch(r"([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", v.strip())
    if not m:
        return timedelta(hours=1)
    sign, w, d, h, mi, s = m.groups()
    td = timedelta(weeks=int(w or 0), days=int(d or 0), hours=int(h or 0),
                   minutes=int(mi or 0), seconds=int(s or 0))
    return -td if sign == "-" else td


def to_key(dt):
    """Clave comparable para fechas de ocurrencias (UTC timestamp o fecha)."""
    if isinstance(dt, datetime):
        return int(dt.timestamp())
    return dt.isoformat()


def parse_events(text):
    events, cur = [], None
    for line in unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {"exdates": set(), "attendees": []}
            continue
        if line == "END:VEVENT":
            if cur and "start" in cur:
                events.append(cur)
            cur = None
            continue
        if cur is None:
            continue
        name, params, value = parse_line(line)
        try:
            if name == "DTSTART":
                cur["start"], cur["allday"] = parse_dt(value, params)
            elif name == "DTEND":
                cur["end"], _ = parse_dt(value, params)
            elif name == "DURATION":
                cur["duration"] = parse_duration(value)
            elif name == "SUMMARY":
                cur["title"] = unescape(value)
            elif name == "LOCATION":
                cur["location"] = unescape(value)
            elif name == "DESCRIPTION":
                cur["description"] = unescape(value)
            elif name == "UID":
                cur["uid"] = value
            elif name == "RRULE":
                cur["rrule"] = dict(p.split("=", 1) for p in value.split(";") if "=" in p)
            elif name == "EXDATE":
                for v in value.split(","):
                    cur["exdates"].add(to_key(parse_dt(v, params)[0]))
            elif name == "RECURRENCE-ID":
                cur["recurrence_id"] = to_key(parse_dt(value, params)[0])
            elif name == "STATUS":
                cur["status"] = value.upper()
            elif name in ("X-GOOGLE-CONFERENCE", "URL"):
                if value.startswith("http"):
                    cur.setdefault("link", value)
            elif name == "ATTENDEE":
                cur["attendees"].append((value.lower().replace("mailto:", ""),
                                         params.get("PARTSTAT", "").upper()))
        except (ValueError, KeyError):
            pass
    return events


# ------------------------------------------------------------- recurrencias
def nth_weekday(year, month, weekday, n):
    """n-ésimo weekday (0=lunes) del mes; n negativo cuenta desde el final."""
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    else:
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        d = nxt - timedelta(days=1)
        d -= timedelta(days=(d.weekday() - weekday) % 7 + 7 * (-n - 1))
    return d if d.month == month else None


def parse_byday(s):
    out = []
    for part in s.split(","):
        m = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", part.strip())
        if m:
            out.append((int(m.group(1)) if m.group(1) else 0, DAYS.index(m.group(2))))
    return out


def occurrence_dates(start_date, rule, until_date, hard_limit=5000):
    """Genera fechas (date) de la regla, en orden, desde start_date."""
    freq = rule.get("FREQ", "DAILY")
    interval = max(1, int(rule.get("INTERVAL", 1)))
    byday = parse_byday(rule["BYDAY"]) if "BYDAY" in rule else []
    bymonthday = [int(x) for x in rule["BYMONTHDAY"].split(",")] if "BYMONTHDAY" in rule else []
    bymonth = [int(x) for x in rule["BYMONTH"].split(",")] if "BYMONTH" in rule else []
    n = 0
    if freq == "DAILY":
        d = start_date
        while d <= until_date and n < hard_limit:
            if not byday or d.weekday() in [w for _, w in byday]:
                yield d
            d += timedelta(days=interval)
            n += 1
    elif freq == "WEEKLY":
        days = sorted({w for _, w in byday}) or [start_date.weekday()]
        week0 = start_date - timedelta(days=start_date.weekday())
        while week0 <= until_date and n < hard_limit:
            for w in days:
                d = week0 + timedelta(days=w)
                if start_date <= d <= until_date:
                    yield d
            week0 += timedelta(weeks=interval)
            n += 1
    elif freq in ("MONTHLY", "YEARLY"):
        y, m = start_date.year, start_date.month
        while date(y, m, 1) <= until_date and n < hard_limit:
            months = [m]
            if freq == "YEARLY" and bymonth:
                months = bymonth
            for mm in months:
                cands = []
                if byday:
                    for k, w in byday:
                        if k:
                            d = nth_weekday(y, mm, w, k)
                            if d:
                                cands.append(d)
                        else:  # todos esos días del mes
                            d = nth_weekday(y, mm, w, 1)
                            while d and d.month == mm:
                                cands.append(d)
                                d += timedelta(days=7)
                elif bymonthday:
                    for md in bymonthday:
                        try:
                            if md > 0:
                                cands.append(date(y, mm, md))
                            else:
                                nxt = date(y + (mm == 12), mm % 12 + 1, 1)
                                cands.append(nxt + timedelta(days=md))
                        except ValueError:
                            pass
                else:
                    try:
                        cands.append(date(y, mm, start_date.day))
                    except ValueError:
                        pass  # ej. 31 en un mes de 30: se saltea (como hace Google)
                for d in sorted(cands):
                    if start_date <= d <= until_date:
                        yield d
            step = interval if freq == "MONTHLY" else 12 * interval
            m += step
            while m > 12:
                m -= 12
                y += 1
            n += 1


def expand(ev, win_start, win_end):
    """Ocurrencias (start, end) del evento que se cruzan con la ventana."""
    start = ev["start"]
    allday = ev.get("allday", False)
    if "end" in ev:
        dur = ev["end"] - start
    elif "duration" in ev:
        dur = ev["duration"]
    else:
        dur = timedelta(days=1) if allday else timedelta(0)

    rule = ev.get("rrule")
    if not rule:
        return [(start, start + dur)]

    if allday:
        tz = None
        start_date = start
    else:
        tz = start.tzinfo
        start_date = start.date()

    until_date = win_end.date() if isinstance(win_end, datetime) else win_end
    until_val = None
    if "UNTIL" in rule:
        try:
            until_val, _ = parse_dt(rule["UNTIL"], {})
            ud = until_val.astimezone(tz).date() if isinstance(until_val, datetime) and tz else (
                until_val.date() if isinstance(until_val, datetime) else until_val)
            until_date = min(until_date, ud)
        except ValueError:
            pass
    count = int(rule["COUNT"]) if "COUNT" in rule else None

    out, i = [], 0
    for d in occurrence_dates(start_date, rule, until_date):
        if allday:
            occ = d
        else:
            occ = datetime(d.year, d.month, d.day, start.hour, start.minute, start.second, tzinfo=tz)
            if isinstance(until_val, datetime) and occ > until_val:
                break
        i += 1
        if count and i > count:
            break
        if to_key(occ) in ev["exdates"]:
            continue
        out.append((occ, occ + dur))
    return out


# ------------------------------------------------------------- API pública
def as_dt(x):
    if isinstance(x, datetime):
        return x
    return datetime(x.year, x.month, x.day, tzinfo=local_tz())


def find_link(ev):
    if ev.get("link") and LINK_RE.match(ev["link"]):
        return ev["link"]
    for field in ("location", "description"):
        m = LINK_RE.search(ev.get(field, "") or "")
        if m:
            return m.group(0)
    return ev.get("link")


def upcoming(ics_texts, days=7, my_email=None, now=None):
    """Lista de eventos ordenada, desde hace 12 h hasta `days` días adelante."""
    now = now or datetime.now().astimezone()
    win_start, win_end = now - timedelta(hours=12), now + timedelta(days=days)
    my_email = (my_email or "").lower()

    raw = []
    for text in ics_texts:
        raw.extend(parse_events(text))

    # Ocurrencias modificadas o canceladas puntualmente (RECURRENCE-ID)
    overrides = {}
    for ev in raw:
        if "recurrence_id" in ev:
            overrides[(ev.get("uid"), ev["recurrence_id"])] = ev

    out, seen = [], set()
    for ev in raw:
        if "recurrence_id" in ev:
            pairs = [(ev["start"], ev["start"] + (ev["end"] - ev["start"] if "end" in ev
                                                  else ev.get("duration", timedelta(0))))]
            src = ev
        else:
            pairs = expand(ev, win_start, win_end)
            src = ev
        for s, e in pairs:
            item = src
            if "recurrence_id" not in ev:
                ov = overrides.get((ev.get("uid"), to_key(s)))
                if ov:
                    continue  # la versión modificada se agrega por su cuenta
            if item.get("status") == "CANCELLED":
                continue
            if my_email and any(a == my_email and st == "DECLINED" for a, st in item["attendees"]):
                continue
            sd, ed = as_dt(s), as_dt(e)
            if ed <= win_start or sd >= win_end:
                continue
            eid = hashlib.sha1(("%s|%s" % (item.get("uid"), to_key(s))).encode()).hexdigest()[:12]
            if eid in seen:
                continue
            seen.add(eid)
            out.append({"id": eid,
                        "title": item.get("title") or "(sin título)",
                        "start": int(sd.timestamp()),
                        "end": int(ed.timestamp()),
                        "allday": isinstance(s, date) and not isinstance(s, datetime),
                        "location": (item.get("location") or "")[:120],
                        "link": find_link(item)})
    out.sort(key=lambda x: (x["start"], not x["allday"]))
    return out

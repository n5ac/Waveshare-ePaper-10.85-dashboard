#!/usr/bin/python3
"""Fetch today's (and the next two days') events from a Google Calendar
secret iCal address, for the dashboard's Display 2.

Run by main.py as a separate, low-priority process with a memory cap, so a
large feed can never slow down or exhaust the Pi:

    python3 calendar_fetch.py calendar.json [--timing]

Prints a JSON list of events on stdout:
    [{"title", "start", "end" (epoch s), "all_day", "tentative"}, ...]
Exit codes: 0 ok, 2 missing packages, 3 download failed, 4 parse failed,
5 out of memory. Never prints the feed URL (it is a secret).

--timing prints the time and memory of each step to stderr (for tuning).
"""
import json
import os
import re
import resource
import sys
import time
from datetime import datetime, timedelta, time as dtime

MEM_LIMIT_MB = 200   # private memory cap for this process


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def rss_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024   # Linux: KB


def unfolded_lines(chunks):
    """Yield the feed's logical lines (RFC 5545 folding undone) from byte chunks."""
    buf = b''
    cur = None
    for chunk in chunks:
        buf += chunk
        *lines, buf = buf.split(b'\n')
        for ln in lines:
            ln = ln.rstrip(b'\r')
            if ln[:1] in (b' ', b'\t') and cur is not None:
                cur += ln[1:]
                continue
            if cur is not None:
                yield cur.decode('utf-8', 'replace')
            cur = ln
    if buf.rstrip(b'\r'):
        ln = buf.rstrip(b'\r')
        if ln[:1] in (b' ', b'\t') and cur is not None:
            cur += ln[1:]
        else:
            if cur is not None:
                yield cur.decode('utf-8', 'replace')
            cur = ln
    if cur is not None:
        yield cur.decode('utf-8', 'replace')


def _day(lines, key):
    for ln in lines:
        if ln.startswith(key) and ln[len(key):len(key) + 1] in (';', ':'):
            m = re.search(r':.*?(\d{8})', ln)
            return m.group(1) if m else None
    return None


def keep_event(lines, day0, day1):
    """Could this VEVENT have an occurrence between day0 and day1
    (YYYYMMDD strings, compared as text)?"""
    rrule = next((ln for ln in lines if ln.startswith('RRULE:')), None)
    if rrule:
        until = re.search(r'UNTIL=(\d{8})', rrule)
        if until:
            return until.group(1) >= day0
        count = re.search(r'COUNT=(\d+)', rrule)
        if count:
            # A COUNT series that started long ago is over. Keep it if it
            # started within the last two years (generous for any COUNT).
            start = _day(lines, 'DTSTART')
            return bool(start) and start >= f"{int(day0[:4]) - 2}{day0[4:]}"
        return True
    if any(ln.startswith('RDATE') for ln in lines):
        return True
    start, end, rid = _day(lines, 'DTSTART'), _day(lines, 'DTEND'), _day(lines, 'RECURRENCE-ID')
    if rid and day0 <= rid <= day1:
        return True
    return bool(start) and start <= day1 and (end or start) >= day0


def prefilter(lines, day0, day1, stats):
    """Keep the calendar header, time zones and only the VEVENTs that can
    matter. A Google feed holds years of meetings."""
    out, ev = [], None
    for ln in lines:
        if ev is not None:
            ev.append(ln)
            if ln == 'END:VEVENT':
                stats['total'] += 1
                if keep_event(ev, day0, day1):
                    stats['kept'] += 1
                    out.extend(ev)
                ev = None
        elif ln == 'BEGIN:VEVENT':
            ev = [ln]
        else:
            out.append(ln)
    return '\r\n'.join(out) + '\r\n'


def fetch(cfg_path, timing=False):
    t0 = time.time()
    try:
        import requests
        import icalendar
        import recurring_ical_events
    except ImportError:
        log("missing packages: pip3 install icalendar recurring-ical-events")
        sys.exit(2)

    with open(cfg_path) as f:
        cfg = json.load(f)
    tz = datetime.now().astimezone().tzinfo
    today = datetime.now().date()
    day0 = (today - timedelta(days=1)).strftime('%Y%m%d')
    day1 = (today + timedelta(days=4)).strftime('%Y%m%d')

    stats = {'total': 0, 'kept': 0, 'bytes': 0}
    try:
        resp = requests.get(cfg['ics_url'], timeout=30, stream=True)
        if resp.status_code != 200:
            log(f"download failed: HTTP {resp.status_code}")
            sys.exit(3)

        def chunks():
            for c in resp.iter_content(64 * 1024):
                stats['bytes'] += len(c)
                yield c
        text = prefilter(unfolded_lines(chunks()), day0, day1, stats)
    except requests.RequestException as e:
        log(f"download failed: {type(e).__name__}")   # not str(e): it holds the URL
        sys.exit(3)
    if timing:
        log(f"download+prefilter: {stats['bytes'] // 1024} KB, kept {stats['kept']} of "
            f"{stats['total']} events, {time.time() - t0:.1f} s, peak {rss_mb():.0f} MB")

    t1 = time.time()
    cal = icalendar.Calendar.from_ical(text)
    win0 = datetime.combine(today, dtime.min).replace(tzinfo=tz)
    occurrences = recurring_ical_events.of(cal).between(win0, win0 + timedelta(days=3))
    if timing:
        log(f"parse+expand: {len(occurrences)} occurrences, {time.time() - t1:.1f} s, peak {rss_mb():.0f} MB")

    me = (cfg.get('self_email') or '').strip().lower()

    def as_local(v):
        if hasattr(v, 'hour'):
            return v.astimezone(tz) if v.tzinfo else v.replace(tzinfo=tz)
        return datetime.combine(v, dtime.min).replace(tzinfo=tz)   # all-day date

    events = []
    for ev in occurrences:
        if str(ev.get('STATUS', '')).upper() == 'CANCELLED':
            continue
        s_raw = ev.get('DTSTART').dt
        all_day = not hasattr(s_raw, 'hour')   # a date, not a datetime
        s = as_local(s_raw)
        if ev.get('DTEND') is not None:
            e = as_local(ev.get('DTEND').dt)
        elif ev.get('DURATION') is not None:
            e = s + ev.get('DURATION').dt
        else:
            e = s + (timedelta(days=1) if all_day else timedelta(0))
        partstat = 'ACCEPTED'
        if me:
            att = ev.get('ATTENDEE')
            for a in (att if isinstance(att, list) else [att] if att else []):
                if str(a).lower().replace('mailto:', '') == me:
                    partstat = str(a.params.get('PARTSTAT', 'NEEDS-ACTION')).upper()
        if partstat == 'DECLINED':
            continue
        events.append({'title': str(ev.get('SUMMARY', '') or '(No title)').strip(),
                       'start': s.timestamp(), 'end': e.timestamp(), 'all_day': all_day,
                       'tentative': partstat in ('NEEDS-ACTION', 'TENTATIVE')})
    events.sort(key=lambda x: (x['start'], -x['end']))
    if timing:
        log(f"total: {len(events)} events, {time.time() - t0:.1f} s, peak {rss_mb():.0f} MB")
    return events


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    try:
        os.nice(19)
    except OSError:
        pass
    try:
        cap = MEM_LIMIT_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_DATA, (cap, cap))
    except (ValueError, OSError):
        pass
    try:
        result = fetch(sys.argv[1], timing='--timing' in sys.argv)
    except MemoryError:
        log(f"out of memory (cap {MEM_LIMIT_MB} MB)")
        sys.exit(5)
    except SystemExit:
        raise
    except Exception as e:
        log(f"parse failed: {type(e).__name__}: {str(e)[:200]}")
        sys.exit(4)
    json.dump(result, sys.stdout)

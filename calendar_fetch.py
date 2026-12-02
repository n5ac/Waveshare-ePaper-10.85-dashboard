#!/usr/bin/python3
"""Fetch today's events from Google Calendar (API, read-only) for the
dashboard's Display 2.

Asks the Calendar API for today only, with repeating meetings already
expanded by Google, so each fetch is a few KB. (The secret iCal address
always sends the whole history, 31 MB here, which swamped the Pi Zero.)

Run by main.py as a separate, low-priority process with a memory cap:

    python3 calendar_fetch.py calendar_token.json [calendar.json] [--timing]

calendar_token.json comes from calendar_auth.py. calendar.json is optional:
{"calendar_id": "you@example.com"}; without it the signed-in account's
primary calendar is used.

Prints a JSON list of events on stdout:
    [{"title", "start", "end" (epoch s), "all_day", "tentative"}, ...]
Exit codes: 0 ok, 2 missing packages, 3 request failed, 4 bad reply,
5 out of memory, 6 sign-in expired or revoked (run calendar_auth.py again).
"""
import json
import os
import resource
import sys
import time
from datetime import datetime, timedelta, time as dtime

SCOPES = ['https://www.googleapis.com/auth/calendar.events.readonly']  # must match calendar_auth.py
API = 'https://www.googleapis.com/calendar/v3/calendars/{}/events'
MEM_LIMIT_MB = 200


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def fetch(token_path, cfg_path=None, timing=False):
    t0 = time.time()
    try:
        from urllib.parse import quote
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import AuthorizedSession, Request
        from google.auth.exceptions import RefreshError, TransportError
        import requests
    except ImportError as e:
        log(f"missing package: {e.name}")
        sys.exit(2)

    cal_id = 'primary'
    if cfg_path and os.path.exists(cfg_path):
        with open(cfg_path) as f:
            cal_id = json.load(f).get('calendar_id') or 'primary'

    creds = Credentials.from_authorized_user_file(token_path, SCOPES)
    try:
        if not creds.valid:
            creds.refresh(Request())
    except RefreshError as e:
        log(f"sign-in expired or revoked: {e}")
        sys.exit(6)
    except TransportError as e:
        log(f"token refresh failed: {type(e).__name__}")
        sys.exit(3)

    tz = datetime.now().astimezone().tzinfo
    day0 = datetime.combine(datetime.now().date(), dtime.min).replace(tzinfo=tz)
    params = {
        'timeMin': day0.isoformat(),
        'timeMax': (day0 + timedelta(days=1)).isoformat(),
        'singleEvents': 'true',          # Google expands repeating meetings
        'orderBy': 'startTime',
        'maxResults': 100,
        'eventTypes': ['default', 'focusTime', 'outOfOffice', 'fromGmail'],
        'fields': 'items(summary,status,start,end,attendees(self,responseStatus)),nextPageToken',
    }
    try:
        r = AuthorizedSession(creds).get(API.format(quote(cal_id, safe='@.')), params=params, timeout=30)
    except (requests.RequestException, TransportError) as e:
        log(f"request failed: {type(e).__name__}")
        sys.exit(3)
    if r.status_code in (401, 403):
        log(f"access denied: HTTP {r.status_code}: {r.text[:300]}")
        sys.exit(6 if r.status_code == 401 else 3)
    if r.status_code != 200:
        log(f"request failed: HTTP {r.status_code}: {r.text[:300]}")
        sys.exit(3)
    items = r.json().get('items', [])
    if timing:
        log(f"request: {len(r.content)} bytes, {len(items)} events, {time.time() - t0:.1f} s")

    def parse(when):
        if 'dateTime' in when:
            return datetime.fromisoformat(when['dateTime'].replace('Z', '+00:00')).astimezone(tz), False
        d = datetime.strptime(when['date'], '%Y-%m-%d')
        return d.replace(tzinfo=tz), True

    events = []
    for ev in items:
        if ev.get('status') == 'cancelled':
            continue
        me = next((a for a in ev.get('attendees', []) if a.get('self')), None)
        resp = (me or {}).get('responseStatus', 'accepted')
        if resp == 'declined':
            continue
        s, all_day = parse(ev['start'])
        e, _ = parse(ev['end'])
        events.append({'title': (ev.get('summary') or '(No title)').strip(),
                       'start': s.timestamp(), 'end': e.timestamp(), 'all_day': all_day,
                       'tentative': resp in ('needsAction', 'tentative')})
    events.sort(key=lambda x: (x['start'], -x['end']))
    if timing:
        log(f"total: {len(events)} events, {time.time() - t0:.1f} s")
    return events


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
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
        result = fetch(args[0], args[1] if len(args) > 1 else None, timing='--timing' in sys.argv)
    except MemoryError:
        log(f"out of memory (cap {MEM_LIMIT_MB} MB)")
        sys.exit(5)
    except SystemExit:
        raise
    except Exception as e:
        log(f"bad reply: {type(e).__name__}: {str(e)[:200]}")
        sys.exit(4)
    json.dump(result, sys.stdout)

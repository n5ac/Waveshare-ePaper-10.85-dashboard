#!/usr/bin/env python3
"""One-time Google Calendar sign-in (read-only) for Display 2's calendar:
turns credentials.json into calendar_token.json.

The dashboard only reads calendar_token.json (and refreshes it); it never
starts a sign-in. Run this on a machine with a web browser (e.g. the Mac),
sign in with the account whose calendar should be shown, then copy
calendar_token.json to the dashboard directory on the Pi.

    pip3 install google-auth-oauthlib
    python3 calendar_auth.py      # reads ./credentials.json, writes ./calendar_token.json
"""
import os
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ['https://www.googleapis.com/auth/calendar.events.readonly']  # must match calendar_fetch.py
HERE = os.path.dirname(os.path.realpath(__file__))
CREDS = os.path.join(HERE, 'credentials.json')
TOKEN = os.path.join(HERE, 'calendar_token.json')

if not os.path.exists(CREDS):
    sys.exit(f"Missing {CREDS}: download the Desktop OAuth client JSON from Google Cloud and save it there.")

flow = InstalledAppFlow.from_client_secrets_file(CREDS, SCOPES)
# prompt='consent' guarantees Google returns a refresh token, which the Pi needs
# to keep working without a browser.
creds = flow.run_local_server(port=0, access_type='offline', prompt='consent')

with open(TOKEN, 'w') as f:
    f.write(creds.to_json())
os.chmod(TOKEN, 0o600)
print(f"Wrote {TOKEN} (refresh token: {'yes' if creds.refresh_token else 'NO, run again'})")

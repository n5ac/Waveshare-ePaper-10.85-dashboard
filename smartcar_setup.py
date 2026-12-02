#!/usr/bin/env python3
"""One-time Smartcar setup: writes smartcar.json for the dashboard's EV widget.

1. Sign up at https://dashboard.smartcar.com and create an application.
   From its Credentials tab note the Client ID and Client Secret. (The
   dashboard's onboarding wizard does not need to be finished.)
2. Run (anywhere with a browser, e.g. the Mac):

       python3 smartcar_setup.py CLIENT_ID      # then paste the secret when asked

3. In the browser, sign in with your myGMC / OnStar account and approve
   access to the vehicle. Come back to the terminal and press Enter.

The script lists your connected vehicles through Smartcar's v3 API, test-reads
the battery, and writes smartcar.json (client ID/secret, user ID, vehicle ID).
Copy it to the dashboard directory on the Pi. Keep it out of git.
"""
import base64
import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

TOKEN_URL = 'https://iam.smartcar.com/oauth2/token'
API = 'https://vehicle.api.smartcar.com/v3'
SCOPES = 'read_vehicle_info read_battery read_charge'
HERE = os.path.dirname(os.path.realpath(__file__))
OUT = os.path.join(HERE, 'smartcar.json')


def http_json(req):
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"{req.full_url} failed ({e.code}): {e.read().decode(errors='replace')[:500]}")


def app_token(cid, secret):
    """Client-credentials token: HTTP Basic first, then credentials in the form body."""
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    attempts = [
        ({'grant_type': 'client_credentials'}, {'Authorization': f'Basic {basic}'}),
        ({'grant_type': 'client_credentials', 'client_id': cid, 'client_secret': secret}, {}),
    ]
    for i, (form, headers) in enumerate(attempts):
        req = urllib.request.Request(
            TOKEN_URL, data=urllib.parse.urlencode(form).encode(),
            headers={**headers, 'Content-Type': 'application/x-www-form-urlencoded'})
        if i == len(attempts) - 1:
            return http_json(req)['access_token']
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.load(resp)['access_token']
        except urllib.error.HTTPError as e:
            if e.code not in (400, 401):
                sys.exit(f"Token request failed ({e.code}): {e.read().decode(errors='replace')[:500]}")


if len(sys.argv) not in (2, 3):
    sys.exit(__doc__)
client_id = sys.argv[1]
secret = sys.argv[2] if len(sys.argv) == 3 else getpass.getpass('Client secret (hidden): ').strip()
if not secret:
    sys.exit('No client secret given.')
token = app_token(client_id, secret)
# Connect wants the application's UUID, which is not the client ID; look it up.
apps = http_json(urllib.request.Request(
    'https://management.api.smartcar.com/v3/applications',
    headers={'Authorization': f'Bearer {token}'})).get('data', [])
app = next((a for a in apps if a.get('attributes', {}).get('clientId') == client_id), None)
if not app:
    sys.exit(f"No application found for {client_id}. Response:\n{json.dumps(apps, indent=2)[:1500]}")
app_id = app['id']
print(f"Application: {app['attributes'].get('name')} ({app_id})")

url ='https://connect.smartcar.com/oauth/authorize?' + urllib.parse.urlencode({
    'application_id': app_id, 'response_type': 'none', 'scope': SCOPES, 'mode': 'live'})
print(f"\nOpening the browser to connect your vehicle. If it doesn't open, visit:\n{url}\n")
webbrowser.open(url)
input('After approving access in the browser, press Enter here... ')

conns = http_json(urllib.request.Request(
    f"{API}/connections?page%5Bsize%5D=50",
    headers={'Authorization': f'Bearer {token}'})).get('data', [])
cars = []
for c in conns:
    attrs = c.get('attributes', {})
    vid = (((c.get('relationships') or {}).get('vehicle') or {}).get('data') or {}).get('id')
    uid = (attrs.get('user') or {}).get('id')
    v = attrs.get('vehicle') or {}
    if vid and uid:
        cars.append({'vehicle_id': vid, 'user_id': uid,
                     'label': f"{v.get('year', '')} {v.get('make', '')} {v.get('model', '')}".strip()})
if not cars:
    sys.exit("No connected vehicles found. Raw response:\n" + json.dumps(conns, indent=2)[:2000])

for i, car in enumerate(cars, 1):
    print(f"  {i}. {car['label']}  ({car['vehicle_id']})")
pick = cars[0] if len(cars) == 1 else cars[int(input('Which vehicle? ')) - 1]

# Test read so problems show up now rather than on the panel.
sig = http_json(urllib.request.Request(
    f"{API}/vehicles/{pick['vehicle_id']}/signals",
    headers={'Authorization': f'Bearer {token}', 'sc-user-id': pick['user_id']}))
codes = {d.get('attributes', {}).get('code'): d.get('attributes', {}) for d in sig.get('data', [])}
for code in ('tractionbattery-stateofcharge', 'tractionbattery-range',
             'charge-ischarging', 'charge-ischargingcableconnected'):
    a = codes.get(code)
    print(f"  {code}: {json.dumps(a.get('body')) if a else 'not available'}"
          + (f" [{a['status'].get('value')}]" if a and a.get('status') else ''))

with open(OUT, 'w') as f:
    json.dump({'client_id': client_id, 'client_secret': secret, **pick}, f, indent=2)
os.chmod(OUT, 0o600)
print(f"\nWrote {OUT}. Copy it to the dashboard directory on the Pi.")

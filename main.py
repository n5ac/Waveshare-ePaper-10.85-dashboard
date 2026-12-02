#!/usr/bin/python3
# -*- coding:utf-8 -*-
import sys
import os
import time
import logging
import threading
import requests
import io
import gc
import socket
import resource
import signal
import json
import asyncio
import pickle
import subprocess
import math
import calendar
import urllib.parse
import re
from collections import deque
from datetime import datetime, timezone, timedelta, time as dtime
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageEnhance, ImageFilter, ImageChops
from logging.handlers import RotatingFileHandler

# --- GMAIL IMPORTS ---
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

# --- SYSTEM LIMITS ---
try:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
except Exception as e:
    print(f"Failed to set rlimit: {e}")

# --- PATHS ---
BASE_DIR = os.path.dirname(os.path.realpath(__file__))
LIB_DIR = os.path.join(BASE_DIR, 'lib')
FONT_DIR = os.path.join(BASE_DIR, 'fnt')
ICON_DIR = os.path.join(BASE_DIR, 'icons')
LOG_FILE = os.path.join(BASE_DIR, 'dashboard.log')

# --- WIDGET TOGGLES ---
ENABLE_STRAVA = False # For payed tier only
ENABLE_BAMBU = False
ENABLE_ROBOROCK = False
ENABLE_ANTIGRAVITY = False
ENABLE_CODEX = False
ENABLE_CLAUDE = False
ENABLE_SPOTIFY = False

# --- DISPLAY PANEL ---
# Which 10.85" panel is attached. Both are 1360x480 but use different
# controllers and are NOT interchangeable:
#   'BW' - 10.85inch e-Paper (black/white). Partial refresh, one frame a minute.
#   'G'  - 10.85inch e-Paper (G) (black/white/yellow/red). The driver HAT has a
#          round "G" sticker. No partial refresh: every frame is a ~20 s full
#          refresh, so it updates every REFRESH_INTERVAL_G seconds and the
#          panel deep-sleeps in between.
PANEL_TYPE = 'G'

# Which screen layout to draw: 1 = Display 1 (original), 2 = Display 2 (experimental).
# Override without editing this file: DISPLAY_LAYOUT=2 python3 main.py
DISPLAY_LAYOUT = int(os.environ.get('DISPLAY_LAYOUT', 1))

REFRESH_INTERVAL_BW = 60
REFRESH_INTERVAL_G = 300
# (G) panel: also refresh as soon as the Spotify track changes, but never sooner
# than SPOTIFY_MIN_GAP_S after the previous refresh (Waveshare recommends >= 180 s
# between refreshes on the color panels). Any refresh restarts the 300 s timer.
SPOTIFY_REFRESH_ON_CHANGE = True
SPOTIFY_MIN_GAP_S = 180

# --- WEATHER UNITS ---
TEMP_UNIT = 'F'          # 'F' (Fahrenheit) or 'C' (Celsius)
PRESSURE_UNIT = 'mmHg'   # 'mmHg', 'inHg' or 'hPa'
WIND_UNIT = 'mph'        # 'mph', 'kmh', 'kn' (knots) or 'ms' (m/s)
WIND_UNIT_LABELS = {'mph': 'mph', 'kmh': 'km/h', 'kn': 'kn', 'ms': 'm/s'}
RAIN_UNIT = 'in'         # 'in' or 'mm' (also picks mi or km for lightning distance)

# --- TEMPEST WEATHER STATION ---
# Listens for the Tempest hub's local UDP broadcasts (no token or internet
# needed; the hub must be on the same network as the Pi). While data is fresh,
# wind, humidity and UV come from the Tempest instead of Open-Meteo, and rain
# and lightning are shown next to the AQI.
ENABLE_TEMPEST = True
TEMPEST_UDP_PORT = 50222
TEMPEST_STALE_S = 300    # ignore Tempest data older than this
TEMPEST_RAIN_FILE = os.path.join(BASE_DIR, 'tempest_rain.json')  # keeps the 24 h rain total across restarts

# --- API ENDPOINTS ---
API_ENDPOINTS = {
    'weather': 'https://api.open-meteo.com/v1/forecast',
    'aqi': 'https://air-quality-api.open-meteo.com/v1/air-quality',
    'strava_token': 'https://www.strava.com/oauth/token',
    'strava_auth': 'https://www.strava.com/oauth/authorize',
    'strava_activities': 'https://www.strava.com/api/v3/athlete/activities',
    'btc': 'https://api.coingecko.com/api/v3/coins/bitcoin/market_chart',
    'eth': 'https://api.coingecko.com/api/v3/coins/ethereum/market_chart',
    'lastfm': 'http://ws.audioscrobbler.com/2.0/'
}

# --- CONFIGURATION ---
LOCATION_LAT = 44.8140857
LOCATION_LON = 20.3934271

PRINTER_CONF = {
    'IP': '192.168....',
    'SERIAL': '....',
    'ACCESS_CODE': '....'
}

ROBOROCK_CONF = {
    'EMAIL': 'your@email.com'
}

LASTFM_CONF = {
    'API_KEY': '...',
    'USERNAME': 'your_name'
}

# Spotify: if spotify_token.json exists (made by spotify_auth.py), the Spotify
# Web API is used directly; otherwise Last.fm (LASTFM_CONF) if configured.
SPOTIFY_TOKEN_FILE = os.path.join(BASE_DIR, 'spotify_token.json')
SPOTIFY_COVER_COLOR = True  # (G) panel: album cover in black/white/red/yellow; False = B/W

# EV via Smartcar (v3 API): enabled when smartcar.json exists (made by
# smartcar_setup.py). Shown in column 1's top widget whenever the printer is
# not actively printing.
SMARTCAR_FILE = os.path.join(BASE_DIR, 'smartcar.json')
SMARTCAR_POLL_S = 3600     # each poll is one API call; the plan caps calls per vehicle per month
CAR_NAME = 'HUMMER EV'
CAR_LOW_PCT = 20           # (G) panel: battery bar red at or below this
CAR_STALE_S = 6 * 3600     # hide the widget if no good reply for this long

# Work calendar (Display 2, column 1): a Google-Calendar-style day view.
# Read from the calendar's "Secret address in iCal format" (Google Calendar >
# Settings > the calendar > Integrate calendar), so the Pi needs no Google
# sign-in. Enabled when calendar.json exists (gitignored, keep it secret):
#   {"ics_url": "https://calendar.google.com/calendar/ical/.../basic.ics",
#    "self_email": "you@example.com"}
# self_email is optional: with it, meetings you declined are hidden and ones
# you have not accepted yet are drawn outlined instead of filled.
# Needs: pip3 install icalendar recurring-ical-events
CALENDAR_FILE = os.path.join(BASE_DIR, 'calendar.json')
CALENDAR_POLL_S = 600      # how often the feed is downloaded
CALENDAR_WINDOW_H = 5      # hours shown, starting at the current hour

STRAVA_CONF = {
    'TOKEN_FILE': os.path.join(BASE_DIR, 'strava_token.json')
}

# --- FILES & SCOPES ---
GMAIL_TOKEN_PATH = os.path.join(BASE_DIR, 'token.json')
ROBOROCK_TOKEN_FILE = os.path.join(BASE_DIR, 'roborock_session.pkl')
ROBOROCK_STATS_FILE = os.path.join(BASE_DIR, 'roborock_stats.json')
GMAIL_SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']

if os.path.exists(LIB_DIR):
    sys.path.append(LIB_DIR)

# --- GPIO PIN FACTORY ---
# Prefer the lgpio backend: the native/sysfs factory is broken on Raspberry Pi
# OS Bookworm (kernel 6.x) and fails to export the pins. If lgpio is not
# available (older OS images), fall back to gpiozero's default instead of
# hard-crashing on import.
#
# On import, lgpio creates its ".lgd-nfy*" notification pipe in the current
# working directory. Import from /tmp so it never depends on the permissions
# or location of the project directory, then restore the working directory.
_prev_cwd = os.getcwd()
try:
    os.chdir('/tmp')
    from gpiozero import Device
    from gpiozero.pins.lgpio import LGPIOFactory
    Device.pin_factory = LGPIOFactory()
except Exception as _e:
    print(f"lgpio pin factory unavailable ({_e}); using gpiozero default")
finally:
    os.chdir(_prev_cwd)

# Import only the driver for the attached panel: the B/W driver's epdconfig
# claims the GPIO pins on import, and the (G) driver drives them through
# Waveshare's own library. Not inside the try below, so a missing display
# library fails loudly instead of being swallowed.
if PANEL_TYPE == 'G':
    from waveshare_epd import epd10in85g as epd_driver
else:
    from waveshare_epd import epd10in85 as epd_driver

try:
    import bambulabs_api as bl
    from roborock.web_api import RoborockApiClient
    from roborock.devices.device_manager import create_device_manager, UserParams
except ImportError:
    pass

# --- LOGGING ---
logging.getLogger("bambulabs_api").setLevel(logging.CRITICAL)
logging.getLogger("urllib3").setLevel(logging.CRITICAL)
logging.getLogger("roborock").setLevel(logging.CRITICAL)
logging.getLogger("aiomqtt").setLevel(logging.CRITICAL)

logger = logging.getLogger()
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s', datefmt='%H:%M:%S')

console_handler = logging.StreamHandler()
console_handler.setFormatter(formatter)
file_handler = RotatingFileHandler(LOG_FILE, maxBytes=1 * 1024 * 1024, backupCount=1)
file_handler.setFormatter(formatter)

logger.handlers.clear()
logger.addHandler(console_handler)
logger.addHandler(file_handler)

# --- DRIVER DEBUG ---
# Set True to log every stage of the e-paper driver (SPI load per controller,
# refresh, and how long BUSY stays low) to pinpoint where a partial update
# stalls. Only raises the driver's own logger; the rest of the app stays INFO.
EPD_DEBUG = False
if EPD_DEBUG:
    logging.getLogger("waveshare_epd").setLevel(logging.DEBUG)

# --- PANEL RE-INIT STRATEGY ---
# The single-core Pi Zero 1 latches the panel BUSY line after the first partial
# update, so it needs a hardware reset (init_Part) before every frame. Faster
# multi-core boards (Zero 2 W, Pi 3/4/5) do not have this issue, so we skip the
# extra re-init there to avoid needless latency and ghosting. Detected by core
# count: Zero 1 = 1 core, everything newer = 4+.
PANEL_REINIT_EACH_FRAME = (os.cpu_count() or 1) < 2

icon_cache = {}
global_printer = None


class HardwareTimeoutError(Exception):
    pass


def timeout_handler(signum, frame):
    raise HardwareTimeoutError("Hardware Busy-Wait Timeout")


# --- ROBUST NETWORK MANAGER ---
class NetworkManager:
    def __init__(self):
        self.session = None
        self.create_session()

    def create_session(self):
        if self.session:
            try:
                self.session.close()
            except:
                pass
        gc.collect()
        self.session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=5, pool_maxsize=10,
            max_retries=requests.adapters.Retry(total=1, backoff_factor=0.5)
        )
        self.session.mount('http://', adapter)
        self.session.mount('https://', adapter)

    def get_json(self, url, headers=None, data=None, method='GET', timeout=10):
        try:
            if self.session is None: self.create_session()
            if method == 'POST':
                resp = self.session.post(url, headers=headers, data=data, timeout=timeout)
            else:
                resp = self.session.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            self.create_session()
            return None

    def get_image(self, url, timeout=15):
        try:
            if self.session is None: self.create_session()
            resp = self.session.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.content
        except Exception as e:
            self.create_session()
            return None


net = NetworkManager()


# --- GLOBAL DATA STORE ---
class DataStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.weather = {}
        self.aqi = 0
        self.strava = {
            'rides': 0, 'total_distance': 0,
            'rides_curr': 0, 'distance_curr': 0,
            'rides_prev': 0, 'distance_prev': 0,
            'bike_total': 0, 'hike_total': 0
        }
        self.printer = {'status': 'OFFLINE'}
        self.gmail_unread = 0
        # ok_time: last good Spotify/Last.fm reply. While recent, Spotify replaces the
        # Internet Quality widget.
        self.spotify = {'status': 'PAUSED', 'artist': '', 'track': '', 'cover': None,
                        'cover_url': '', 'ok_time': 0}
        self.claude = {'error': False, 'seven_day': {}}
        self.antigravity = {'error': False, 'models': []}
        self.codex = {'error': False, 'five_hour': {}, 'seven_day': {}}
        self.roborock = {
            'status': 'OFFLINE', 'battery': 0, 'is_cleaning': False,
            'current_area': 0.0, 'ref_area': 0.0, 'pct': 0.0, 'last_date': '-'
        }
        self.tempest = {'obs_time': 0}
        self.car = {'ok_time': 0}
        # events: dicts with title, start/end (epoch s), all_day, tentative
        self.calendar = {'events': [], 'ok_time': 0, 'error': ''}
        self.crypto = {'btc': 0, 'eth': 0, 'btc_hist': [], 'eth_hist': []}
        self.ping = {'current': None, 'history': deque(maxlen=50)}

        self.last_update = {
            'weather': 0, 'strava': 0, 'printer': 0, 'gmail': 0,
            'spotify': 0, 'crypto': 0, 'ping': 0,
            'claude': 0, 'antigravity': 0, 'codex': 0, 'car': 0
        }


data_store = DataStore()


# --- HELPERS ---
def ping_printer(ip):
    # Three probes, reachable if any answers: one lost packet (Wi-Fi power
    # save, a busy printer) must not flip the widget to OFFLINE.
    try:
        result = subprocess.run(
            ['ping', '-c', '3', '-i', '0.3', '-W', '1', ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
        return result.returncode == 0
    except:
        return False


def get_cached_icon(name, size, is_white=False):
    key = f"{name}_{size[0]}x{size[1]}_{'white' if is_white else 'black'}"
    if key not in icon_cache:
        path = os.path.join(ICON_DIR, f"{name}.bmp")
        if os.path.exists(path):
            try:
                with Image.open(path) as f_img:
                    img = f_img.convert("L").resize(size)
                    img = ImageOps.invert(img)
                    icon_cache[key] = img.convert("1")
            except:
                return None
        else:
            icon_cache[key] = None
    return icon_cache.get(key)


def time_until(iso_str):
    if not iso_str: return "N/A"
    try:
        # Handling the explicit +00:00 timezone format
        target = datetime.fromisoformat(iso_str.replace('Z', '+00:00'))
        now = datetime.now(timezone.utc)
        diff = target - now
        if diff.total_seconds() < 0: return "Resetting..."
        hours, rem = divmod(diff.total_seconds(), 3600)
        days, hours = divmod(hours, 24)
        if days > 0:
            return f"{int(days)}d {int(hours)}h"
        else:
            minutes = rem // 60
            return f"{int(hours)}h {int(minutes)}m"
    except Exception:
        return "N/A"


# --- AUTH & FETCH THREADS ---

def auth_claude():
    global ENABLE_CLAUDE
    if not ENABLE_CLAUDE: return
    try:
        import claude
        success = claude.interactive_auth()
        if not success:
            ENABLE_CLAUDE = False
            print("Claude widget is disabled.")
    except ImportError:
        print("claude.py not found. Claude widget disabled.")
        ENABLE_CLAUDE = False


def auth_codex():
    global ENABLE_CODEX
    if not ENABLE_CODEX: return
    # codex.py has no interactive login; it just needs a valid auth.json that
    # the user provides. Disable the widget if either file is missing.
    if not os.path.exists(os.path.join(BASE_DIR, 'codex.py')):
        print("codex.py not found. Codex widget disabled.")
        ENABLE_CODEX = False
        return
    if not os.path.exists(os.path.join(BASE_DIR, 'auth.json')):
        print("auth.json not found. Codex widget disabled.")
        ENABLE_CODEX = False


def auth_antigravity():
    global ENABLE_ANTIGRAVITY
    if not ENABLE_ANTIGRAVITY: return
    try:
        import antigravity
        success = antigravity.interactive_auth()
        if not success:
            ENABLE_ANTIGRAVITY = False
            print("Antigravity widget is disabled.")
    except ImportError:
        print("antigravity.py not found. Antigravity widget disabled.")
        ENABLE_ANTIGRAVITY = False


def auth_strava():
    global ENABLE_STRAVA
    if not ENABLE_STRAVA: return

    if os.path.exists(STRAVA_CONF['TOKEN_FILE']):
        return

    print("\n--- STRAVA CONFIGURATION REQUIRED ---")
    c_id = input("Enter Strava Client ID (or press Enter to disable): ").strip()
    if not c_id:
        print("Strava is disabled. Fallback widget (System Load) will be used.\n")
        ENABLE_STRAVA = False
        return

    c_secret = input("Enter Strava Client Secret: ").strip()

    auth_url = (
        f"{API_ENDPOINTS['strava_auth']}?"
        f"client_id={c_id}&"
        f"response_type=code&"
        f"redirect_uri=http://localhost&"
        f"approval_prompt=force&"
        f"scope=activity:read_all"
    )

    print("\n[!] To get a token with the correct permissions, open this link in your browser:\n")
    print(f"--> {auth_url} <--\n")
    print("Click 'Authorize'. You will be redirected to an empty/error page (localhost).")
    print("Look at the address bar. Copy the 'code' parameter.")

    code_input = input("Enter the 'code' from the URL (or paste the full URL): ").strip()

    if not code_input:
        print("Authorization cancelled. Strava is disabled.\n")
        ENABLE_STRAVA = False
        return

    if 'code=' in code_input:
        try:
            parsed = urllib.parse.urlparse(code_input)
            params = urllib.parse.parse_qs(parsed.query)
            code = params.get('code', [code_input])[0]
        except:
            code = code_input.split('code=')[1].split('&')[0]
    else:
        code = code_input

    print("Fetching Access Token...")
    data = {'client_id': c_id, 'client_secret': c_secret, 'code': code, 'grant_type': 'authorization_code'}

    try:
        resp = requests.post(API_ENDPOINTS['strava_token'], data=data)
        resp.raise_for_status()
        token_data = resp.json()
        token_data['client_id'] = c_id
        token_data['client_secret'] = c_secret

        with open(STRAVA_CONF['TOKEN_FILE'], 'w') as f:
            json.dump(token_data, f, indent=4)
        print("Strava Authorization Successful!\n")
    except Exception as e:
        print(f"Failed to fetch Strava tokens: {e}")
        ENABLE_STRAVA = False


def fetch_strava_data():
    if not os.path.exists(STRAVA_CONF['TOKEN_FILE']): return None
    with open(STRAVA_CONF['TOKEN_FILE'], 'r') as f:
        token_data = json.load(f)

    c_id = token_data.get('client_id')
    c_secret = token_data.get('client_secret')

    if time.time() > token_data.get('expires_at', 0):
        data = {'client_id': c_id, 'client_secret': c_secret, 'grant_type': 'refresh_token',
                'refresh_token': token_data.get('refresh_token')}
        new_token = net.get_json(API_ENDPOINTS['strava_token'], data=data, method='POST')
        if new_token and 'access_token' in new_token:
            new_token['client_id'] = c_id
            new_token['client_secret'] = c_secret
            token_data = new_token
            with open(STRAVA_CONF['TOKEN_FILE'], 'w') as f:
                json.dump(token_data, f, indent=4)
        else:
            return None

    access_token = token_data['access_token']

    now_year = datetime.now().year
    start_curr_ts = datetime(now_year, 1, 1).timestamp()
    start_prev_ts = datetime(now_year - 1, 1, 1).timestamp()
    end_prev_ts = datetime(now_year - 1, 12, 31, 23, 59, 59).timestamp()

    page = 1
    total_rides, total_dist = 0, 0
    rides_curr, dist_curr = 0, 0
    rides_prev, dist_prev = 0, 0
    bike_total, hike_total = 0, 0

    headers = {"Authorization": f"Bearer {access_token}"}

    while True:
        url = f"{API_ENDPOINTS['strava_activities']}?page={page}&per_page=100"
        activities = net.get_json(url, headers=headers)
        if not activities: break

        for act in activities:
            t = act.get('type')
            d = act.get('distance', 0)
            act_time = datetime.strptime(act['start_date'], "%Y-%m-%dT%H:%M:%SZ").timestamp()

            if t in ['Ride', 'VirtualRide', 'EBikeRide', 'GravelRide', 'MountainBikeRide']:
                total_rides += 1
                total_dist += d
                bike_total += d
                if act_time >= start_curr_ts:
                    rides_curr += 1
                    dist_curr += d
                elif start_prev_ts <= act_time <= end_prev_ts:
                    rides_prev += 1
                    dist_prev += d
            elif t in ['Hike', 'Walk']:
                hike_total += d

        if len(activities) < 100: break
        page += 1

    return {
        "rides": total_rides,
        "total_distance": round(total_dist / 1000, 1),
        "rides_curr": rides_curr,
        "distance_curr": round(dist_curr / 1000, 1),
        "rides_prev": rides_prev,
        "distance_prev": round(dist_prev / 1000, 1),
        "bike_total": round(bike_total / 1000, 1),
        "hike_total": round(hike_total / 1000, 1)
    }


def auth_roborock(email):
    global ENABLE_ROBOROCK
    if not ENABLE_ROBOROCK: return None

    if os.path.exists(ROBOROCK_TOKEN_FILE):
        try:
            with open(ROBOROCK_TOKEN_FILE, "rb") as f:
                return pickle.load(f)
        except:
            pass

    print("\n--- ROBOROCK AUTHORIZATION REQUIRED ---")

    async def _do_auth():
        web_api = RoborockApiClient(username=email)
        await web_api.request_code()
        code = input(f"Enter 6-digit Roborock auth code sent to {email} (or press Enter to disable): ").strip()
        if not code: return None
        user_data = await web_api.code_login(code)
        with open(ROBOROCK_TOKEN_FILE, "wb") as f: pickle.dump(user_data, f)
        print("Roborock Authorization Successful!\n")
        return user_data

    if sys.platform == "win32": asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    try:
        user_data = asyncio.run(_do_auth())
        if not user_data:
            print("Roborock is disabled. Fallback widget (Ping) will be used.\n")
            ENABLE_ROBOROCK = False
        return user_data
    except Exception as e:
        print(f"Failed to auth Roborock: {e}")
        ENABLE_ROBOROCK = False
        return None


def roborock_update_thread(user_data, email):
    if not ENABLE_ROBOROCK or not user_data: return

    async def _loop():
        ref_area, last_date = 0.0, "-"
        if os.path.exists(ROBOROCK_STATS_FILE):
            try:
                with open(ROBOROCK_STATS_FILE, "r") as f:
                    stats = json.load(f)
                    ref_area, last_date = stats.get("ref_area", 0.0), stats.get("last_date", "-")
            except:
                pass

        user_params = UserParams(username=email, user_data=user_data)
        device_manager = await create_device_manager(user_params)

        short_states = {
            5: "Clean", 6: "Return", 8: "Charge", 10: "Pause",
            17: "Spot", 18: "Room", 22: "Empty", 23: "Wash",
            26: "ToWash", 29: "Map"
        }

        while True:
            try:
                devices = await device_manager.get_devices()
                if devices and devices[0].v1_properties:
                    device = devices[0]
                    status_trait = device.v1_properties.status
                    await status_trait.refresh()
                    current_area = (status_trait.clean_area / 1000000) if status_trait.clean_area else 0

                    is_cleaning = status_trait.state in [5, 6, 10, 17, 18, 22, 23, 26, 29]
                    status_str = short_states.get(status_trait.state, f"S:{status_trait.state}")

                    if not is_cleaning and current_area > 0 and current_area != ref_area:
                        ref_area = current_area
                        last_date = datetime.now().strftime("%d %b %H:%M")
                        with open(ROBOROCK_STATS_FILE, "w") as f: json.dump(
                            {"ref_area": ref_area, "last_date": last_date}, f)

                    pct = (current_area / ref_area) * 100 if is_cleaning and ref_area > 0 else 0.0

                    with data_store.lock:
                        data_store.roborock = {
                            'status': status_str, 'battery': status_trait.battery,
                            'is_cleaning': is_cleaning, 'current_area': current_area,
                            'ref_area': ref_area, 'pct': pct, 'last_date': last_date
                        }
            except Exception as e:
                logging.error(f"Roborock error: {e}")
            await asyncio.sleep(60)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(_loop())


def update_data_thread():
    global global_printer

    if ENABLE_BAMBU:
        try:
            global_printer = bl.Printer(PRINTER_CONF['IP'], PRINTER_CONF['ACCESS_CODE'], PRINTER_CONF['SERIAL'])
        except Exception as e:
            logging.error(f"Bambu init error: {e}")
            global_printer = None

    is_connected = False
    printer_problem = None  # last logged reason the printer is offline

    while True:
        now = time.time()
        try:

            if now - data_store.last_update['weather'] > 600:
                weather_url = f"{API_ENDPOINTS['weather']}?latitude={LOCATION_LAT}&longitude={LOCATION_LON}&current=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,weather_code,is_day,uv_index&hourly=temperature_2m,precipitation_probability,weather_code,cloud_cover&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset&timezone=auto&forecast_days=5"
                if TEMP_UNIT == 'F':
                    weather_url += "&temperature_unit=fahrenheit"
                if WIND_UNIT != 'kmh':
                    weather_url += f"&wind_speed_unit={WIND_UNIT}"
                aqi_url = f"{API_ENDPOINTS['aqi']}?latitude={LOCATION_LAT}&longitude={LOCATION_LON}&current=european_aqi&timezone=auto"
                w_data = net.get_json(weather_url)
                a_data = net.get_json(aqi_url)
                with data_store.lock:
                    if w_data: data_store.weather = w_data
                    if a_data and 'current' in a_data: data_store.aqi = a_data['current'].get('european_aqi', 0)
                data_store.last_update['weather'] = now

            if ENABLE_STRAVA:
                if now - data_store.last_update['strava'] > 900:
                    s_data = fetch_strava_data()
                    if s_data:
                        with data_store.lock: data_store.strava = s_data
                    data_store.last_update['strava'] = now

            if ENABLE_BAMBU:
                update_interval = 5 if is_connected else 15
                if now - data_store.last_update['printer'] > update_interval:
                    is_alive = ping_printer(PRINTER_CONF['IP'])
                    problem = None
                    if is_alive:
                        try:
                            if not is_connected and global_printer:
                                # MQTT status only. Printer.connect() would also start
                                # the camera stream (continuous video over TLS), which
                                # the dashboard never uses and which saturates the Pi
                                # Zero's Wi-Fi: pings climbed past 1.5 s while printing.
                                if hasattr(global_printer, 'mqtt_start'):
                                    global_printer.mqtt_start()
                                else:
                                    global_printer.connect()
                                time.sleep(1)
                                is_connected = True
                            if global_printer:
                                status = global_printer.get_state()
                                if status and status != "UNKNOWN":
                                    with data_store.lock:
                                        data_store.printer = {
                                            'status': status,
                                            'percentage': global_printer.get_percentage(),
                                            'remaining_time': global_printer.get_time(),
                                            'layers': f"{global_printer.current_layer_num()}/{global_printer.total_layer_num()}"
                                        }
                            if global_printer is None:
                                problem = "printer client not created (see 'Bambu init error' above)"
                        except Exception as e:
                            problem = f"connect/state error: {e!r}"
                            is_connected = False
                            with data_store.lock:
                                data_store.printer['status'] = 'OFFLINE'
                            try:
                                if global_printer: global_printer.disconnect()
                            except:
                                pass
                    else:
                        problem = f"no ping reply from {PRINTER_CONF['IP']}"
                        if is_connected:
                            is_connected = False
                            try:
                                global_printer.disconnect()
                            except:
                                pass
                        with data_store.lock:
                            data_store.printer['status'] = 'OFFLINE'
                    if problem != printer_problem:
                        if problem:
                            logging.warning(f"Printer OFFLINE: {problem}")
                        else:
                            logging.info("Printer reachable again")
                        printer_problem = problem
                    data_store.last_update['printer'] = now
            else:
                if now - data_store.last_update['crypto'] > 600:
                    btc_url = f"{API_ENDPOINTS['btc']}?vs_currency=usd&days=7"
                    eth_url = f"{API_ENDPOINTS['eth']}?vs_currency=usd&days=7"
                    btc_data = net.get_json(btc_url)
                    eth_data = net.get_json(eth_url)
                    with data_store.lock:
                        if btc_data:
                            prices = [p[1] for p in btc_data.get('prices', [])]
                            if prices:
                                data_store.crypto['btc'] = int(prices[-1])
                                data_store.crypto['btc_hist'] = prices[::max(len(prices) // 50, 1)][:50]
                        if eth_data:
                            prices = [p[1] for p in eth_data.get('prices', [])]
                            if prices:
                                data_store.crypto['eth'] = int(prices[-1])
                                data_store.crypto['eth_hist'] = prices[::max(len(prices) // 50, 1)][:50]
                    data_store.last_update['crypto'] = now

            if not ENABLE_ROBOROCK and not ENABLE_ANTIGRAVITY:
                if now - data_store.last_update['ping'] > 20:
                    # A failed ping is recorded as None (shown as "no reply"), not
                    # 0 ms, so an outage can't pass for a perfect connection.
                    try:
                        # Three probes; "no reply" only if all are lost. Report
                        # the median so one stray packet doesn't decide the color.
                        out = subprocess.check_output(['ping', '-c', '3', '-i', '0.3', '-W', '2', '8.8.8.8'],
                                                      stderr=subprocess.STDOUT, timeout=10).decode('utf-8')
                        times = sorted(float(t.split(' ')[0]) for t in out.split('time=')[1:])
                        ms = round(times[len(times) // 2])
                        if len(times) < 3:
                            logging.info(f"Ping: {3 - len(times)} of 3 probes lost, median {ms} ms")
                    except subprocess.CalledProcessError as e:
                        logging.warning(f"Ping failed (rc={e.returncode}): {e.output.decode('utf-8', 'replace').strip()[-200:]}")
                        ms = None
                    except Exception as e:
                        logging.warning(f"Ping error: {e!r}")
                        ms = None
                    with data_store.lock:
                        data_store.ping['current'] = ms
                        data_store.ping['history'].append(ms)
                    data_store.last_update['ping'] = now

            if now - data_store.last_update['gmail'] > 300:
                try:
                    creds = None
                    if os.path.exists(GMAIL_TOKEN_PATH):
                        creds = Credentials.from_authorized_user_file(GMAIL_TOKEN_PATH, GMAIL_SCOPES)
                        if creds and creds.expired and creds.refresh_token:
                            creds.refresh(Request())
                            with open(GMAIL_TOKEN_PATH, 'w') as t: t.write(creds.to_json())
                    if creds and creds.valid:
                        service = build('gmail', 'v1', credentials=creds, cache_discovery=False)
                        label_info = service.users().labels().get(userId='me', id='INBOX').execute()
                        with data_store.lock: data_store.gmail_unread = label_info.get('messagesUnread', 0)
                except:
                    pass
                data_store.last_update['gmail'] = now

            # Claude Data Fetching (Run external script every 10 min)
            if ENABLE_CLAUDE and now - data_store.last_update['claude'] > 600:
                try:
                    subprocess.run([sys.executable, os.path.join(BASE_DIR, 'claude.py')], capture_output=True, timeout=30)
                    usage_path = os.path.join(BASE_DIR, 'usage.json')
                    if os.path.exists(usage_path):
                        with open(usage_path, 'r') as f:
                            usage_data = json.load(f)
                        with data_store.lock:
                            data_store.claude = usage_data
                            if "error" in usage_data and "seven_day" not in usage_data:
                                data_store.claude['error'] = True
                            else:
                                data_store.claude['error'] = False
                    else:
                        with data_store.lock:
                            data_store.claude['error'] = True
                except Exception as e:
                    logging.error(f"Claude update error: {e}")
                    with data_store.lock:
                        data_store.claude['error'] = True
                data_store.last_update['claude'] = now

            # Codex Data Fetching (Run external script every 10 min)
            if ENABLE_CODEX and now - data_store.last_update['codex'] > 600:
                try:
                    subprocess.run([sys.executable, os.path.join(BASE_DIR, 'codex.py'), '--once'],
                                   capture_output=True, timeout=30)
                    usage_path = os.path.join(BASE_DIR, 'codex_usage.json')
                    if os.path.exists(usage_path):
                        with open(usage_path, 'r') as f:
                            usage_data = json.load(f)
                        with data_store.lock:
                            data_store.codex = usage_data
                            # codex.py signals failure with utilization = -1.0 (not an
                            # "error" key like claude.py), so check both.
                            sd = usage_data.get('seven_day', {})
                            if usage_data.get('error') or 'seven_day' not in usage_data \
                                    or sd.get('utilization', -1) < 0:
                                data_store.codex['error'] = True
                            else:
                                data_store.codex['error'] = False
                    else:
                        with data_store.lock:
                            data_store.codex['error'] = True
                except Exception as e:
                    logging.error(f"Codex update error: {e}")
                    with data_store.lock:
                        data_store.codex['error'] = True
                data_store.last_update['codex'] = now

            if ENABLE_ANTIGRAVITY and now - data_store.last_update['antigravity'] > 60:
                try:
                    subprocess.run([sys.executable, os.path.join(BASE_DIR, 'antigravity.py')], capture_output=True, timeout=30)
                    limits_path = os.path.join(BASE_DIR, 'limits.json')
                    if os.path.exists(limits_path):
                        with open(limits_path, 'r', encoding='utf-8') as f:
                            limits_data = json.load(f)
                        with data_store.lock:
                            data_store.antigravity = limits_data
                            if "error" in limits_data:
                                data_store.antigravity['error'] = True
                            else:
                                data_store.antigravity['error'] = False
                    else:
                        with data_store.lock:
                            data_store.antigravity['error'] = True
                except Exception as e:
                    logging.error(f"Antigravity update error: {e}")
                    with data_store.lock:
                        data_store.antigravity['error'] = True
                data_store.last_update['antigravity'] = now

            if os.path.exists(SMARTCAR_FILE) and now - data_store.last_update['car'] > SMARTCAR_POLL_S:
                data_store.last_update['car'] = now
                try:
                    car = poll_smartcar()
                    if car is not None:
                        car['ok_time'] = now
                        with data_store.lock:
                            data_store.car = car
                except Exception:
                    logging.exception("Smartcar update error")

            if ENABLE_SPOTIFY and now - data_store.last_update['spotify'] > 20:
                data_store.last_update['spotify'] = now
                try:
                    if os.path.exists(SPOTIFY_TOKEN_FILE):
                        info = poll_spotify_api()
                    elif lastfm_configured():
                        info = poll_lastfm()
                    else:
                        info = None
                    if info is not None:
                        upd = {'ok_time': now, 'status': info['status'],
                               'artist': info['artist'], 'track': info['track']}
                        # Download the cover only when it changes.
                        if info['img_url'] != data_store.spotify.get('cover_url'):
                            cover = cover_rgb = None
                            img_bytes = net.get_image(info['img_url']) if info['img_url'] else None
                            if img_bytes:
                                src = Image.open(io.BytesIO(img_bytes)).convert("RGB").resize((120, 120), Image.LANCZOS)
                                g = ImageEnhance.Contrast(src.convert("L")).enhance(3.0)
                                cover = g.convert("1", dither=Image.NONE)
                                if PANEL_TYPE == 'G' and SPOTIFY_COVER_COLOR:
                                    cover_rgb = cover_to_panel_colors(src)
                            upd.update({'cover': cover, 'cover_rgb': cover_rgb, 'cover_url': info['img_url']})
                        with data_store.lock:
                            data_store.spotify.update(upd)
                except Exception:
                    logging.exception("Spotify update error")
        except Exception:
            # Never let one failing source kill the thread: every widget
            # (ping included) would silently freeze at its last value.
            logging.exception("Data update loop error")
            time.sleep(30)  # back off so a persistent error can't hammer the APIs

        gc.collect()
        time.sleep(1)


# --- WORK CALENDAR THREAD (Display 2) ---
def calendar_thread():
    """Download and parse the calendar feed on its own thread: a slow download
    (up to 30 s) plus the parse must not hold up ping, Spotify and the rest."""
    while True:
        now = time.time()
        events, err = None, ''
        if not os.path.exists(CALENDAR_FILE):
            err = "No calendar.json (see README)"
        else:
            try:
                events = fetch_calendar()
            except ImportError:
                err = "Missing Python packages:\nicalendar recurring-ical-events"
                logging.error("Calendar: pip3 install icalendar recurring-ical-events")
            except requests.RequestException as e:
                # Never log the exception text: it contains the secret feed URL.
                code = getattr(getattr(e, 'response', None), 'status_code', None)
                err = f"Calendar download failed{f' ({code})' if code else ''}"
                logging.error(f"Calendar: {type(e).__name__}{f' HTTP {code}' if code else ''}")
            except Exception as e:
                err = "Calendar error (see log)"
                logging.error(f"Calendar: parse error: {type(e).__name__}: {str(e)[:200]}")
        with data_store.lock:
            if events is not None:
                data_store.calendar = {'events': events, 'ok_time': now, 'error': ''}
            else:
                data_store.calendar['error'] = err
        if events is not None:
            logging.info(f"Calendar: {len(events)} events loaded in {time.time() - now:.1f} s")
        # Retry sooner after a failure.
        time.sleep(CALENDAR_POLL_S if events is not None else 60)


# --- TEMPEST UDP LISTENER ---
def load_rain_log():
    """Rainy minutes from the last 24 h saved by save_rain_log (empty if none)."""
    try:
        with open(TEMPEST_RAIN_FILE) as f:
            entries = json.load(f)
        cutoff = time.time() - 86400
        return deque((float(ts), float(mm)) for ts, mm in entries if float(ts) >= cutoff)
    except FileNotFoundError:
        return deque()
    except Exception as e:
        logging.warning(f"Tempest: ignoring unreadable {TEMPEST_RAIN_FILE}: {e}")
        return deque()


def save_rain_log(rain_log):
    """Write the rain log atomically (only called on rainy minutes)."""
    try:
        tmp = TEMPEST_RAIN_FILE + '.tmp'
        with open(tmp, 'w') as f:
            json.dump([[round(ts), mm] for ts, mm in rain_log], f)
        os.replace(tmp, TEMPEST_RAIN_FILE)
    except Exception as e:
        logging.warning(f"Tempest: could not save rain log: {e}")


def tempest_listener_thread():
    """Receive the Tempest hub's UDP broadcasts on the LAN.

    obs_st (every minute) carries wind, humidity, UV, rain over the last
    minute and lightning strikes in the last minute. Rain is summed here over
    the last 1 h and 24 h; the rainy minutes are saved to TEMPEST_RAIN_FILE so
    the totals survive a restart (rain while the Pi is off is missed). Strikes
    are summed over the last hour in memory only.
    evt_strike gives the distance of each strike, evt_precip the start of rain.
    Units on the wire: m/s, %, mm, km.
    """
    rain_log = load_rain_log()  # (received time, mm) for rainy minutes, last 24 h
    strike_log = deque()        # (received time, strikes in that minute)
    while True:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('', TEMPEST_UDP_PORT))
            sock.settimeout(180)
            logging.info(f"Tempest: listening for hub broadcasts on UDP {TEMPEST_UDP_PORT}")
            silent = False
            while True:
                try:
                    data, _ = sock.recvfrom(4096)
                except socket.timeout:
                    if not silent:
                        logging.warning("Tempest: no broadcast for 3 min (hub off, or on another network?)")
                        silent = True
                    continue
                try:
                    msg = json.loads(data)
                except ValueError:
                    continue
                now = time.time()
                mtype = msg.get('type')

                if mtype == 'obs_st' and msg.get('obs'):
                    if silent:
                        logging.info("Tempest: receiving again")
                        silent = False
                    ob = msg['obs'][0]
                    val = lambda i: ob[i] if len(ob) > i else None
                    rain_mm = val(12) or 0
                    strikes = val(15) or 0
                    strike_log.append((now, strikes))
                    while rain_log and rain_log[0][0] < now - 86400: rain_log.popleft()
                    if rain_mm > 0:
                        rain_log.append((now, rain_mm))
                        save_rain_log(rain_log)
                    while strike_log and strike_log[0][0] < now - 3600: strike_log.popleft()
                    with data_store.lock:
                        t = data_store.tempest
                        t.update({
                            'obs_time': now,
                            'wind_avg': val(2), 'wind_gust': val(3), 'wind_dir': val(4),
                            'humidity': val(8), 'uv': val(10),
                            'rain_min_mm': rain_mm, 'precip_type': val(13) or 0,
                            'rain_1h_mm': sum(r for ts, r in rain_log if ts >= now - 3600),
                            'rain_24h_mm': sum(r for _, r in rain_log),
                            'strikes_1h': sum(c for _, c in strike_log),
                        })
                        # evt_strike is more precise; fall back to the obs average.
                        if strikes and val(14) and now - t.get('last_strike_time', 0) > 120:
                            t['last_strike_time'] = now
                            t['last_strike_km'] = val(14)

                elif mtype == 'evt_strike' and msg.get('evt'):
                    with data_store.lock:
                        data_store.tempest['last_strike_time'] = now
                        data_store.tempest['last_strike_km'] = msg['evt'][1]

                elif mtype == 'evt_precip':
                    with data_store.lock:
                        data_store.tempest['rain_start'] = now
        except Exception:
            logging.exception("Tempest listener error")
            time.sleep(30)
        finally:
            if sock is not None:
                try: sock.close()
                except Exception: pass


def tempest_is_raining(t, now):
    return bool(t.get('rain_min_mm') or t.get('precip_type')
                or now - t.get('rain_start', 0) < 180)


def convert_wind(ms):
    """m/s (Tempest) -> WIND_UNIT."""
    return ms * {'mph': 2.23694, 'kmh': 3.6, 'kn': 1.94384}.get(WIND_UNIT, 1.0)


def format_rain(mm):
    return f"{mm / 25.4:.2f} in" if RAIN_UNIT == 'in' else f"{mm:.1f} mm"


def format_distance(km):
    return f"{km * 0.621371:.0f} mi" if RAIN_UNIT == 'in' else f"{km:.0f} km"


# --- GRAPHICS FUNCTIONS ---
def draw_icon(draw, x, y, name, size=(40, 40), is_white=False):
    icon = get_cached_icon(name, size, is_white)
    if icon:
        draw.bitmap((x, y), icon, fill=255 if is_white else 0)
    else:
        draw.rectangle((x, y, x + size[0], y + size[1]), outline=255 if is_white else 0)


def draw_sparkline(draw, x, y, data, max_items=50, width=400, height=60, color=0, style="bar"):
    if not data: return
    max_val = max(data) if max(data) > 0 else 1
    step = width / max(max_items - 1, 1)

    if style == "line":
        points = []
        for i, val in enumerate(data):
            px = x + i * step
            py = y + height - (val / max_val) * height
            points.append((px, py))
        if len(points) > 1: draw.line(points, fill=color, width=2)
    elif style == "bar":
        bar_w = max(int(step) - 1, 1)
        for i, val in enumerate(data):
            bh = int((val / max_val) * height)
            bx = x + i * step
            by = y + height - bh
            draw.rectangle((bx, by, bx + bar_w, y + height), fill=color)


# Claude usage bar colors on the 4-color (G) panel: yellow at >= 75 %, red at >= 90 %.
USAGE_WARN_PCT = 75
USAGE_CRIT_PCT = 90


def usage_bar_color(pct):
    """Return 'red', 'yellow' or None (stay black) for a usage percentage."""
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        return None
    if pct >= USAGE_CRIT_PCT: return 'red'
    if pct >= USAGE_WARN_PCT: return 'yellow'
    return None


# Claude pace check: compare usage with how much of the 7-day window has gone by.
# "Even pace" = elapsed fraction of the window (day 3 of 7 -> 42.9 %).
# Yellow when usage > 80 % of even pace, red when > 90 % of even pace.
CLAUDE_WINDOW_S = 7 * 24 * 3600
CLAUDE_SCOPED_MODELS = ('Fable',)  # per-model weekly limits to show under the 7-day bar
PACE_WARN_FRAC = 0.80
PACE_CRIT_FRAC = 0.90


def window_elapsed_pct(resets_at, window_s=CLAUDE_WINDOW_S):
    """Percent of the usage window elapsed (0-100), or None if unknown."""
    if not resets_at:
        return None
    try:
        reset = datetime.fromisoformat(resets_at.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    left = (reset - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(100.0, 100.0 * (window_s - left) / window_s))


def usage_pace_color(pct, elapsed_pct):
    """'red' / 'yellow' / None: usage measured against even pace for the window.

    Falls back to the absolute 75/90 % thresholds when the reset time is unknown.
    """
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        return None
    if elapsed_pct is None:
        return usage_bar_color(pct)
    if pct >= 100 or pct > PACE_CRIT_FRAC * elapsed_pct: return 'red'
    if pct > PACE_WARN_FRAC * elapsed_pct: return 'yellow'
    return None


def format_pressure(hpa):
    """Format a pressure reading (Open-Meteo returns hPa) in PRESSURE_UNIT."""
    if PRESSURE_UNIT == 'mmHg':
        return f"{hpa * 0.750062:.0f} mmHg"
    if PRESSURE_UNIT == 'inHg':
        return f"{hpa * 0.0295300:.2f} inHg"
    return f"{hpa} hPa"


# Internet ping color on the (G) panel: red above 50 ms or when the ping
# fails, black otherwise. Applies to each history bar and the current text.
PING_BAD_MS = 50


def ping_color(ms):
    """Return 'red' or None (stay black) for a ping result (None = failed)."""
    if ms is None or ms > PING_BAD_MS: return 'red'
    return None


def draw_ping_bars(draw, x, y, data, overlays, max_items=50, width=400, height=40):
    """Bar graph of ping history. A failed ping (None) is a full-height bar.
    Bars over the thresholds are queued in overlays for coloring."""
    if not data: return
    vals = [v for v in data if v is not None]
    max_val = max(max(vals) if vals else 0, 1)
    step = width / max(max_items - 1, 1)
    bar_w = max(int(step) - 1, 1)
    for i, val in enumerate(data):
        bh = height if val is None else int((val / max_val) * height)
        bx = x + i * step
        rect = (bx, y + height - bh, bx + bar_w, y + height)
        draw.rectangle(rect, fill=0)
        color = ping_color(val)
        if color and bh > 0: overlays.append(('rect', rect, color))


# Approximate ink colors of the (G) panel. Dithering against these (rather than
# pure RGB) matches what the eye sees; the result is drawn in the pure palette.
_INK_RGB = [(25, 25, 25), (225, 225, 215), (225, 200, 0), (180, 30, 30)]
_PURE_RGB = [(0, 0, 0), (255, 255, 255), (255, 255, 0), (255, 0, 0)]
_ink_pal = Image.new('P', (1, 1))
_ink_pal.putpalette(sum(_INK_RGB, ()) + (0, 0, 0) * 252)


def cover_to_panel_colors(src):
    """Album cover -> RGB image using only black/white/yellow/red.

    Saturated areas are Floyd-Steinberg dithered in all four colors; neutral
    areas (grays, cream, pastels) are dithered in black and white only, with
    near-white pushed to white, so they don't get red/yellow speckle.
    """
    sat = src.convert('HSV').split()[1].filter(ImageFilter.GaussianBlur(1.2))
    q = ImageEnhance.Color(src).enhance(1.3).quantize(palette=_ink_pal, dither=Image.FLOYDSTEINBERG)
    q.putpalette(sum(_PURE_RGB, ()) + (0, 0, 0) * 252)
    color = q.convert('RGB')
    lv = lambda v: 0 if v <= 50 else 255 if v >= 195 else int((v - 50) * 255 / 145)
    bw = src.convert('L').point(lv).convert('1', dither=Image.FLOYDSTEINBERG).convert('RGB')
    return Image.composite(color, bw, sat.point(lambda v: 255 if v > 90 else 0))


_smartcar = {'cfg': None, 'token': None, 'expires': 0}


def smartcar_token():
    """Smartcar v3 application token (client credentials), cached until expiry."""
    if _smartcar['cfg'] is None:
        with open(SMARTCAR_FILE) as f:
            _smartcar['cfg'] = json.load(f)
    cfg = _smartcar['cfg']
    if _smartcar['token'] and time.time() < _smartcar['expires']:
        return _smartcar['token']
    url = 'https://iam.smartcar.com/oauth2/token'
    resp = requests.post(url, timeout=15, auth=(cfg['client_id'], cfg['client_secret']),
                         data={'grant_type': 'client_credentials'})
    if resp.status_code in (400, 401):  # some servers want the credentials in the body
        resp = requests.post(url, timeout=15, data={
            'grant_type': 'client_credentials',
            'client_id': cfg['client_id'], 'client_secret': cfg['client_secret']})
    if resp.status_code != 200:
        logging.warning(f"Smartcar: token request failed ({resp.status_code}): {resp.text[:200]}")
        return None
    tok = resp.json()
    _smartcar['token'] = tok['access_token']
    _smartcar['expires'] = time.time() + tok.get('expires_in', 3600) - 120
    return _smartcar['token']


def parse_smartcar_signals(payload):
    """Signals response -> {'soc', 'range_mi', 'charging', 'plugged', 'full_in_min',
    'status', 'updated'} (None where unavailable)."""
    sig, updated = {}, None
    for d in payload.get('data', []):
        a = d.get('attributes', {})
        if (a.get('status') or {}).get('value', 'SUCCESS') != 'SUCCESS':
            continue
        sig[a.get('code')] = a.get('body') or {}
        t = (d.get('meta') or {}).get('oemUpdatedAt')
        if t and a.get('code') == 'tractionbattery-stateofcharge':
            updated = t
    val = lambda code: sig.get(code, {}).get('value')
    rng = sig.get('tractionbattery-range', {})
    range_mi = None
    if rng.get('value') is not None:
        range_mi = rng['value'] / 1.609344 if rng.get('unit', 'km') == 'km' else rng['value']
    return {'soc': val('tractionbattery-stateofcharge'), 'range_mi': range_mi,
            'charging': val('charge-ischarging'), 'plugged': val('charge-ischargingcableconnected'),
            'full_in_min': val('charge-timetocomplete'),
            'status': val('charge-detailedchargingstatus'), 'updated': updated}


def poll_smartcar():
    token = smartcar_token()
    if not token:
        return None
    cfg = _smartcar['cfg']
    resp = requests.get(f"https://vehicle.api.smartcar.com/v3/vehicles/{cfg['vehicle_id']}/signals",
                        headers={'Authorization': f'Bearer {token}', 'sc-user-id': cfg['user_id']},
                        timeout=20)
    if resp.status_code == 401:
        _smartcar['token'] = None
    if resp.status_code != 200:
        logging.warning(f"Smartcar: signals request failed ({resp.status_code}): {resp.text[:200]}")
        return None
    car = parse_smartcar_signals(resp.json())
    if car['soc'] is None:
        logging.warning("Smartcar: no state of charge in the signals response")
        return None
    return car


def _ics_keep(ev, day0, day1):
    """Could this VEVENT (unfolded text) have an occurrence between day0 and
    day1 (YYYYMMDD strings, compared as text)?"""
    rr = re.search(r'^RRULE:(.*)$', ev, re.M)
    if rr:
        until = re.search(r'UNTIL=(\d{8})', rr.group(1))
        return not until or until.group(1) >= day0
    if re.search(r'^RDATE', ev, re.M):
        return True
    def day(key):
        m = re.search(rf'^{key}[;:][^\n]*?(\d{{8}})', ev, re.M)
        return m.group(1) if m else None
    start, end, rid = day('DTSTART'), day('DTEND'), day('RECURRENCE-ID')
    if rid and day0 <= rid <= day1:
        return True
    return bool(start) and start <= day1 and (end or start) >= day0


def ics_prefilter(text, day0, day1):
    """Drop VEVENTs that cannot touch [day0, day1]. A Google feed holds years
    of meetings; parsing all of it every poll is slow on the Pi Zero."""
    text = re.sub(r'\n[ \t]', '', text.replace('\r\n', '\n'))   # unfold lines
    out, pos = [], 0
    for m in re.finditer(r'^BEGIN:VEVENT\n.*?^END:VEVENT\n?', text, re.S | re.M):
        out.append(text[pos:m.start()])
        if _ics_keep(m.group(0), day0, day1):
            out.append(m.group(0))
        pos = m.end()
    out.append(text[pos:])
    return ''.join(out)


def fetch_calendar():
    """Today's and the next two days' events from the iCal feed in
    CALENDAR_FILE, sorted by start. Raises on any failure."""
    import icalendar
    import recurring_ical_events
    with open(CALENDAR_FILE) as f:
        cfg = json.load(f)
    resp = requests.get(cfg['ics_url'], timeout=30)
    resp.raise_for_status()
    tz = datetime.now().astimezone().tzinfo
    today = datetime.now().date()
    day0 = (today - timedelta(days=1)).strftime('%Y%m%d')
    day1 = (today + timedelta(days=4)).strftime('%Y%m%d')
    cal = icalendar.Calendar.from_ical(ics_prefilter(resp.text, day0, day1))
    win0 = datetime.combine(today, dtime.min).replace(tzinfo=tz)
    me = (cfg.get('self_email') or '').strip().lower()

    def as_local(v):
        if hasattr(v, 'hour'):
            return v.astimezone(tz) if v.tzinfo else v.replace(tzinfo=tz)
        return datetime.combine(v, dtime.min).replace(tzinfo=tz)   # all-day date

    events = []
    for ev in recurring_ical_events.of(cal).between(win0, win0 + timedelta(days=3)):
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
    return events


def fmt_minutes(m):
    m = int(round(m))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def draw_battery(draw, x, y, w, h, pct, charging, overlays, color=None):
    """Upright battery glyph filled to pct, with a lightning bolt while charging."""
    nub_w, nub_h = w // 3, 5
    draw.rectangle((x + (w - nub_w) // 2, y, x + (w + nub_w) // 2, y + nub_h), fill=0)
    body = (x, y + nub_h, x + w, y + h)
    draw.rectangle(body, outline=0, width=3)
    inner_h = h - nub_h - 8
    fill_h = int(inner_h * max(0, min(pct, 100)) / 100)
    if fill_h > 0:
        rect = (x + 4, y + h - 4 - fill_h, x + w - 4, y + h - 4)
        draw.rectangle(rect, fill=0)
        if color: overlays.append(('rect', rect, color))
    if charging:
        cx, cy = x + w / 2, y + nub_h + (h - nub_h) / 2
        bolt = [(cx + 4, cy - 17), (cx - 9, cy + 3), (cx - 1, cy + 3),
                (cx - 4, cy + 17), (cx + 9, cy - 3), (cx + 1, cy - 3)]
        draw.polygon(bolt, fill=255, outline=0)
        overlays.append(('poly', bolt, 'yellow'))


_spotify_tok = {}


def spotify_access_token():
    """Return a valid Spotify access token, refreshing (and saving) as needed."""
    global _spotify_tok
    if not _spotify_tok:
        with open(SPOTIFY_TOKEN_FILE) as f:
            _spotify_tok = json.load(f)
    if time.time() < _spotify_tok.get('expires_at', 0):
        return _spotify_tok['access_token']
    resp = requests.post('https://accounts.spotify.com/api/token', timeout=10,
                         auth=(_spotify_tok['client_id'], _spotify_tok['client_secret']),
                         data={'grant_type': 'refresh_token',
                               'refresh_token': _spotify_tok['refresh_token']})
    if resp.status_code != 200:
        logging.warning(f"Spotify: token refresh failed ({resp.status_code}): {resp.text[:200]}")
        return None
    tok = resp.json()
    _spotify_tok['access_token'] = tok['access_token']
    _spotify_tok['expires_at'] = time.time() + tok.get('expires_in', 3600) - 60
    if tok.get('refresh_token'):  # Spotify may rotate it
        _spotify_tok['refresh_token'] = tok['refresh_token']
    tmp = SPOTIFY_TOKEN_FILE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(_spotify_tok, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, SPOTIFY_TOKEN_FILE)
    return _spotify_tok['access_token']


def _spotify_track_info(item, playing):
    """Normalize a Spotify track/episode object for the widget."""
    if item.get('type') == 'episode':
        artist = item.get('show', {}).get('name', '')
        images = item.get('images') or item.get('show', {}).get('images', [])
    else:
        artist = ', '.join(a.get('name', '') for a in item.get('artists', []))
        images = item.get('album', {}).get('images', [])
    # Smallest image that is still at least 120 px (Spotify lists largest first).
    big_enough = [i for i in images if (i.get('width') or 0) >= 120]
    img_url = (big_enough[-1] if big_enough else images[0])['url'] if images else ''
    return {'status': 'PLAYING' if playing else 'PAUSED', 'artist': artist,
            'track': item.get('name', ''), 'img_url': img_url}


def poll_spotify_api():
    """Now playing (or last played) from the Spotify Web API; None on failure."""
    token = spotify_access_token()
    if not token:
        return None
    hdr = {'Authorization': f'Bearer {token}'}
    r = requests.get('https://api.spotify.com/v1/me/player/currently-playing', headers=hdr,
                     params={'additional_types': 'track,episode'}, timeout=10)
    if r.status_code == 200 and r.content:
        cur = r.json()
        if cur.get('item'):
            return _spotify_track_info(cur['item'], cur.get('is_playing', False))
    elif r.status_code not in (200, 204):
        logging.warning(f"Spotify: currently-playing HTTP {r.status_code}: {r.text[:200]}")
        if r.status_code == 401:
            _spotify_tok['expires_at'] = 0  # force a refresh next time
        return None
    # Nothing playing: show the last played track.
    r = requests.get('https://api.spotify.com/v1/me/player/recently-played', headers=hdr,
                     params={'limit': 1}, timeout=10)
    if r.status_code != 200:
        logging.warning(f"Spotify: recently-played HTTP {r.status_code}: {r.text[:200]}")
        return None
    items = r.json().get('items', [])
    if not items:
        return {'status': 'PAUSED', 'artist': '', 'track': '', 'img_url': ''}
    return _spotify_track_info(items[0]['track'], False)


def poll_lastfm():
    """Now playing (or last played) from Last.fm; None on failure."""
    url = f"{API_ENDPOINTS['lastfm']}?method=user.getrecenttracks&user={LASTFM_CONF['USERNAME']}&api_key={LASTFM_CONF['API_KEY']}&format=json&limit=2&rnd={int(time.time())}"
    s_data = net.get_json(url, timeout=5)
    if not s_data or 'recenttracks' not in s_data:
        if s_data and 'error' in s_data:
            logging.warning(f"Last.fm: {s_data.get('message', s_data['error'])}")
        return None
    tracks = s_data['recenttracks'].get('track', [])
    if isinstance(tracks, dict): tracks = [tracks]
    if not tracks:
        return {'status': 'PAUSED', 'artist': '', 'track': '', 'img_url': ''}
    t0 = tracks[0]
    return {'status': 'PLAYING' if t0.get('@attr', {}).get('nowplaying') == 'true' else 'PAUSED',
            'artist': t0.get('artist', {}).get('#text', ''), 'track': t0.get('name', ''),
            'img_url': next((i.get('#text', '') for i in t0.get('image', [])
                             if i.get('size') == 'extralarge'), '')}


def lastfm_configured():
    """False while LASTFM_CONF still holds the placeholder values."""
    return LASTFM_CONF.get('API_KEY') not in ('', '...') and \
        LASTFM_CONF.get('USERNAME') not in ('', 'your_name')


SPOTIFY_STALE_S = 300  # fall back to Internet Quality after 5 min without a reply


def spotify_connected(sp, now):
    return ENABLE_SPOTIFY and now - sp.get('ok_time', 0) < SPOTIFY_STALE_S


def ellipsize(text, font, max_width):
    """Trim text with '...' so it fits max_width."""
    if text_width(font, text) <= max_width: return text
    while text and text_width(font, text + '...') > max_width:
        text = text[:-1]
    return text.rstrip() + '...'


def text_width(font, text):
    try:
        return font.getlength(text)
    except AttributeError:  # Pillow < 8
        return font.getsize(text)[0]


def fit_font(fonts, text, max_width, sizes=('35', '32', '28', '24', '20')):
    """Return (size_key, font) for the largest listed size whose text fits max_width."""
    for key in sizes:
        if text_width(fonts[key], text) <= max_width:
            return key, fonts[key]
    return sizes[-1], fonts[sizes[-1]]


def draw_centered(draw, cx, y, text, font, fill=0):
    draw.text((cx - text_width(font, text) / 2, y), text, font=font, fill=fill)


# Clock color on the (G) panel: yellow for about an hour around sunrise and
# sunset (TWILIGHT_HALF_MIN either side), red in daylight, black at night.
CLOCK_DAYLIGHT_COLORS = True
TWILIGHT_HALF_MIN = 30
CLOCK_YELLOW_OUTLINE_PX = 2  # black border inside yellow digits (yellow is faint); 0 = none


def clock_color(dt, weather):
    """'yellow' / 'red' / None for local time dt, from Open-Meteo sunrise/sunset."""
    try:
        daily = weather['daily']
        i = daily['time'].index(dt.strftime('%Y-%m-%d'))
        rise = datetime.fromisoformat(daily['sunrise'][i])
        sset = datetime.fromisoformat(daily['sunset'][i])
    except (KeyError, ValueError, IndexError, TypeError):
        # No sunrise/sunset yet: day/night from current conditions only.
        return 'red' if weather.get('current', {}).get('is_day') else None
    half = TWILIGHT_HALF_MIN * 60
    t = dt.replace(tzinfo=None)
    if abs((t - rise).total_seconds()) <= half or abs((t - sset).total_seconds()) <= half:
        return 'yellow'
    if rise < t < sset:
        return 'red'
    return None


def spotify_track_key():
    """(artist, track) currently known, or None when Spotify isn't connected."""
    with data_store.lock:
        sp = dict(data_store.spotify)
    if not spotify_connected(sp, time.time()) or not (sp.get('artist') or sp.get('track')):
        return None
    return (sp.get('artist'), sp.get('track'))


def draw_clock(draw, box, text, font, overlays, color=None, outline=0):
    """Draw the time centered in box (x0, y0, x1, y1) with the font's own
    (proportional) digit widths. A space is a narrow gap (used between hours
    and minutes instead of a colon). Centering uses the inked width, so the
    time is visually centered whatever the digits."""
    x0, y0, x1, y1 = box
    gap = 0.3 * max(text_width(font, c) for c in '0123456789')
    # Pen positions for each character.
    pos, x = [], 0.0
    for c in text:
        if c == ' ':
            x += gap
            continue
        pos.append((c, x))
        x += text_width(font, c)
    left = min(px + font.getbbox(c)[0] for c, px in pos)
    right = max(px + font.getbbox(c)[2] for c, px in pos)
    top, bottom = font.getbbox('0')[1], font.getbbox('0')[3]
    y = round(y0 + ((y1 - y0) - (bottom - top)) / 2 - top)
    dx = x0 + ((x1 - x0) - (right - left)) / 2 - left
    for c, px in pos:
        cx = round(dx + px)
        draw.text((cx, y), c, font=font, fill=0)
        if color:
            overlays.append(('text', (cx, y), c, font, color, outline))


def draw_calendar_day(draw, box, cal, fonts, overlays):
    """Google-Calendar-style day view in box: a header (date, next meeting),
    any all-day events, then CALENDAR_WINDOW_H hours from the current hour.
    Accepted meetings that have not ended are yellow; past ones are white;
    ones not yet accepted are white with a heavier outline. A red line marks now."""
    x0, y0, x1, y1 = box
    now = datetime.now()
    now_ts = now.timestamp()
    events = cal.get('events', [])
    timed = [e for e in events if not e['all_day']]

    # Header: date on the left, next meeting (or a status) on the right.
    date_txt = now.strftime('%a %d %b').upper()
    draw.text((x0, y0), date_txt, font=fonts['20'], fill=0)
    rw = x1 - x0 - text_width(fonts['20'], date_txt) - 16
    if cal.get('error') and not cal.get('ok_time'):
        right, rfont = "", fonts['20']   # the error is shown in the grid below
    else:
        rfont = fonts['20']
        nxt = next((e for e in timed if e['start'] > now_ts), None)
        if cal.get('ok_time') and now_ts - cal['ok_time'] > 3 * CALENDAR_POLL_S:
            right = f"Calendar as of {datetime.fromtimestamp(cal['ok_time']):%H%M}"
        elif nxt is None:
            right = "No more meetings"
        else:
            st = datetime.fromtimestamp(nxt['start'])
            mins = (nxt['start'] - now_ts) / 60
            if st.date() != now.date():
                when = f" {st:%a %H%M}"
            elif mins < 120:
                when = f" in {fmt_minutes(max(1, mins))}"
            else:
                when = f" at {st:%H%M}"
            room = rw - text_width(rfont, "Next: " + when)
            right = "Next: " + ellipsize(nxt['title'], rfont, room) + when
        right = ellipsize(right, rfont, rw)
    draw.text((x1 - text_width(rfont, right), y0), right, font=rfont, fill=0)
    ty0 = y0 + 30

    # All-day events today: one banner line.
    day_start = datetime.combine(now.date(), dtime.min).timestamp()
    all_day = [e for e in events if e['all_day'] and e['start'] < day_start + 86400 and e['end'] > day_start]
    if all_day:
        rect = (x0 + 60, ty0, x1, ty0 + 24)
        draw.rounded_rectangle(rect, radius=6, fill=255, outline=0)
        overlays.append(('fill_white', rect, 'yellow', 6, []))
        txt = ellipsize(" | ".join(e['title'] for e in all_day), fonts['18'], rect[2] - rect[0] - 12)
        draw.text((rect[0] + 6, ty0 + 1), txt, font=fonts['18'], fill=0)
        ty0 += 30

    # Hour grid.
    win0 = now.replace(minute=0, second=0, microsecond=0).timestamp()
    win1 = win0 + CALENDAR_WINDOW_H * 3600
    ph = (y1 - ty0) / CALENDAR_WINDOW_H
    gx = x0 + 60
    for k in range(CALENDAR_WINDOW_H):
        y = ty0 + k * ph
        lab = datetime.fromtimestamp(win0 + k * 3600).strftime('%H00')
        draw.text((gx - 6 - text_width(fonts['18'], lab), y if k == 0 else y - 9), lab, font=fonts['18'], fill=0)
        draw.line((gx, y, x1, y), fill=0)
    draw.line((gx, ty0, gx, y1), fill=0)

    def ypos(t):
        return ty0 + (min(max(t, win0), win1) - win0) / 3600 * ph

    # Meetings: one that starts while another is running is indented, so
    # both stay visible (as in Google Calendar).
    vis = [e for e in timed if e['end'] > win0 and e['start'] < win1]
    rects = []
    for i, e in enumerate(vis):
        depth = min(2, sum(1 for p in vis[:i] if p['start'] <= e['start'] < p['end']))
        ya, yb = ypos(e['start']), ypos(e['end'])
        yb = max(yb, ya + 16)
        rects.append((round(gx + 4 + depth * (x1 - gx) * 0.4), round(ya + 1), x1, round(yb - 2)))
    for i, e in enumerate(vis):
        rect = rects[i]
        ex0, ya, ex1, yb = rect
        draw.rounded_rectangle(rect, radius=6, fill=255, outline=0, width=2 if e['tentative'] else 1)
        if not e['tentative'] and e['end'] > now_ts:
            # Yellow only where no later (overlapping) block is drawn on top.
            holes = [r for r in rects[i + 1:] if r[0] < ex1 and r[2] > ex0 and r[1] < yb and r[3] > ya]
            overlays.append(('fill_white', rect, 'yellow', 6, holes))
        iw = ex1 - ex0 - 12
        h = yb - ya
        span = f"{datetime.fromtimestamp(e['start']):%H%M} - {datetime.fromtimestamp(e['end']):%H%M}"
        if h >= 42:
            draw.text((ex0 + 6, ya + 2), ellipsize(e['title'], fonts['20'], iw), font=fonts['20'], fill=0)
            draw.text((ex0 + 6, ya + 23), span, font=fonts['18'], fill=0)
        else:
            f = fonts['20'] if h >= 24 else fonts['18'] if h >= 18 else fonts['16']
            txt = ellipsize(f"{e['title']}, {datetime.fromtimestamp(e['start']):%H%M}", f, iw)
            cap = f.getbbox('H')   # center the capitals in the block
            draw.text((ex0 + 6, round(ya + (h - (cap[3] - cap[1])) / 2 - cap[1])), txt, font=f, fill=0)

    if not cal.get('ok_time') and not vis:
        msg = cal.get('error') or "Waiting for calendar..."
        for i, ln in enumerate(msg.split('\n')[:2]):
            draw.text((gx + 10, ty0 + ph + 8 + i * 24), ellipsize(ln, fonts['20'], x1 - gx - 14), font=fonts['20'], fill=0)

    # Now: red line with a dot on the left.
    yn = round(ypos(now_ts))
    line = (gx, yn - 1, x1, yn + 1)
    dot = (gx - 6, yn - 6, gx + 6, yn + 6)
    draw.rectangle(line, fill=0)
    draw.ellipse(dot, fill=0)
    overlays.append(('rect', line, 'red'))
    overlays.append(('ellipse', dot, 'red'))


def get_weather_icon(code, is_day=1):
    if code == 0:
        return "icon_sun" if is_day else "icon_moon"
    elif code in [1, 2]:
        return "icon_partly-cloudy-day"
    elif code == 3:
        return "icon_clouds"
    elif code in [45, 48]:
        return "icon_wind"
    elif code in [51, 53, 55, 61, 63, 65, 80, 81, 82]:
        return "icon_rain"
    elif code in [71, 73, 75, 85, 86]:
        return "icon_snow"
    elif code in [95, 96, 99]:
        return "icon_cloud-lightning"
    return "icon_sun"


# --- DISPLAY 1: the original layout (saved; select with DISPLAY_LAYOUT = 1) ---
def render_display_1(epd, fonts):
    Himage = Image.new('1', (epd.width, epd.height), 255)
    draw = ImageDraw.Draw(Himage)
    # Painted in color after the 1-bit render (G panel only):
    #   ('rect', rect, color), ('poly', points, color), ('text', xy, text, font, color[, outline_px])
    #   or ('image', xy, rgb_image)
    # Text is recolored through a 1-bit mask of the glyphs (no anti-aliased edges);
    # outline_px leaves a black border of that width inside each stroke.
    color_overlays = []

    if not data_store.lock.acquire(timeout=2.0): return Himage
    try:
        weather = data_store.weather.copy()
        aqi = data_store.aqi
        strava = data_store.strava.copy()
        printer = data_store.printer.copy()
        car = data_store.car.copy()
        rob = data_store.roborock.copy()
        gmail_unread = data_store.gmail_unread
        spotify = data_store.spotify.copy()
        claude = data_store.claude.copy()
        antigravity = data_store.antigravity.copy()
        codex = data_store.codex.copy()
        tempest = data_store.tempest.copy()
        crypto = data_store.crypto.copy()
        ping = data_store.ping.copy()
    finally:
        data_store.lock.release()

    col_w = epd.width // 3

    # --- COLUMN 1 (Widgets) ---
    col1_x = 20

    # Widget 1: Strava or 5-day forecast
    y1 = 20
    if ENABLE_STRAVA:
        draw_icon(draw, col1_x, y1, "icon_strava", (60, 60))
        draw.text((col1_x + 70, y1), "STRAVA STATS", font=fonts['28'], fill=0)

        now_y = datetime.now().year
        draw.text((col1_x + 70, y1 + 35),
                  f"{now_y}: {strava.get('distance_curr', 0)} km | {now_y - 1}: {strava.get('distance_prev', 0)} km",
                  font=fonts['20'], fill=0)
        draw.text((col1_x + 70, y1 + 60),
                  f"Total: {strava.get('total_distance', 0)} km | {strava.get('rides', 0)} acts", font=fonts['20'],
                  fill=0)

        draw_icon(draw, col1_x + 70, y1 + 85, "icon_bike", (30, 30))
        draw.text((col1_x + 105, y1 + 90), f"{strava.get('bike_total', 0)} km", font=fonts['20'], fill=0)

        draw_icon(draw, col1_x + 220, y1 + 85, "icon_hike", (30, 30))
        draw.text((col1_x + 255, y1 + 90), f"{strava.get('hike_total', 0)} km", font=fonts['20'], fill=0)

    else:
        # 5-day forecast: today plus the next four days (Open-Meteo daily).
        daily = weather.get('daily', {})
        d_times = daily.get('time', [])
        d_codes = daily.get('weather_code', [])
        d_max = daily.get('temperature_2m_max', [])
        d_min = daily.get('temperature_2m_min', [])
        n_days = min(5, len(d_times), len(d_codes), len(d_max), len(d_min))
        if n_days == 0:
            draw.text((col1_x, y1), "5-DAY FORECAST", font=fonts['28'], fill=0)
            draw.text((col1_x, y1 + 45), "Waiting for data...", font=fonts['20'], fill=0)
        slot_w = (col_w - 20 - col1_x) / 5
        for i in range(n_days):
            scx = col1_x + i * slot_w + slot_w / 2
            try:
                label = "Today" if i == 0 else datetime.strptime(d_times[i], "%Y-%m-%d").strftime("%a")
            except ValueError:
                label = d_times[i][5:]
            draw_centered(draw, scx, 10, label, fonts['20'])
            draw_icon(draw, int(scx - 22), 36, get_weather_icon(d_codes[i], 1), (44, 44))
            if d_max[i] is not None:
                draw_centered(draw, scx, 84, f"{math.floor(d_max[i] + 0.5)}°", fonts['24'])
            if d_min[i] is not None:
                draw_centered(draw, scx, 114, f"{math.floor(d_min[i] + 0.5)}°", fonts['20'])

    draw.line((col1_x, 150, col_w - 20, 150), fill=0, width=2)

    # Widget 2: EV (unless the printer is busy), Bambu, or Crypto
    y2 = 170
    p_busy = ENABLE_BAMBU and str(printer.get('status', '')).upper() in (
        'RUNNING', 'PREPARE', 'PAUSE', 'SLICING', 'FAILED')
    if car.get('ok_time') and time.time() - car['ok_time'] < CAR_STALE_S and not p_busy:
        soc = car['soc']
        color = 'red' if soc <= CAR_LOW_PCT else None
        draw_battery(draw, col1_x + 8, y2 + 2, 40, 76, soc, car.get('charging'), color_overlays, color)
        draw.text((col1_x + 70, y2), f"{CAR_NAME}: {round(soc)}%", font=fonts['28'], fill=0)
        bar = (col1_x + 70, y2 + 40, col1_x + 400, y2 + 60)
        draw.rectangle(bar, outline=0)
        fill = (bar[0], bar[1], bar[0] + int(330 * max(0, min(soc, 100)) / 100), bar[3])
        if fill[2] > fill[0]:
            draw.rectangle(fill, fill=0)
            if color: color_overlays.append(('rect', fill, color))
        if car.get('charging'):
            state = f"Charging, full in {fmt_minutes(car['full_in_min'])}" if car.get('full_in_min') else "Charging"
        elif car.get('status') == 'FULLY_CHARGED' and car.get('plugged'):
            state = "Charged, plugged in"
        elif car.get('plugged'):
            state = "Plugged in"
        elif car.get('plugged') is False:
            state = "Unplugged"
        else:
            state = ""
        parts = [f"{round(car['range_mi'])} mi"] if car.get('range_mi') is not None else []
        if state: parts.append(state)
        draw.text((col1_x + 70, y2 + 70), " | ".join(parts), font=fonts['20'], fill=0)
        try:
            upd = datetime.fromisoformat(car['updated'].replace('Z', '+00:00'))
            age = time.time() - upd.timestamp()
            if age > 2 * 3600:
                draw.text((col1_x + 70, y2 + 96), f"as of {upd.astimezone().strftime('%a %H%M')}",
                          font=fonts['20'], fill=0)
        except (AttributeError, TypeError, ValueError):
            pass
    elif ENABLE_BAMBU:
        p_status = str(printer.get('status', 'OFFLINE')).upper()
        draw_icon(draw, col1_x, y2, "icon_3d", (60, 60))
        draw.text((col1_x + 70, y2), f"PRINTER: {p_status}", font=fonts['28'], fill=0)
        if p_status not in ["OFFLINE", "UNKNOWN", "FINISH"]:
            percent = printer.get('percentage', 0)
            draw.rectangle((col1_x + 70, y2 + 40, col1_x + 400, y2 + 60), outline=0)
            draw.rectangle((col1_x + 70, y2 + 40, col1_x + 70 + int(330 * (percent / 100)), y2 + 60), fill=0)
            draw.text((col1_x + 70, y2 + 70),
                      f"{percent}% | Rem: {printer.get('remaining_time', '0')}m | {printer.get('layers', '0/0')} L",
                      font=fonts['20'], fill=0)
    else:
        draw_icon(draw, col1_x, y2, "icon_btc", (50, 50))
        draw.text((col1_x + 60, y2), f"BTC: ${crypto['btc']}", font=fonts['28'], fill=0)
        draw_sparkline(draw, col1_x + 60, y2 + 35, crypto['btc_hist'], max_items=50, width=350, height=35, style="bar")

        draw_icon(draw, col1_x, y2 + 80, "icon_eth", (50, 50))
        draw.text((col1_x + 60, y2 + 80), f"ETH: ${crypto['eth']}", font=fonts['28'], fill=0)
        draw_sparkline(draw, col1_x + 60, y2 + 115, crypto['eth_hist'], max_items=50, width=350, height=35, style="bar")

    draw.line((col1_x, 320, col_w - 20, 320), fill=0, width=2)

    # Widget 3: Roborock, Antigravity, Codex, Spotify (when connected) or Ping
    y3 = 340
    if ENABLE_ROBOROCK:
        draw_icon(draw, col1_x, y3, "icon_roborock", (50, 50))
        draw.text((col1_x + 60, y3), f"Bat: {rob['battery']}% | {rob['status']}", font=fonts['28'], fill=0)
        if rob['is_cleaning']:
            draw.text((col1_x + 60, y3 + 35), f"Clean: {rob['current_area']:.1f} m2 ({rob['pct']:.0f}%)",
                      font=fonts['24'], fill=0)
            clamped_pct = min(rob['pct'], 100)
            draw.rectangle((col1_x + 60, y3 + 70, col1_x + 390, y3 + 90), outline=0)
            draw.rectangle((col1_x + 60, y3 + 70, col1_x + 60 + int(330 * (clamped_pct / 100)), y3 + 90), fill=0)
        else:
            draw.text((col1_x + 60, y3 + 35), f"Last: {rob['last_date']} | {rob['ref_area']:.1f} m2", font=fonts['24'],
                      fill=0)
    elif ENABLE_ANTIGRAVITY:
        draw_icon(draw, col1_x, y3, "icon_cpu", (50, 50))
        draw.text((col1_x + 60, y3), "ANTIGRAVITY USAGE", font=fonts['28'], fill=0)
        
        if antigravity.get('error'):
            draw.text((col1_x + 60, y3 + 35), "Error loading data", font=fonts['20'], fill=0)
        else:
            models = antigravity.get('models', [])
            opus = next((m for m in models if m.get('modelId') == 'claude-opus-4-6-thinking'), None)
            gemini = next((m for m in models if m.get('modelId') == 'gemini-3-pro-high'), None)
            
            y_off = y3 + 35
            for m_data in (opus, gemini):
                if m_data:
                    label = "Opus 4.6" if m_data.get('modelId') == 'claude-opus-4-6-thinking' else "Gemini 3Pro"
                    pct = m_data.get('usedPercentage', 0)
                    rem_time = time_until(m_data.get('resetDate'))
                    
                    draw.text((col1_x + 60, y_off), f"{label} {pct}% | In {rem_time}", font=fonts['20'], fill=0)
                    
                    bx, bw, bh = col1_x + 60, 330, 15
                    draw.rectangle((bx, y_off + 25, bx + bw, y_off + 25 + bh), outline=0, width=2)
                    fill_w = int((bw - 4) * min(pct / 100.0, 1.0))
                    if fill_w > 0: draw.rectangle((bx + 2, y_off + 27, bx + 2 + fill_w, y_off + 25 + bh - 2), fill=0)
                    
                    y_off += 50
    elif ENABLE_CODEX:
        draw_icon(draw, col1_x, y3, "icon_cpu", (50, 50))
        draw.text((col1_x + 60, y3), "CODEX AI USAGE", font=fonts['28'], fill=0)

        if codex.get('error'):
            draw.text((col1_x + 60, y3 + 40), "Codex Usage Error", font=fonts['20'], fill=0)
        else:
            # 7-Day limit only: OpenAI has disabled the 5-hour window for now.
            pct_7d = codex.get('seven_day', {}).get('utilization', 0)
            resets_7d = codex.get('seven_day', {}).get('resets_at')
            rem_7d = time_until(resets_7d)

            draw.text((col1_x + 60, y3 + 40), f"7-Day Limit: {round(pct_7d)}% (In {rem_7d})",
                      font=fonts['20'], fill=0)
            bx, bw, bh = col1_x + 60, 330, 15
            draw.rectangle((bx, y3 + 70, bx + bw, y3 + 70 + bh), outline=0, width=2)
            fill_w = int((bw - 4) * min(pct_7d / 100.0, 1.0))
            if fill_w > 0:
                draw.rectangle((bx + 2, y3 + 72, bx + 2 + fill_w, y3 + 70 + bh - 2), fill=0)
    elif spotify_connected(spotify, time.time()):
        # Spotify (via Last.fm) takes the Internet Quality slot once connected.
        if spotify['cover']:
            Himage.paste(spotify['cover'], (col1_x, y3))
            if spotify.get('cover_rgb') is not None:
                color_overlays.append(('image', (col1_x, y3), spotify['cover_rgb']))
        else:
            draw_icon(draw, col1_x, y3, "icon_spotify", (120, 120))
        tx = col1_x + 135
        tw_max = col_w - 20 - tx
        playing = spotify['status'] == 'PLAYING'
        draw_icon(draw, tx, y3 + 2, "icon_play" if playing else "icon_pause", (24, 24))
        draw.text((tx + 32, y3), "NOW PLAYING" if playing else "LAST PLAYED", font=fonts['20'], fill=0)
        if spotify['artist'] or spotify['track']:
            _, af = fit_font(fonts, spotify['artist'], tw_max, sizes=('28', '24', '20'))
            draw.text((tx, y3 + 35), ellipsize(spotify['artist'], af, tw_max), font=af, fill=0)
            _, tf = fit_font(fonts, spotify['track'], tw_max, sizes=('24', '20'))
            draw.text((tx, y3 + 75), ellipsize(spotify['track'], tf, tw_max), font=tf, fill=0)
        else:
            draw.text((tx, y3 + 35), "Nothing played yet", font=fonts['24'], fill=0)
    else:
        draw_icon(draw, col1_x, y3, "icon_wifi", (50, 50))
        if ping['history']:
            cur_ms = ping['current']
            ping_text = f"Internet Quality: {cur_ms} ms" if cur_ms is not None else "Internet Quality: no reply"
            draw.text((col1_x + 60, y3), ping_text, font=fonts['28'], fill=0)
            color = ping_color(cur_ms)
            if color: color_overlays.append(('text', (col1_x + 60, y3), ping_text, fonts['28'], color))
        else:
            draw.text((col1_x + 60, y3), "Internet Quality: --", font=fonts['28'], fill=0)
        draw_ping_bars(draw, col1_x, y3 + 60, list(ping['history']), color_overlays, max_items=50, width=400, height=40)

    draw.line((col_w, 10, col_w, 470), fill=0, width=2)

    # --- COLUMN 2 (Weather) ---
    col2_x = col_w + 20

    if 'current' in weather:
        cur = weather['current']
        temp = cur.get('temperature_2m', 0)
        hum = cur.get('relative_humidity_2m', 0)
        pres = cur.get('surface_pressure', 0)
        w_code = cur.get('weather_code', 0)
        wind_dir = cur.get('wind_direction_10m', 0)
        wind_spd = cur.get('wind_speed_10m', 0)
        is_day = cur.get('is_day', 1)
        uv_index = cur.get('uv_index', 0.0)

        # Prefer the Tempest (local station) while its data is fresh.
        now_ts = time.time()
        tp = tempest if (ENABLE_TEMPEST and now_ts - tempest.get('obs_time', 0) < TEMPEST_STALE_S) else None
        if tp:
            if tp.get('humidity') is not None: hum = round(tp['humidity'])
            if tp.get('uv') is not None: uv_index = tp['uv']
            if tp.get('wind_avg') is not None:
                wind_spd = round(convert_wind(tp['wind_avg']), 1)
                wind_dir = tp.get('wind_dir') or 0

        temp_rounded = math.floor(temp + 0.5)

        draw_icon(draw, col2_x, 20, get_weather_icon(w_code, is_day), (90, 90))
        draw.text((col2_x + 100, 10), f"{temp_rounded}°{TEMP_UNIT}", font=fonts['80'], fill=0)

        uv_x, uv_y = col2_x + 320, 25
        uv_rounded = math.floor(uv_index + 0.5)
        draw.text((uv_x, uv_y), "UV", font=fonts['28'], fill=0)
        uv_val_str = str(uv_rounded)
        try:
            bbox = draw.textbbox((0, 0), uv_val_str, font=fonts['60'])
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        except AttributeError:
            tw, th = draw.textsize(uv_val_str, font=fonts['60'])

        uv_val_x, uv_val_y = uv_x + 45, 5
        if uv_rounded >= 6:
            pad = 5
            draw.rectangle((uv_val_x - pad, uv_val_y - pad + 10, uv_val_x + tw + pad, uv_val_y + th + pad), fill=0)
            draw.text((uv_val_x, uv_val_y), uv_val_str, font=fonts['60'], fill=255)
        else:
            draw.text((uv_val_x, uv_val_y), uv_val_str, font=fonts['60'], fill=0)

        draw.text((col2_x + 100, 95), f"Humidity: {hum}%", font=fonts['20'], fill=0)
        draw.text((col2_x + 100, 120), f"Press: {format_pressure(pres)}", font=fonts['20'], fill=0)

        draw.line((col2_x, 140, col2_x + col_w - 40, 140), fill=0, width=2)

        y_c2 = 160
        draw_icon(draw, col2_x + 5, y_c2, "icon_wind", (30, 30))

        cx, cy, r = col2_x + 80, y_c2 + 80, 60
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=2)

        for angle in range(0, 360, 45):
            rad_tick = math.radians(angle)
            inner_r = r - 8 if angle % 90 == 0 else r - 4
            tx1, ty1 = cx + inner_r * math.cos(rad_tick), cy + inner_r * math.sin(rad_tick)
            tx2, ty2 = cx + r * math.cos(rad_tick), cy + r * math.sin(rad_tick)
            draw.line((tx1, ty1, tx2, ty2), fill=0, width=2)

        draw.text((cx - 8, cy - r - 22), "N", font=fonts['20'], fill=0)
        draw.text((cx - 8, cy + r + 4), "S", font=fonts['20'], fill=0)
        draw.text((cx + r + 6, cy - 10), "E", font=fonts['20'], fill=0)
        draw.text((cx - r - 24, cy - 10), "W", font=fonts['20'], fill=0)

        rad_arrow = math.radians(wind_dir - 90)
        tip_x = cx + (r - 12) * math.cos(rad_arrow)
        tip_y = cy + (r - 12) * math.sin(rad_arrow)
        base_angle = math.radians(150)
        left_x = cx + 20 * math.cos(rad_arrow + base_angle)
        left_y = cy + 20 * math.sin(rad_arrow + base_angle)
        right_x = cx + 20 * math.cos(rad_arrow - base_angle)
        right_y = cy + 20 * math.sin(rad_arrow - base_angle)
        draw.polygon([(tip_x, tip_y), (left_x, left_y), (right_x, right_y)], fill=0)
        draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=0)

        spd_text = f"{wind_spd} {WIND_UNIT_LABELS.get(WIND_UNIT, WIND_UNIT)}"
        try:
            bbox = draw.textbbox((0, 0), spd_text, font=fonts['20'])
            tw = bbox[2] - bbox[0]
        except AttributeError:
            tw = draw.textsize(spd_text, font=fonts['20'])[0]

        draw.text((cx - tw / 2, cy + 25), spd_text, font=fonts['20'], fill=0)

        aqi_x = col2_x + 180
        if tp:
            # Compact AQI line, then Tempest rain and lightning.
            aqi_label = "AQI: "
            draw.text((aqi_x, y_c2), aqi_label, font=fonts['28'], fill=0)
            aqi_str = str(aqi)
            ax = aqi_x + text_width(fonts['28'], aqi_label)
            if aqi >= 50:
                draw.rectangle((ax - 4, y_c2 + 2, ax + text_width(fonts['28'], aqi_str) + 4, y_c2 + 34), fill=0)
                draw.text((ax, y_c2), aqi_str, font=fonts['28'], fill=255)
            else:
                draw.text((ax, y_c2), aqi_str, font=fonts['28'], fill=0)

            draw.text((aqi_x, y_c2 + 36), f"Rain 1h: {format_rain(tp.get('rain_1h_mm', 0))}", font=fonts['20'], fill=0)
            draw.text((aqi_x, y_c2 + 59), f"Rain 24h: {format_rain(tp.get('rain_24h_mm', 0))}", font=fonts['20'], fill=0)
            if tempest_is_raining(tp, now_ts):
                # Aldrich has no bold face: a 1 px stroke thickens it instead.
                draw.text((aqi_x, y_c2 + 82), "RAINING", font=fonts['20'], fill=0,
                          stroke_width=1, stroke_fill=0)
            else:
                draw.text((aqi_x, y_c2 + 82), "Not raining", font=fonts['20'], fill=0)
            draw.text((aqi_x, y_c2 + 108), f"Strikes 1h: {tp.get('strikes_1h', 0)}", font=fonts['20'], fill=0)
            last_t = tp.get('last_strike_time', 0)
            if now_ts - last_t < 3 * 3600 and tp.get('last_strike_km') is not None:
                draw.text((aqi_x, y_c2 + 131),
                          f"Last: {format_distance(tp['last_strike_km'])}, {datetime.fromtimestamp(last_t):%H:%M}",
                          font=fonts['20'], fill=0)
        else:
            draw.text((aqi_x, y_c2 + 10), "AIR QUALITY", font=fonts['20'], fill=0)
            draw.text((aqi_x, y_c2 + 55), "AQI:", font=fonts['28'], fill=0)

            aqi_str = str(aqi)
            try:
                bbox = draw.textbbox((0, 0), aqi_str, font=fonts['80'])
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            except AttributeError:
                tw, th = draw.textsize(aqi_str, font=fonts['80'])

            val_x, val_y = aqi_x + 80, y_c2 + 66

            if aqi >= 50:
                pad = 20
                draw.rectangle((val_x - pad, val_y - pad + 15, val_x + tw + pad, val_y + th + pad - 5), fill=0)
                draw.text((val_x, val_y), aqi_str, font=fonts['80'], fill=255)
            else:
                draw.text((val_x, val_y), aqi_str, font=fonts['80'], fill=0)

        draw.line((col2_x, 320, col2_x + col_w - 40, 320), fill=0, width=2)

        hourly = weather.get('hourly', {})
        times = hourly.get('time', [])
        temps = hourly.get('temperature_2m', [])
        codes = hourly.get('weather_code', [])

        cur_iso = datetime.now().strftime("%Y-%m-%dT%H:00")
        try:
            start_idx = times.index(cur_iso) + 1
        except:
            start_idx = 0

        for i in range(4):
            idx = start_idx + i
            if idx < len(times):
                off_x = col2_x + (i * 105)
                draw_centered(draw, off_x + 45, 340, times[idx].split('T')[1][:5].replace(':', ''), fonts['24'])
                draw_icon(draw, off_x + 15, 375, get_weather_icon(codes[idx], 1), (60, 60))
                f_temp = math.floor(temps[idx] + 0.5)
                draw.text((off_x + 15, 440), f"{f_temp}°{TEMP_UNIT}", font=fonts['24'], fill=0)

    draw.line((col_w * 2, 10, col_w * 2, 470), fill=0, width=2)

    # --- COLUMN 3 (Time, Claude/Progress, Gmail) ---
    col3_x = col_w * 2 + 30
    dt = datetime.now()

    # 1. Time & Date
    ccolor = clock_color(dt, weather) if CLOCK_DAYLIGHT_COLORS else None
    draw_clock(draw, (col3_x, 8, epd.width - 20, 118), dt.strftime("%H%M"), fonts['clock'],
               color_overlays, ccolor, CLOCK_YELLOW_OUTLINE_PX if ccolor == 'yellow' else 0)

    date_str = dt.strftime("%d %B %Y")
    day_str = dt.strftime("%a").upper()

    draw.text((col3_x, 124), date_str, font=fonts['32'], fill=0)
    draw.text((col3_x + 340, 124), day_str, font=fonts['32'], fill=0)

    draw.line((col3_x, 166, epd.width - 20, 166), fill=0, width=2)

    # 2. Claude AI OR Time Progress (Spotify is in column 1)
    sp_y = 182
    # Clear background for widget (down to the divider above Gmail at y=380)
    draw.rectangle((col3_x, sp_y, col3_x + 420, 376), fill=255)

    if ENABLE_CLAUDE:
        draw.text((col3_x, sp_y), "CLAUDE AI USAGE", font=fonts['28'], fill=0)

        if claude.get('error'):
            draw.text((col3_x, sp_y + 50), "Claude Usage Error", font=fonts['24'], fill=0)
        else:
            # 7-day limit plus per-model weekly limits (e.g. Fable): one bar
            # each, label on the left, one shared even-pace marker underneath.
            seven = claude.get('seven_day', {})
            resets_7d = seven.get('resets_at')
            rows = [("7-Day", seven.get('utilization', 0) or 0, resets_7d)]
            for sc in claude.get('scoped', []):
                if sc.get('name') in CLAUDE_SCOPED_MODELS:
                    rows.append((sc['name'], sc.get('utilization', 0) or 0, sc.get('resets_at')))

            draw.text((col3_x, sp_y + 40), f"Weekly limits (Resets in {time_until(resets_7d)})",
                      font=fonts['20'], fill=0)

            lw_col = max(text_width(fonts['20'], f"{name} 100%") for name, _, _ in rows) + 10
            bx, bh = col3_x + lw_col, 24
            bw = 400 - lw_col
            inner_w = bw - 4
            row_dy = 40
            first_by = sp_y + 76
            fills = []
            for i, (name, pct, resets) in enumerate(rows):
                by = first_by + i * row_dy
                draw.text((col3_x, by), f"{name} {round(pct)}%", font=fonts['20'], fill=0)
                draw.rectangle((bx, by, bx + bw, by + bh), outline=0, width=2)
                fill_w = int(inner_w * min(pct / 100.0, 1.0))
                color = usage_pace_color(pct, window_elapsed_pct(resets))
                if fill_w > 0:
                    rect = (bx + 2, by + 2, bx + 2 + fill_w, by + bh - 2)
                    draw.rectangle(rect, fill=0)
                    if color: color_overlays.append(('rect', rect, color))
                fills.append((by, fill_w))

            elapsed = window_elapsed_pct(resets_7d)
            if elapsed is not None:
                # Pace marker: where usage would be at an even burn rate. A
                # 3 px line through every bar (white over fills so it shows),
                # with a pointer and label under the last bar.
                last_by = fills[-1][0]
                mx = bx + 2 + int(inner_w * elapsed / 100.0)
                mx = max(bx + 3, min(mx, bx + bw - 3))
                draw.rectangle((mx - 1, first_by - 5, mx + 1, last_by + bh + 2), fill=0)
                for by, fill_w in fills:
                    if fill_w > 0 and mx - 1 <= bx + 2 + fill_w:
                        inner = (mx - 1, by + 2, mx + 1, by + bh - 2)
                        draw.rectangle(inner, fill=255)
                        color_overlays.append(('rect', inner, 'white'))
                ty = last_by + bh + 4
                draw.polygon([(mx, ty), (mx - 6, ty + 9), (mx + 6, ty + 9)], fill=0)
                label = f"Even pace {round(elapsed)}%"
                lw = text_width(fonts['20'], label)
                lx = mx + 12 if mx + 12 + lw <= col3_x + 420 else mx - 12 - lw
                draw.text((lx, ty + 2), label, font=fonts['20'], fill=0)

    else:
        # Fallback: Time Progress
        tp_y = sp_y
        draw.text((col3_x, tp_y), "TIME PROGRESS", font=fonts['28'], fill=0)

        day_pct = (dt.hour * 3600 + dt.minute * 60 + dt.second) / 86400.0
        days_in_m = calendar.monthrange(dt.year, dt.month)[1]
        month_pct = (dt.day - 1 + (dt.hour / 24.0)) / days_in_m
        days_in_y = 366 if calendar.isleap(dt.year) else 365
        year_pct = (dt.timetuple().tm_yday - 1 + (dt.hour / 24.0)) / days_in_y

        def draw_prog(y_offset, label, pct):
            draw.text((col3_x, tp_y + y_offset), label, font=fonts['24'], fill=0)
            bx = col3_x + 110
            bw = 200
            bh = 20
            draw.rectangle((bx, tp_y + y_offset + 2, bx + bw, tp_y + y_offset + bh + 2), outline=0, width=2)
            if pct > 0:
                fill_w = int((bw - 4) * min(pct, 1.0))
                if fill_w > 0:
                    draw.rectangle((bx + 2, tp_y + y_offset + 4, bx + 2 + fill_w, tp_y + y_offset + bh), fill=0)
            draw.text((bx + bw + 15, tp_y + y_offset), f"{int(pct * 100)}%", font=fonts['24'], fill=0)

        draw_prog(40, "DAY", day_pct)
        draw_prog(75, "MONTH", month_pct)
        draw_prog(110, "YEAR", year_pct)

    draw.line((col3_x, 380, epd.width - 20, 380), fill=0, width=2)

    # 3. Gmail
    gm_y = 400
    draw_icon(draw, col3_x, gm_y, "icon_mail", (60, 60))
    # Shrink the font to fit (a big inbox can be 6+ digits) and keep the
    # text vertically centered on the 60 px icon.
    gm_text = f"Unread Inbox: {gmail_unread:,}"
    gm_x = col3_x + 80
    gm_key, gm_font = fit_font(fonts, gm_text, epd.width - gm_x - 10)
    draw.text((gm_x, gm_y + 10 + (35 - int(gm_key)) // 2), gm_text, font=gm_font, fill=0)

    # Only the (G) panel can show color; the B/W panel keeps the black fills.
    if PANEL_TYPE == 'G' and color_overlays:
        Himage = Himage.convert('RGB')
        cdraw = ImageDraw.Draw(Himage)
        for item in color_overlays:
            if item[0] == 'rect':
                _, rect, color = item
                cdraw.rectangle(rect, fill=color)
            elif item[0] == 'image':
                _, xy, img = item
                Himage.paste(img, xy)
            elif item[0] == 'poly':
                _, pts, color = item
                cdraw.polygon(pts, fill=color, outline='black')
            else:
                _, xy, text, font, color = item[:5]
                outline = item[5] if len(item) > 5 else 0
                # Mode '1' text is not anti-aliased, so the mask matches the
                # black glyphs already drawn exactly (no dark edge slivers).
                mask = Image.new('1', Himage.size, 0)
                ImageDraw.Draw(mask).text(xy, text, font=font, fill=1)
                if outline:
                    mask = mask.convert('L').filter(ImageFilter.MinFilter(2 * outline + 1)).convert('1')
                Himage.paste(color, mask=mask)

    return Himage


# --- DISPLAY 2: experimental layout (select with DISPLAY_LAYOUT = 2) ---
# Work calendar in column 1, all weather in column 2, printer/EV in place of mail.
def render_display_2(epd, fonts):
    Himage = Image.new('1', (epd.width, epd.height), 255)
    draw = ImageDraw.Draw(Himage)
    # Painted in color after the 1-bit render (G panel only):
    #   ('rect', rect, color), ('poly', points, color), ('text', xy, text, font, color[, outline_px])
    #   or ('image', xy, rgb_image)
    # Text is recolored through a 1-bit mask of the glyphs (no anti-aliased edges);
    # outline_px leaves a black border of that width inside each stroke.
    color_overlays = []

    if not data_store.lock.acquire(timeout=2.0): return Himage
    try:
        weather = data_store.weather.copy()
        aqi = data_store.aqi
        strava = data_store.strava.copy()
        printer = data_store.printer.copy()
        car = data_store.car.copy()
        rob = data_store.roborock.copy()
        gmail_unread = data_store.gmail_unread
        spotify = data_store.spotify.copy()
        claude = data_store.claude.copy()
        antigravity = data_store.antigravity.copy()
        codex = data_store.codex.copy()
        tempest = data_store.tempest.copy()
        crypto = data_store.crypto.copy()
        ping = data_store.ping.copy()
        cal = data_store.calendar.copy()
    finally:
        data_store.lock.release()

    col_w = epd.width // 3

    # --- COLUMN 1 (Work calendar, then widget 3) ---
    col1_x = 20
    draw_calendar_day(draw, (12, 10, col_w - 15, 312), cal, fonts, color_overlays)

    draw.line((col1_x, 320, col_w - 20, 320), fill=0, width=2)

    # Widget 3: Roborock, Antigravity, Codex, Spotify (when connected) or Ping
    y3 = 340
    if ENABLE_ROBOROCK:
        draw_icon(draw, col1_x, y3, "icon_roborock", (50, 50))
        draw.text((col1_x + 60, y3), f"Bat: {rob['battery']}% | {rob['status']}", font=fonts['28'], fill=0)
        if rob['is_cleaning']:
            draw.text((col1_x + 60, y3 + 35), f"Clean: {rob['current_area']:.1f} m2 ({rob['pct']:.0f}%)",
                      font=fonts['24'], fill=0)
            clamped_pct = min(rob['pct'], 100)
            draw.rectangle((col1_x + 60, y3 + 70, col1_x + 390, y3 + 90), outline=0)
            draw.rectangle((col1_x + 60, y3 + 70, col1_x + 60 + int(330 * (clamped_pct / 100)), y3 + 90), fill=0)
        else:
            draw.text((col1_x + 60, y3 + 35), f"Last: {rob['last_date']} | {rob['ref_area']:.1f} m2", font=fonts['24'],
                      fill=0)
    elif ENABLE_ANTIGRAVITY:
        draw_icon(draw, col1_x, y3, "icon_cpu", (50, 50))
        draw.text((col1_x + 60, y3), "ANTIGRAVITY USAGE", font=fonts['28'], fill=0)
        
        if antigravity.get('error'):
            draw.text((col1_x + 60, y3 + 35), "Error loading data", font=fonts['20'], fill=0)
        else:
            models = antigravity.get('models', [])
            opus = next((m for m in models if m.get('modelId') == 'claude-opus-4-6-thinking'), None)
            gemini = next((m for m in models if m.get('modelId') == 'gemini-3-pro-high'), None)
            
            y_off = y3 + 35
            for m_data in (opus, gemini):
                if m_data:
                    label = "Opus 4.6" if m_data.get('modelId') == 'claude-opus-4-6-thinking' else "Gemini 3Pro"
                    pct = m_data.get('usedPercentage', 0)
                    rem_time = time_until(m_data.get('resetDate'))
                    
                    draw.text((col1_x + 60, y_off), f"{label} {pct}% | In {rem_time}", font=fonts['20'], fill=0)
                    
                    bx, bw, bh = col1_x + 60, 330, 15
                    draw.rectangle((bx, y_off + 25, bx + bw, y_off + 25 + bh), outline=0, width=2)
                    fill_w = int((bw - 4) * min(pct / 100.0, 1.0))
                    if fill_w > 0: draw.rectangle((bx + 2, y_off + 27, bx + 2 + fill_w, y_off + 25 + bh - 2), fill=0)
                    
                    y_off += 50
    elif ENABLE_CODEX:
        draw_icon(draw, col1_x, y3, "icon_cpu", (50, 50))
        draw.text((col1_x + 60, y3), "CODEX AI USAGE", font=fonts['28'], fill=0)

        if codex.get('error'):
            draw.text((col1_x + 60, y3 + 40), "Codex Usage Error", font=fonts['20'], fill=0)
        else:
            # 7-Day limit only: OpenAI has disabled the 5-hour window for now.
            pct_7d = codex.get('seven_day', {}).get('utilization', 0)
            resets_7d = codex.get('seven_day', {}).get('resets_at')
            rem_7d = time_until(resets_7d)

            draw.text((col1_x + 60, y3 + 40), f"7-Day Limit: {round(pct_7d)}% (In {rem_7d})",
                      font=fonts['20'], fill=0)
            bx, bw, bh = col1_x + 60, 330, 15
            draw.rectangle((bx, y3 + 70, bx + bw, y3 + 70 + bh), outline=0, width=2)
            fill_w = int((bw - 4) * min(pct_7d / 100.0, 1.0))
            if fill_w > 0:
                draw.rectangle((bx + 2, y3 + 72, bx + 2 + fill_w, y3 + 70 + bh - 2), fill=0)
    elif spotify_connected(spotify, time.time()):
        # Spotify (via Last.fm) takes the Internet Quality slot once connected.
        if spotify['cover']:
            Himage.paste(spotify['cover'], (col1_x, y3))
            if spotify.get('cover_rgb') is not None:
                color_overlays.append(('image', (col1_x, y3), spotify['cover_rgb']))
        else:
            draw_icon(draw, col1_x, y3, "icon_spotify", (120, 120))
        tx = col1_x + 135
        tw_max = col_w - 20 - tx
        playing = spotify['status'] == 'PLAYING'
        draw_icon(draw, tx, y3 + 2, "icon_play" if playing else "icon_pause", (24, 24))
        draw.text((tx + 32, y3), "NOW PLAYING" if playing else "LAST PLAYED", font=fonts['20'], fill=0)
        if spotify['artist'] or spotify['track']:
            _, af = fit_font(fonts, spotify['artist'], tw_max, sizes=('28', '24', '20'))
            draw.text((tx, y3 + 35), ellipsize(spotify['artist'], af, tw_max), font=af, fill=0)
            _, tf = fit_font(fonts, spotify['track'], tw_max, sizes=('24', '20'))
            draw.text((tx, y3 + 75), ellipsize(spotify['track'], tf, tw_max), font=tf, fill=0)
        else:
            draw.text((tx, y3 + 35), "Nothing played yet", font=fonts['24'], fill=0)
    else:
        draw_icon(draw, col1_x, y3, "icon_wifi", (50, 50))
        if ping['history']:
            cur_ms = ping['current']
            ping_text = f"Internet Quality: {cur_ms} ms" if cur_ms is not None else "Internet Quality: no reply"
            draw.text((col1_x + 60, y3), ping_text, font=fonts['28'], fill=0)
            color = ping_color(cur_ms)
            if color: color_overlays.append(('text', (col1_x + 60, y3), ping_text, fonts['28'], color))
        else:
            draw.text((col1_x + 60, y3), "Internet Quality: --", font=fonts['28'], fill=0)
        draw_ping_bars(draw, col1_x, y3 + 60, list(ping['history']), color_overlays, max_items=50, width=400, height=40)

    draw.line((col_w, 10, col_w, 470), fill=0, width=2)

    # --- COLUMN 2 (Weather: current, wind, details, then hours and days) ---
    col2_x = col_w + 20
    col2_r = col_w * 2 - 20

    if 'current' in weather:
        cur = weather['current']
        temp = cur.get('temperature_2m', 0)
        hum = cur.get('relative_humidity_2m', 0)
        pres = cur.get('surface_pressure', 0)
        w_code = cur.get('weather_code', 0)
        wind_dir = cur.get('wind_direction_10m', 0)
        wind_spd = cur.get('wind_speed_10m', 0)
        is_day = cur.get('is_day', 1)
        uv_index = cur.get('uv_index', 0.0)

        # Prefer the Tempest (local station) while its data is fresh.
        now_ts = time.time()
        tp = tempest if (ENABLE_TEMPEST and now_ts - tempest.get('obs_time', 0) < TEMPEST_STALE_S) else None
        if tp:
            if tp.get('humidity') is not None: hum = round(tp['humidity'])
            if tp.get('uv') is not None: uv_index = tp['uv']
            if tp.get('wind_avg') is not None:
                wind_spd = round(convert_wind(tp['wind_avg']), 1)
                wind_dir = tp.get('wind_dir') or 0

        # Icon and temperature (smaller font if it would reach the list).
        draw_icon(draw, col2_x, 8, get_weather_icon(w_code, is_day), (70, 70))
        temp_txt = f"{math.floor(temp + 0.5)}°"
        tfont = fonts['80'] if text_width(fonts['80'], temp_txt) <= 128 else fonts['60']
        draw.text((col2_x + 78, 0 if tfont is fonts['80'] else 10), temp_txt, font=tfont, fill=0)

        # Wind compass with the speed inside.
        cx, cy, r = col2_x + 90, 190, 55
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=2)
        for angle in range(0, 360, 45):
            rad_tick = math.radians(angle)
            inner_r = r - 8 if angle % 90 == 0 else r - 4
            draw.line((cx + inner_r * math.cos(rad_tick), cy + inner_r * math.sin(rad_tick),
                       cx + r * math.cos(rad_tick), cy + r * math.sin(rad_tick)), fill=0, width=2)
        draw_centered(draw, cx, cy - r - 24, "N", fonts['20'])
        rad_arrow = math.radians(wind_dir - 90)
        base_angle = math.radians(150)
        draw.polygon([(cx + (r - 10) * math.cos(rad_arrow), cy + (r - 10) * math.sin(rad_arrow)),
                      (cx + 18 * math.cos(rad_arrow + base_angle), cy + 18 * math.sin(rad_arrow + base_angle)),
                      (cx + 18 * math.cos(rad_arrow - base_angle), cy + 18 * math.sin(rad_arrow - base_angle))],
                     fill=0)
        draw_centered(draw, cx, cy + 16, f"{wind_spd} {WIND_UNIT_LABELS.get(WIND_UNIT, WIND_UNIT)}", fonts['20'])

        # Labelled values; highlighted ones are drawn white on black.
        uv_rounded = math.floor(uv_index + 0.5)
        rows = [("UV", str(uv_rounded), uv_rounded >= 6),
                ("Humidity", f"{hum}%", False),
                ("Press.", format_pressure(pres), False),
                ("AQI", str(aqi), aqi >= 50)]
        if tp:
            raining = tempest_is_raining(tp, now_ts)
            strikes = tp.get('strikes_1h', 0)
            last_t = tp.get('last_strike_time', 0)
            strike_txt = str(strikes)
            if now_ts - last_t < 3 * 3600 and tp.get('last_strike_km') is not None:
                strike_txt += f" | {format_distance(tp['last_strike_km'])}"
            rows += [("Rain 1h", format_rain(tp.get('rain_1h_mm', 0)), False),
                     ("Rain 24h", format_rain(tp.get('rain_24h_mm', 0)), False),
                     ("Rain now", "YES" if raining else "No", raining),
                     ("Strikes", strike_txt, strikes > 0)]
        lx = col2_x + 215
        for i, (label, val, hot) in enumerate(rows):
            y = 10 + i * 33
            draw.text((lx, y), label, font=fonts['20'], fill=0)
            vf = fonts['24']
            if text_width(fonts['20'], label) + text_width(vf, val) + 10 > col2_r - lx:
                vf = fonts['20']
            vx = col2_r - text_width(vf, val)
            if hot:
                draw.rectangle((vx - 4, y, col2_r + 2, y + 28), fill=0)
                draw.text((vx, y - 1), val, font=vf, fill=255)
            else:
                draw.text((vx, y - 1), val, font=vf, fill=0)

        draw.line((col2_x, 284, col2_r, 284), fill=0, width=2)

        # One strip: the next 3 hours, then 5 days (high over low).
        hourly = weather.get('hourly', {})
        times = hourly.get('time', [])
        temps = hourly.get('temperature_2m', [])
        codes = hourly.get('weather_code', [])
        try:
            start_idx = times.index(datetime.now().strftime("%Y-%m-%dT%H:00")) + 1
        except ValueError:
            start_idx = 0
        slots = []
        for idx in range(start_idx, min(start_idx + 3, len(times), len(temps), len(codes))):
            slots.append((times[idx][11:13], codes[idx], temps[idx], None))
        n_hours = len(slots)
        daily = weather.get('daily', {})
        d_times = daily.get('time', [])
        d_codes = daily.get('weather_code', [])
        d_max = daily.get('temperature_2m_max', [])
        d_min = daily.get('temperature_2m_min', [])
        for i in range(min(5, len(d_times), len(d_codes), len(d_max), len(d_min))):
            try:
                label = datetime.strptime(d_times[i], "%Y-%m-%d").strftime("%a")
            except ValueError:
                label = d_times[i][5:]
            slots.append((label, d_codes[i], d_max[i], d_min[i]))
        if slots:
            sw = (col2_r - col2_x) / 8
            for i, (label, code, hi, lo) in enumerate(slots):
                scx = col2_x + i * sw + sw / 2
                draw_centered(draw, scx, 296, label, fonts['20'])
                draw_icon(draw, int(scx - 20), 324, get_weather_icon(code, 1), (40, 40))
                if hi is not None:
                    draw_centered(draw, scx, 370, f"{math.floor(hi + 0.5)}°", fonts['22'])
                if lo is not None:
                    draw_centered(draw, scx, 398, f"{math.floor(lo + 0.5)}°", fonts['20'])
            if n_hours:
                xs = col2_x + n_hours * sw
                draw.line((xs, 296, xs, 438), fill=0, width=2)
                draw_centered(draw, col2_x + n_hours * sw / 2, 442, "NEXT HOURS", fonts['16'])
            draw_centered(draw, col2_x + n_hours * sw + (len(slots) - n_hours) * sw / 2, 442, "5 DAYS", fonts['16'])
    else:
        draw.text((col2_x, 20), "WEATHER", font=fonts['28'], fill=0)
        draw.text((col2_x, 65), "Waiting for data...", font=fonts['20'], fill=0)

    draw.line((col_w * 2, 10, col_w * 2, 470), fill=0, width=2)

    # --- COLUMN 3 (Time, Claude/Progress, Gmail) ---
    col3_x = col_w * 2 + 30
    dt = datetime.now()

    # 1. Time & Date
    ccolor = clock_color(dt, weather) if CLOCK_DAYLIGHT_COLORS else None
    draw_clock(draw, (col3_x, 8, epd.width - 20, 118), dt.strftime("%H%M"), fonts['clock'],
               color_overlays, ccolor, CLOCK_YELLOW_OUTLINE_PX if ccolor == 'yellow' else 0)

    date_str = dt.strftime("%d %B %Y")
    day_str = dt.strftime("%a").upper()

    draw.text((col3_x, 124), date_str, font=fonts['32'], fill=0)
    draw.text((col3_x + 340, 124), day_str, font=fonts['32'], fill=0)

    draw.line((col3_x, 166, epd.width - 20, 166), fill=0, width=2)

    # 2. Claude AI OR Time Progress (Spotify is in column 1)
    sp_y = 182
    # Clear background for widget (down to the divider above Gmail at y=380)
    draw.rectangle((col3_x, sp_y, col3_x + 420, 376), fill=255)

    if ENABLE_CLAUDE:
        draw.text((col3_x, sp_y), "CLAUDE AI USAGE", font=fonts['28'], fill=0)

        if claude.get('error'):
            draw.text((col3_x, sp_y + 50), "Claude Usage Error", font=fonts['24'], fill=0)
        else:
            # 7-day limit plus per-model weekly limits (e.g. Fable): one bar
            # each, label on the left, one shared even-pace marker underneath.
            seven = claude.get('seven_day', {})
            resets_7d = seven.get('resets_at')
            rows = [("7-Day", seven.get('utilization', 0) or 0, resets_7d)]
            for sc in claude.get('scoped', []):
                if sc.get('name') in CLAUDE_SCOPED_MODELS:
                    rows.append((sc['name'], sc.get('utilization', 0) or 0, sc.get('resets_at')))

            draw.text((col3_x, sp_y + 40), f"Weekly limits (Resets in {time_until(resets_7d)})",
                      font=fonts['20'], fill=0)

            lw_col = max(text_width(fonts['20'], f"{name} 100%") for name, _, _ in rows) + 10
            bx, bh = col3_x + lw_col, 24
            bw = 400 - lw_col
            inner_w = bw - 4
            row_dy = 40
            first_by = sp_y + 76
            fills = []
            for i, (name, pct, resets) in enumerate(rows):
                by = first_by + i * row_dy
                draw.text((col3_x, by), f"{name} {round(pct)}%", font=fonts['20'], fill=0)
                draw.rectangle((bx, by, bx + bw, by + bh), outline=0, width=2)
                fill_w = int(inner_w * min(pct / 100.0, 1.0))
                color = usage_pace_color(pct, window_elapsed_pct(resets))
                if fill_w > 0:
                    rect = (bx + 2, by + 2, bx + 2 + fill_w, by + bh - 2)
                    draw.rectangle(rect, fill=0)
                    if color: color_overlays.append(('rect', rect, color))
                fills.append((by, fill_w))

            elapsed = window_elapsed_pct(resets_7d)
            if elapsed is not None:
                # Pace marker: where usage would be at an even burn rate. A
                # 3 px line through every bar (white over fills so it shows),
                # with a pointer and label under the last bar.
                last_by = fills[-1][0]
                mx = bx + 2 + int(inner_w * elapsed / 100.0)
                mx = max(bx + 3, min(mx, bx + bw - 3))
                draw.rectangle((mx - 1, first_by - 5, mx + 1, last_by + bh + 2), fill=0)
                for by, fill_w in fills:
                    if fill_w > 0 and mx - 1 <= bx + 2 + fill_w:
                        inner = (mx - 1, by + 2, mx + 1, by + bh - 2)
                        draw.rectangle(inner, fill=255)
                        color_overlays.append(('rect', inner, 'white'))
                ty = last_by + bh + 4
                draw.polygon([(mx, ty), (mx - 6, ty + 9), (mx + 6, ty + 9)], fill=0)
                label = f"Even pace {round(elapsed)}%"
                lw = text_width(fonts['20'], label)
                lx = mx + 12 if mx + 12 + lw <= col3_x + 420 else mx - 12 - lw
                draw.text((lx, ty + 2), label, font=fonts['20'], fill=0)

    else:
        # Fallback: Time Progress
        tp_y = sp_y
        draw.text((col3_x, tp_y), "TIME PROGRESS", font=fonts['28'], fill=0)

        day_pct = (dt.hour * 3600 + dt.minute * 60 + dt.second) / 86400.0
        days_in_m = calendar.monthrange(dt.year, dt.month)[1]
        month_pct = (dt.day - 1 + (dt.hour / 24.0)) / days_in_m
        days_in_y = 366 if calendar.isleap(dt.year) else 365
        year_pct = (dt.timetuple().tm_yday - 1 + (dt.hour / 24.0)) / days_in_y

        def draw_prog(y_offset, label, pct):
            draw.text((col3_x, tp_y + y_offset), label, font=fonts['24'], fill=0)
            bx = col3_x + 110
            bw = 200
            bh = 20
            draw.rectangle((bx, tp_y + y_offset + 2, bx + bw, tp_y + y_offset + bh + 2), outline=0, width=2)
            if pct > 0:
                fill_w = int((bw - 4) * min(pct, 1.0))
                if fill_w > 0:
                    draw.rectangle((bx + 2, tp_y + y_offset + 4, bx + 2 + fill_w, tp_y + y_offset + bh), fill=0)
            draw.text((bx + bw + 15, tp_y + y_offset), f"{int(pct * 100)}%", font=fonts['24'], fill=0)

        draw_prog(40, "DAY", day_pct)
        draw_prog(75, "MONTH", month_pct)
        draw_prog(110, "YEAR", year_pct)

    draw.line((col3_x, 380, epd.width - 20, 380), fill=0, width=2)

    # 3. 3D printer while it is busy, otherwise the EV (replaces unread mail)
    sy = 390
    bx0, bx1 = col3_x + 72, epd.width - 20
    p_status = str(printer.get('status', 'OFFLINE')).upper()
    p_busy = ENABLE_BAMBU and p_status in ('RUNNING', 'PREPARE', 'PAUSE', 'SLICING', 'FAILED')
    car_ok = car.get('ok_time') and time.time() - car['ok_time'] < CAR_STALE_S
    if p_busy or (ENABLE_BAMBU and not car_ok):
        draw_icon(draw, col3_x, sy + 4, "icon_3d", (60, 60))
        draw.text((bx0, sy - 4), f"PRINTER: {p_status}", font=fonts['24'], fill=0)
        if p_status == 'FAILED':
            color_overlays.append(('text', (bx0, sy - 4), f"PRINTER: {p_status}", fonts['24'], 'red'))
        if p_status not in ("OFFLINE", "UNKNOWN", "FINISH"):
            percent = printer.get('percentage', 0) or 0
            draw.rectangle((bx0, sy + 30, bx1, sy + 48), outline=0, width=2)
            fw = int((bx1 - bx0 - 4) * max(0, min(percent, 100)) / 100)
            if fw > 0:
                draw.rectangle((bx0 + 2, sy + 32, bx0 + 2 + fw, sy + 46), fill=0)
            draw.text((bx0, sy + 54),
                      f"{percent}% | Rem: {printer.get('remaining_time', '0')}m | {printer.get('layers', '0/0')} L",
                      font=fonts['20'], fill=0)
    elif car_ok:
        soc = car['soc']
        color = 'red' if soc <= CAR_LOW_PCT else None
        draw_battery(draw, col3_x + 14, sy - 2, 36, 72, soc, car.get('charging'), color_overlays, color)
        draw.text((bx0, sy - 4), f"{CAR_NAME}: {round(soc)}%", font=fonts['24'], fill=0)
        draw.rectangle((bx0, sy + 30, bx1, sy + 48), outline=0)
        fill = (bx0, sy + 30, bx0 + int((bx1 - bx0) * max(0, min(soc, 100)) / 100), sy + 48)
        if fill[2] > fill[0]:
            draw.rectangle(fill, fill=0)
            if color: color_overlays.append(('rect', fill, color))
        if car.get('charging'):
            state = f"Charging, full in {fmt_minutes(car['full_in_min'])}" if car.get('full_in_min') else "Charging"
        elif car.get('status') == 'FULLY_CHARGED' and car.get('plugged'):
            state = "Charged, plugged in"
        elif car.get('plugged'):
            state = "Plugged in"
        elif car.get('plugged') is False:
            state = "Unplugged"
        else:
            state = ""
        parts = [f"{round(car['range_mi'])} mi"] if car.get('range_mi') is not None else []
        if state: parts.append(state)
        try:
            upd = datetime.fromisoformat(car['updated'].replace('Z', '+00:00'))
            if time.time() - upd.timestamp() > 2 * 3600:
                parts.append(f"as of {upd.astimezone().strftime('%a %H%M')}")
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        draw.text((bx0, sy + 54), ellipsize(" | ".join(parts), fonts['20'], bx1 - bx0), font=fonts['20'], fill=0)

    # Only the (G) panel can show color; the B/W panel keeps the black fills.
    if PANEL_TYPE == 'G' and color_overlays:
        Himage = Himage.convert('RGB')
        cdraw = ImageDraw.Draw(Himage)
        for item in color_overlays:
            if item[0] == 'rect':
                _, rect, color = item
                cdraw.rectangle(rect, fill=color)
            elif item[0] == 'image':
                _, xy, img = item
                Himage.paste(img, xy)
            elif item[0] == 'poly':
                _, pts, color = item
                cdraw.polygon(pts, fill=color, outline='black')
            elif item[0] == 'ellipse':
                _, box, color = item
                cdraw.ellipse(box, fill=color)
            elif item[0] == 'fill_white':
                # Color only the white pixels inside a rounded rect (minus
                # holes), so black text and outlines drawn there stay black.
                _, rect, color, radius, holes = item
                x0, y0, x1, y1 = (int(round(v)) for v in rect)
                region = Himage.crop((x0, y0, x1 + 1, y1 + 1))
                shape = Image.new('L', region.size, 0)
                sdraw = ImageDraw.Draw(shape)
                sdraw.rounded_rectangle((0, 0, x1 - x0, y1 - y0), radius=radius, fill=255)
                for hx0, hy0, hx1, hy1 in holes:
                    sdraw.rounded_rectangle((hx0 - x0, hy0 - y0, hx1 - x0, hy1 - y0), radius=radius, fill=0)
                white = region.convert('L').point(lambda v: 255 if v >= 250 else 0)
                region.paste(color, mask=ImageChops.multiply(shape, white))
                Himage.paste(region, (x0, y0))
            else:
                _, xy, text, font, color = item[:5]
                outline = item[5] if len(item) > 5 else 0
                # Mode '1' text is not anti-aliased, so the mask matches the
                # black glyphs already drawn exactly (no dark edge slivers).
                mask = Image.new('1', Himage.size, 0)
                ImageDraw.Draw(mask).text(xy, text, font=font, fill=1)
                if outline:
                    mask = mask.convert('L').filter(ImageFilter.MinFilter(2 * outline + 1)).convert('1')
                Himage.paste(color, mask=mask)

    return Himage


DISPLAY_RENDERERS = {1: render_display_1, 2: render_display_2}


def render_screen(epd, fonts):
    return DISPLAY_RENDERERS.get(DISPLAY_LAYOUT, render_display_1)(epd, fonts)


# --- MAIN LOOP ---
def main():
    auth_strava()
    auth_claude()
    auth_antigravity()
    auth_codex()
    roborock_user_data = auth_roborock(ROBOROCK_CONF['EMAIL'])

    signal.signal(signal.SIGALRM, timeout_handler)
    epd = None

    try:
        refresh_interval = REFRESH_INTERVAL_G if PANEL_TYPE == 'G' else REFRESH_INTERVAL_BW
        logging.info(f"Panel type {PANEL_TYPE}, refresh every {refresh_interval}s")

        epd = epd_driver.EPD()
        # Panel setup runs before the render loop, so it is not covered by the
        # per-frame watchdog below. Arm the watchdog so a panel that never
        # releases BUSY (unplugged, half-seated, wrong PANEL_TYPE) fails
        # instead of hanging.
        signal.alarm(120)
        if PANEL_TYPE == 'G':
            # No Clear() here: on the (G) panel every frame is already a full
            # refresh, and a Clear would add another ~20 s flash at startup.
            # Just confirm the controller powers up, then park it in deep sleep.
            if epd.init() != 0:
                raise HardwareTimeoutError("10.85in (G) panel did not power up")
            epd.sleep()
            signal.alarm(0)
        else:
            epd.init()
            epd.Clear()
            signal.alarm(0)
            time.sleep(1)
            epd.init_Part()

        def load_font(name, size):
            return ImageFont.truetype(os.path.join(FONT_DIR, name), size)

        fonts = {
            '16': load_font('Aldrich-Regular.ttc', 16),
            '18': load_font('Aldrich-Regular.ttc', 18),
            '20': load_font('Aldrich-Regular.ttc', 20),
            '22': load_font('Aldrich-Regular.ttc', 22),
            '24': load_font('Aldrich-Regular.ttc', 24),
            '28': load_font('Aldrich-Regular.ttc', 28),
            '32': load_font('Aldrich-Regular.ttc', 32),
            '35': load_font('Aldrich-Regular.ttc', 35),
            '40': load_font('Aldrich-Regular.ttc', 40),
            '60': load_font('Aldrich-Regular.ttc', 60),
            '80': load_font('Aldrich-Regular.ttc', 80),
            'clock': load_font('Orbitron-Bold.ttf', 118),  # OFL, see fnt/Orbitron-OFL.txt
        }

        t_data = threading.Thread(target=update_data_thread)
        t_data.daemon = True
        t_data.start()

        if DISPLAY_LAYOUT == 2:
            t_cal = threading.Thread(target=calendar_thread)
            t_cal.daemon = True
            t_cal.start()

        if ENABLE_TEMPEST:
            t_tempest = threading.Thread(target=tempest_listener_thread)
            t_tempest.daemon = True
            t_tempest.start()

        if ENABLE_ROBOROCK:
            t_robo = threading.Thread(target=roborock_update_thread, args=(roborock_user_data, ROBOROCK_CONF['EMAIL']))
            t_robo.daemon = True
            t_robo.start()

        refresh_counter = 0

        if PANEL_TYPE == 'G':
            # The first (G) frame stays up for REFRESH_INTERVAL_G seconds, so
            # give the data thread a head start instead of showing empty widgets.
            boot = time.time()
            time.sleep(20)
            if ENABLE_TEMPEST:
                # obs_st (rain, lightning, humidity, UV) arrives once a minute;
                # wait for the first one so the rain lines aren't missing for
                # the whole first frame.
                while time.time() - boot < 75:
                    with data_store.lock:
                        if data_store.tempest.get('obs_time', 0): break
                    time.sleep(1)
                else:
                    logging.warning("Tempest: no observation yet; first frame without station data")

        while True:
            start_time = time.time()
            shown_track = spotify_track_key()
            try:
                # CPU-bound rendering runs OUTSIDE the hardware watchdog: on a
                # Pi Zero 1 it can be slow, but it never hangs, so a slow render
                # must not trigger a reboot and throw away the frame.
                image = render_screen(epd, fonts)
                buf = epd.getbuffer(image)

                if PANEL_TYPE == 'G':
                    # (G) panel: no partial refresh. Wake, full refresh (~20 s),
                    # then back to deep sleep until the next interval.
                    logging.info("Full refresh (G panel)")
                    signal.alarm(150)
                    if epd.init() != 0:
                        raise HardwareTimeoutError("(G) panel init: BUSY never released")
                    ok = epd.display(buf)
                    epd.sleep()
                    signal.alarm(0)
                    if not ok:
                        raise HardwareTimeoutError("(G) panel refresh: BUSY never released")
                    refresh_counter += 1
                elif refresh_counter >= 600:
                    logging.info("Full Refresh cycle")
                    signal.alarm(90)  # full refresh flashes the whole panel, it is slow
                    epd.init()
                    epd.display(buf)
                    time.sleep(2)
                    epd.init_Part()
                    signal.alarm(0)
                    refresh_counter = 0
                else:
                    logging.debug("Partial Refresh")
                    signal.alarm(30)  # watchdog guards only the SPI/BUSY transfer
                    # On the Pi Zero 1 the panel reliably completes only the
                    # FIRST partial after an init: afterwards the controller
                    # latches BUSY low forever. init_Part() does a hardware reset
                    # (RST pin) that pulls it out of that state, so re-arm before
                    # every frame. Skipped on faster boards (see the flag above).
                    if PANEL_REINIT_EACH_FRAME:
                        epd.init_Part()
                    epd.display_Partial(buf, 0, 0, epd.width, epd.height)
                    signal.alarm(0)
                    refresh_counter += 1

                del image
                del buf
                if refresh_counter % 10 == 0: gc.collect()

            except HardwareTimeoutError:
                logging.critical("HARDWARE HANG DETECTED!")
                signal.alarm(0)
                logging.shutdown()
                os.execv(sys.executable, ['python'] + sys.argv)
            except OSError as e:
                signal.alarm(0)
                if e.errno == 24:
                    os.execv(sys.executable, ['python'] + sys.argv)
            except Exception as e:
                signal.alarm(0)
                logging.error(f"Unexpected error in main: {e}")

            # Wait for the next frame: the regular interval, or (G panel) a new
            # Spotify track once SPOTIFY_MIN_GAP_S has passed. The interval
            # always counts from the last refresh, so a track-change refresh
            # pushes the next regular one out instead of following right after.
            next_due = start_time + max(refresh_interval, 5 + (time.time() - start_time))
            watch_track = PANEL_TYPE == 'G' and ENABLE_SPOTIFY and SPOTIFY_REFRESH_ON_CHANGE
            while time.time() < next_due:
                time.sleep(2)
                if watch_track and time.time() - start_time >= SPOTIFY_MIN_GAP_S:
                    track = spotify_track_key()
                    if track is not None and track != shown_track:
                        logging.info(f"Spotify track changed: {track[0]} - {track[1]}; refreshing early")
                        break

    except KeyboardInterrupt:
        try:
            signal.alarm(0)
            if PANEL_TYPE == 'G':
                if epd is not None:
                    epd.sleep(exit_module=True)
            else:
                epd_driver.epdconfig.module_exit(cleanup=True)
        except:
            pass
        exit()


if __name__ == '__main__':
    main()

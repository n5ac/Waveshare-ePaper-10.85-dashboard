# CLAUDE.md: working notes for this repo

Fork: `n5ac/Waveshare-ePaper-10.85-dashboard` (upstream author: Mike).
Owner: Steve Hicks, N5AC. Mac copy: `~/Waveshare-ePaper-10.85-dashboard`.
Runs on: Raspberry Pi Zero 2 W, hostname `N5AC-MON`, at `~/Waveshare-ePaper-10.85-dashboard`.

## Hardware (as actually installed)

- **Panel: Waveshare 10.85" e-Paper (G)**, 1360x480, 4-color (black/white/yellow/red).
  It is *not* the B/W 10.85" panel the upstream code targets. Identify it by the
  round **"G" sticker** on the driver HAT.
- Driver board: 10.85" e-Paper HAT+ (G). It has only an Interface Config switch
  (set to 0 = 4-wire SPI) and no Display Config A/B switch. A passive FPC-to-FFC
  adapter board sits between the panel and the HAT.
- Two controllers: master = left 680 px (CS_M = GPIO8/CE0), slave = right 680 px
  (CS_S = GPIO7/CE1). RST 17, DC 25, BUSY 24 (LOW = busy), PWR 18.

## Current state (2026-11-13): working

The dashboard renders correctly on the (G) panel. A full refresh takes about 17-20 s,
every 300 s.

Commits made in this session (on top of upstream `ceced5e`):
1. `69c0ca5`: added the (G) driver, the `PANEL_TYPE` switch, an epdconfig
   digital_read fix, and a README section.
2. `4eb8f64`: moved the (G) driver onto Waveshare's DEV_Config library, because
   the panel ignored kernel-spidev traffic (see below).
3. This file.

## Key design decisions

- **`PANEL_TYPE` in main.py** (`'G'` or `'BW'`). Only the selected driver is
  imported. The B/W `epdconfig.py` claims GPIOs via gpiozero/lgpio *at import
  time*, which would conflict with the (G) library.
- **(G) driver = `lib/waveshare_epd/epd10in85g.py` + `epdconfig_g.py`**.
  `epdconfig_g` is a ctypes wrapper over Waveshare's `DEV_Config_{32,64}_{b,w}.so`
  (bcm2835 register access; `_w` is for the Pi 5), vendored in
  `lib/waveshare_epd/epd10in85g_lib/`. Register sequence is from Waveshare's
  `E-paper_Separate_Program/10.85inch_e-Paper_G` demo.
- **Why not spidev for (G):** with kernel spidev (hardware CE toggled per
  transfer), the (G) controllers silently ignore commands. BUSY releases
  instantly after PON and refresh, and nothing is drawn. The panel needs CS held
  low across each whole command sequence (`cs_all(0) ... cs_all(1)`), and the
  frame load is done with CS held per controller. Don't "simplify" this back to
  spidev-controlled CS. (spidev in `SPI_NO_CS` mode for the data bytes only is
  fine and is now the default; see the glitch note below.)
- **No partial refresh on (G).** The main loop does init → display → sleep (deep
  sleep) every `REFRESH_INTERVAL_G` (300 s). Startup does init+sleep only (no
  Clear) and waits 20 s before the first frame so the data thread can fill in.
  The B/W path (partial refresh every 60 s) is unchanged.
- `epd10in85g.getbuffer()` quantizes any PIL image to the 4-color palette
  **without dithering** and packs 2bpp with `bytes.translate` plus big-int OR
  (byte-identical to Waveshare's loop, about 10 ms on the Zero 2 W). Rendering
  is still 1-bit (`render_screen` makes a mode '1' image); red/yellow are
  available as `epd.RED` / `epd.YELLOW` if the renderer moves to RGB.
- `ReadBusy()` in the (G) driver has a 60 s timeout and returns False. main.py
  turns that into `HardwareTimeoutError`, and the existing handler re-execs the
  process. A SIGALRM watchdog (150 s) also guards each (G) frame.
- `epdconfig.py` fix: `digital_read()` for RST/DC/PWR read `.value` on the int
  pin number. It now reads the gpiozero device.

## Debug history (in case it recurs)

1. Symptom: `ReadBusy: BUSY still LOW ... TIMEOUT`, blank panel.
2. Ruled out: platform detection (the RaspberryPi class loads), PWR pin
   (GPIO18 driven high), BUSY wiring (pull-up and pull-down tests showed the
   controller actively drives it), SPI (the controller reacted to PON).
3. Root cause 1: wrong panel. The B/W init sequence on a (G) controller makes
   the boost converter never finish after PON, so BUSY stays low. Waveshare's
   (G) demo worked.
4. Root cause 2: the first (G) port used spidev, and BUSY released in 0.00 s
   with nothing drawn. Switched to Waveshare's library, and the test pattern
   (red/yellow quadrants, black block across the seam) rendered correctly.

Transient glitch seen 2026-11-15: a large yellow block covering the left half
(master controller) from about row 200 to the bottom, with all black content
intact. Cause: a one-bit slip in the SPI frame stream. In 2bpp, white `01 01...`
shifted by one bit reads `10 10...` = yellow, while black `00` is unchanged.
Not a rendering bug: the same image rendered cleanly after a restart. It recurred
on the slave half, where the clock digits visibly shifted by about a pixel at the
boundary. Root cause: Waveshare's `DEV_SPI_SendData` bit-bangs SCLK/MOSI with no
delays (disassembled; it never uses the SPI block), so clock pulses are narrow
and uneven. Fix (2026-11-15): `epdconfig_g` sends bytes via `/dev/spidev0.0` in
`SPI_NO_CS` mode at 2 MHz, restoring GPIO 10/11 to ALT0 after `DEV_ModuleInit`;
chip select stays manual GPIO. `EPD_G_SPI=soft` forces the old bit-banging.

Bring-up test for the driver alone (run on the Pi, about 25 s):
```python
import sys; sys.path.insert(0, 'lib')
from PIL import Image, ImageDraw
from waveshare_epd import epd10in85g
e = epd10in85g.EPD(); print(e.init())
im = Image.new('RGB', (1360, 480), 'white'); d = ImageDraw.Draw(im)
d.rectangle((0, 0, 679, 239), fill='red'); d.rectangle((680, 240, 1359, 479), fill='yellow')
d.rectangle((600, 200, 760, 280), fill='black')
print(e.display(e.getbuffer(im))); e.sleep()
```
A healthy run logs BUSY released after about 17-20 s on `display`.

## Workflow and gotchas

- **Line endings:** `main.py` and `lib/waveshare_epd/epdconfig.py` (and
  `epd10in85.py`) are **CRLF**. Preserve CRLF when editing, or the whole file
  shows as changed. New files are LF.
- **Pushing:** the Mac remote is SSH (`git@github.com:n5ac/...`). Push from the
  Mac. The Pi pulls over HTTPS.
- **Pi has local, uncommitted edits to `main.py`** (real config/API settings,
  possibly other tweaks). Update with `git stash && git pull && git stash pop`.
  Never commit the Pi's config. Untracked secrets on the Pi:
  `claude_creds.json`, `usage.json`, tokens, logs.
- Stop the dashboard before hardware tests: `pkill -f main.py`.
- `pinctrl get 17,18,24,25` shows the live pin state (Bookworm).

## Display layouts

`DISPLAY_LAYOUT` (1 or 2, env var overrides) picks `render_display_1` (the
original, keep unchanged) or `render_display_2` (work calendar in column 1, all
weather in column 2, printer/EV in place of Gmail). Display 2's calendar comes
from a secret iCal URL in the gitignored `calendar.json`; never log that URL
(requests exceptions include it). The fetch runs in `calendar_fetch.py` as a
separate process (nice 19, 200 MB data cap, 180 s timeout): the first version
parsed in-process and made the Pi crawl until it was rebooted (2026-12-02).
It streams the feed and drops old VEVENTs before parsing, because a Google
feed holds years of meetings. `calendar_fetch.py calendar.json --timing`
prints time and peak memory per step. Overlays in Display 2
add `('ellipse', box, color)` and `('fill_white', rect, color, radius, holes)`,
which colors only the white pixels in a rounded rect so text stays black.

## Weather sources

- Open-Meteo: temperature, pressure, hourly and 5-day forecast (column 1,
  replacing the old system-load widget), AQI.
- Tempest (`ENABLE_TEMPEST`): local UDP broadcasts on port 50222, parsed by
  `tempest_listener_thread`. obs_st indexes: 2 wind avg, 4 dir, 8 RH, 10 UV,
  12 rain mm/min, 13 precip type, 14/15 strike dist/count. Overrides wind,
  humidity and UV while fresh. Rain: rolling 1 h and 24 h sums; rainy minutes
  persist in `tempest_rain.json` (gitignored). Lightning: rolling 1 h, memory only.
- bambulabs_api is vendored in `lib/`; use `mqtt_start()`, not `connect()`
  (which also streams the camera and saturated the Pi's Wi-Fi).

## Open items / ideas

- The clock shows the time of the last refresh (up to 5 min stale). Options:
  show "updated HH:MM" or shorten the interval (each refresh is a full ~20 s
  flash; check Waveshare's recommended minimum interval for the (G) panel first).
- Use red/yellow for alerts (high AQI, printer error, unread mail) by rendering
  in RGB.
- `PANEL_ROTATE_180` option if the enclosure mounts the panel inverted.
- systemd service: `epaper-dashboard.service` (see README). Runs as `n5ac`,
  stops with SIGINT so the panel deep-sleeps cleanly.

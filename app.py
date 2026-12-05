"""PrismLume — local LAN controller and light-show engine for Govee bulbs.

No Govee app, no ads. Full control over UDP (no cloud rate limit): on/off, brightness,
RGB color, drag-and-drop layout, effects, party themes, scenes, schedules and sunset automation.
"""
import os
import sys
import re
import time
import json
import socket
import random
import hmac
import math
import traceback
import threading
import collections
import requests
import shows
import music
from flask import Flask, jsonify, request, session, render_template_string

app = Flask(__name__)

API_BASE = "https://developer-api.govee.com"
VERSION = "2.33.0"
BUILD_DATE = "2026-12-04"

# config/data dir vs bundled resource dir (PyInstaller onefile + Docker friendly)
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    RES_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    RES_DIR = BASE_DIR
BASE_DIR = os.environ.get("PRISMLUME_DATA_DIR") or BASE_DIR


def _load_key():
    k = os.environ.get("GOVEE_API_KEY", "")
    if k:
        return k
    cfg = os.path.join(BASE_DIR, "config.json")
    try:
        with open(cfg) as f:
            return json.load(f).get("api_key", "")
    except Exception:
        return ""


API_KEY = _load_key()

# ---- error handlers (registered immediately after Flask()) ----
@app.errorhandler(400)
def e400(e): return jsonify(error="bad request", detail=str(e)), 400
@app.errorhandler(401)
def e401(e): return jsonify(error="unauthorized"), 401
@app.errorhandler(403)
def e403(e): return jsonify(error="forbidden — check GOVEE_API_KEY"), 403
@app.errorhandler(404)
def e404(e): return jsonify(error="not found"), 404
@app.errorhandler(405)
def e405(e): return jsonify(error="method not allowed"), 405
@app.errorhandler(413)
def e413(e): return jsonify(error="payload too large"), 413
@app.errorhandler(429)
def e429(e): return jsonify(error="rate limited — slow down"), 429
@app.errorhandler(500)
def e500(e): return jsonify(error="internal server error"), 500
@app.errorhandler(Exception)
def eany(e):
    traceback.print_exc()
    return jsonify(error="server error"), 500


# ---- PIN gate (optional: set a PIN to protect the app on your LAN) ----
def _load_secret():
    """Per-install random session secret (a hard-coded one lets anyone forge the PIN cookie)."""
    env = os.environ.get("PRISMLUME_SECRET")
    if env:
        return env
    path = os.path.join(BASE_DIR, "secret.key")
    try:
        with open(path, encoding="utf-8") as f:
            s = f.read().strip()
            if len(s) >= 32:
                return s
    except Exception:
        pass
    import secrets
    s = secrets.token_hex(32)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
    except Exception:
        pass
    return s


app.secret_key = _load_secret()
app.config["MAX_CONTENT_LENGTH"] = 48 * 1024 * 1024  # cap uploads / JSON bodies (a song for the Studio)


# ---- crash-safe JSON storage ----
_STARTUP_WARNINGS = []          # logged once _log exists (it is defined further down)
_json_lock = threading.RLock()


def _load_json(name, default, validate=None):
    """Read BASE_DIR/name. A corrupt or invalid file is set aside as name.corrupt-<time> and the
    last good copy (name.bak) is used instead, so one bad save can't wipe your setup."""
    p = os.path.join(BASE_DIR, name)
    if not os.path.exists(p):
        return default
    for path in (p, p + ".bak"):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return validate(data) if validate else data
        except FileNotFoundError:
            continue
        except Exception as e:
            if path == p:
                bad = f"{p}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
                try:
                    import shutil
                    shutil.copy2(p, bad)
                except Exception:
                    pass
                _STARTUP_WARNINGS.append(f"{name} could not be read ({e}); saved a copy as "
                                         f"{os.path.basename(bad)} and used the last good backup")
    return default


def _write_json(path, data):
    """Atomic write: unique temp file + os.replace, keeping the previous version as .bak."""
    import tempfile
    import shutil
    d = os.path.dirname(path) or "."
    with _json_lock:
        fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if os.path.exists(path):
                try:
                    shutil.copy2(path, path + ".bak")
                except Exception:
                    pass
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass
            raise


# ---- validators: everything loaded, restored from a backup or POSTed goes through these ----
def _num(v, lo, hi, default=None):
    try:
        f = float(v)
        if f != f:  # NaN
            return default
        return max(lo, min(hi, f))
    except (TypeError, ValueError):
        return default


def _rgb(c):
    if isinstance(c, (list, tuple)) and len(c) == 3:
        try:
            return [max(0, min(255, int(x))) for x in c]
        except (TypeError, ValueError):
            return None
    return None


def _ipv4(v):
    import ipaddress
    try:
        return str(ipaddress.IPv4Address(str(v).strip()))
    except ValueError:
        return None


def _v_layout(d):
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        x, y = _num(v.get("x"), 0, 1), _num(v.get("y"), 0, 1)
        if x is None or y is None:
            continue
        order = v.get("order")
        out[k] = {"x": x, "y": y, "order": int(order) if isinstance(order, (int, float)) and not isinstance(order, bool) else None}
    return out


def _v_names(d):
    return {k: v[:80] for k, v in (d.items() if isinstance(d, dict) else []) if isinstance(k, str) and isinstance(v, str)}


def _v_lan(d):
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        ip = _ipv4(v)
        if isinstance(k, str) and k.strip() and ip:
            out[k.strip()] = ip
    return out


def _v_scenes(d):
    out = {}
    for name, state in (d.items() if isinstance(d, dict) else []):
        if not isinstance(name, str) or not isinstance(state, dict):
            continue
        clean = {}
        for ip, c in state.items():
            ip2, c2 = _ipv4(ip), _rgb(c)
            if ip2 and c2:
                clean[ip2] = c2
        out[name[:60]] = clean
    return out


def _v_schedule(s):
    if not isinstance(s, dict):
        return None
    t = str(s.get("time", ""))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
        return None
    days = s.get("days")
    days = [int(x) for x in days if isinstance(x, int) and 0 <= x <= 6] if isinstance(days, list) else None
    colors = [c for c in (_rgb(c) for c in (s.get("colors") or [])) if c] or [[255, 0, 0]]
    eff = s.get("effect", "chase")
    return {"id": str(s.get("id") or f"sch{int(time.time() * 1000)}")[:64], "time": t, "days": days or None,
            "effect": eff if eff in EFFECTS else "chase", "colors": colors,
            "step_ms": int(_num(s.get("step_ms", 400), 50, 60000, 400)),
            "name": str(s.get("name", ""))[:60], "enabled": bool(s.get("enabled", True))}


def _v_schedules(d):
    return [x for x in (_v_schedule(s) for s in (d if isinstance(d, list) else [])) if x]


def _v_theme(cfg):
    if not isinstance(cfg, dict):
        return None
    effects = [e for e in (cfg.get("effects") or []) if isinstance(e, str) and e in EFFECTS]
    palettes = []
    for p in (cfg.get("palettes") or []):
        if isinstance(p, list):
            cols = [c for c in (_rgb(c) for c in p) if c]
            if cols:
                palettes.append(cols)
    out = {"effects": effects, "palettes": palettes,
           "order": [o for o in (cfg.get("order") or []) if isinstance(o, str)]}
    if isinstance(cfg.get("interval"), (int, float)) and not isinstance(cfg.get("interval"), bool):
        out["interval"] = int(_num(cfg["interval"], 3, 3600, 20))
    if cfg.get("transition") in ("curtain", "blackout", "flash", "none"):
        out["transition"] = cfg["transition"]
    return out


def _v_themes(d):
    out = {}
    for k, v in (d.items() if isinstance(d, dict) else []):
        t = _v_theme(v)
        if isinstance(k, str) and t is not None:
            out[k[:40]] = t
    return out


def _v_automation(d):
    d = d if isinstance(d, dict) else {}
    out = dict(AUTOMATION_DEFAULTS)
    out.update({k: bool(d[k]) for k in ("enabled", "on_at_sunset", "off_at_sunrise") if k in d})
    for k, lo, hi in (("lat", -90, 90), ("lon", -180, 180)):
        if k in d and _num(d[k], lo, hi) is not None:
            out[k] = _num(d[k], lo, hi)
    if isinstance(d.get("theme"), str):
        out["theme"] = d["theme"][:40]
    if d.get("effect") in EFFECTS:
        out["effect"] = d["effect"]
    cols = [c for c in (_rgb(c) for c in (d.get("colors") or [])) if c]
    if cols:
        out["colors"] = cols
    if "step_ms" in d:
        out["step_ms"] = int(_num(d["step_ms"], 50, 60000, 400))
    for k in ("zip", "city", "state"):
        if isinstance(d.get(k), str):
            out[k] = d[k][:60]
    # "Turn off at": "" = sunrise, otherwise HH:MM (24 h)
    t = d.get("off_time", out.get("off_time", ""))
    out["off_time"] = t if isinstance(t, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t) else ""
    return out


AUTOMATION_DEFAULTS = {"enabled": False, "lat": 36.1699, "lon": -115.1398, "on_at_sunset": True,
                       "off_at_sunrise": True, "theme": "", "effect": "solid",
                       "colors": [[255, 200, 120]], "step_ms": 400, "off_time": ""}


# ---- settings (port, extra allowed host names) ----
def _v_settings(d):
    d = d if isinstance(d, dict) else {}
    port = d.get("port")
    port = int(port) if isinstance(port, (int, float)) and not isinstance(port, bool) and 1024 <= port <= 65535 else None
    hosts = [h.strip().lower()[:100] for h in (d.get("allowed_hosts") or []) if isinstance(h, str) and h.strip()]
    mm = d.get("manual_minutes", 60)
    mm = int(mm) if isinstance(mm, (int, float)) and not isinstance(mm, bool) else 60
    unit = d.get("temp_unit") if d.get("temp_unit") in ("F", "C") else "F"
    return {"port": port, "allowed_hosts": hosts[:20], "manual_minutes": max(0, min(mm, 720)),
            "temp_unit": unit, "autostart": bool(d.get("autostart"))}


SETTINGS = _load_json("settings.json", _v_settings({}), _v_settings)
RUNNING_PORT = None  # set at startup


# ---- PIN: stored as a salted PBKDF2 hash, with a lockout after repeated wrong guesses ----
def _pin_path():
    return os.path.join(BASE_DIR, "pin.txt")


def _hash_pin(pin, salt=None):
    import hashlib
    import secrets
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200_000).hex()
    return f"pbkdf2${salt}${h}"


def _check_pin(pin, stored):
    if not stored.startswith("pbkdf2$"):
        return hmac.compare_digest(pin.encode(), stored.encode())
    try:
        _, salt, _h = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(_hash_pin(pin, salt).encode(), stored.encode())


def _load_pin():
    try:
        with open(_pin_path(), encoding="utf-8") as f:
            stored = f.read().strip()
    except Exception:
        return ""
    if stored and not stored.startswith("pbkdf2$"):   # upgrade an old plain-text PIN in place
        stored = _hash_pin(stored)
        _save_pin(stored)
    return stored


def _save_pin(stored):
    try:
        with open(_pin_path(), "w", encoding="utf-8") as f:
            f.write(stored)
    except Exception:
        pass


PIN = _load_pin()
_pin_fails = {}   # remote address -> (fail count, locked until)


# ---- host check: blocks DNS-rebinding (a website pointing its own domain name at your PC) ----
def _host_allowed(host):
    import ipaddress
    name = (host or "").rsplit(":", 1)[0].strip("[]").lower() if not (host or "").startswith("[") \
        else (host or "")[1:].split("]")[0].lower()
    if not name:
        return True
    try:
        ipaddress.ip_address(name)
        return True                                   # any IP address
    except ValueError:
        pass
    if "." not in name:                               # localhost, "nas", "my-pc": single-label LAN names
        return True
    if name.endswith((".local", ".lan", ".home", ".internal", ".localhost", ".home.arpa", ".ts.net")):
        return True
    if name == socket.gethostname().lower() or name in SETTINGS.get("allowed_hosts", []):
        return True
    return False


@app.before_request
def _host_gate():
    if not _host_allowed(request.host):
        return jsonify(error=f"host '{request.host}' is not allowed — add it under ⚙️ Settings → "
                             f"Allowed host names if you use a custom domain"), 403
    return None


@app.before_request
def _origin_gate():
    """Block cross-site writes (CSRF): a web page you visit must not be able to drive your lights
    or overwrite your config. Browsers always send Origin on cross-site POSTs."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    origin = request.headers.get("Origin")
    if not origin:  # same-origin fetches from older browsers, curl, Siri shortcuts, Stream Deck
        return None
    from urllib.parse import urlparse
    if urlparse(origin).netloc.lower() != (request.host or "").lower():
        return jsonify(error="cross-origin request blocked"), 403
    return None


@app.before_request
def _auth_gate():
    if not PIN or session.get("authed"):
        return None
    pub = ("/api/auth/status", "/api/auth/login", "/version", "/ping", "/layout", "/setup", "/")
    if request.path in pub or request.path.startswith("/assets") or request.path.startswith("/static"):
        return None
    # trigger URLs (Siri, Stream Deck) can't log in, so they carry a per-scene signed token instead
    if request.path.startswith("/trigger/"):
        name = request.view_args.get("name", "") if request.view_args else ""
        if hmac.compare_digest(request.args.get("k", ""), _trigger_token(name)):
            return None
    return jsonify(error="PIN required"), 401


def _trigger_token(name):
    return hmac.new(app.secret_key.encode(), ("trigger:" + name).encode(), "sha256").hexdigest()[:20]


@app.route("/api/auth/status")
def api_auth_status():
    return jsonify(pin_set=bool(PIN), authed=bool(session.get("authed")))


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    who = request.remote_addr or "?"
    fails, until = _pin_fails.get(who, (0, 0.0))
    if time.time() < until:
        return jsonify(error=f"too many wrong PINs — try again in {int(until - time.time()) + 1}s"), 429
    body = request.get_json(force=True) or {}
    pin = str(body.get("pin", "")).strip()
    if not PIN or _check_pin(pin, PIN):
        _pin_fails.pop(who, None)
        session["authed"] = True
        _log("auth: unlocked")
        return jsonify(ok=True)
    fails += 1
    # 5 free tries, then 30 s, 60 s, 120 s ... capped at 15 minutes
    lock = min(900, 30 * 2 ** (fails - 5)) if fails >= 5 else 0
    _pin_fails[who] = (fails, time.time() + lock)
    _log(f"auth: wrong PIN from {who} ({fails})")
    return jsonify(error="wrong PIN" + (f" — locked for {lock}s" if lock else "")), 401


@app.route("/api/auth/set", methods=["POST"])
def api_auth_set():
    global PIN
    if PIN and not session.get("authed"):
        return jsonify(error="PIN required"), 401
    body = request.get_json(force=True) or {}
    pin = str(body.get("pin", "")).strip()
    if not pin:
        return jsonify(error="PIN cannot be empty"), 400
    if len(pin) < 4:
        return jsonify(error="use at least 4 digits"), 400
    PIN = _hash_pin(pin)
    _save_pin(PIN)
    session["authed"] = True
    _log("auth: PIN set")
    return jsonify(ok=True)


@app.route("/api/auth/clear", methods=["POST"])
def api_auth_clear():
    global PIN
    if PIN and not session.get("authed"):
        return jsonify(error="PIN required"), 401
    PIN = ""
    _save_pin("")
    session["authed"] = True
    _log("auth: PIN cleared")
    return jsonify(ok=True)


# ---- Govee API client ----
def _hdr():
    return {"Govee-API-Key": API_KEY, "Content-Type": "application/json"}


_devices_cache = {"t": 0.0, "data": None}
_devices_lock = threading.Lock()


def list_devices(max_age=60):
    """Govee cloud device list, cached briefly: the sidebar, scan and layout all ask for it,
    and each uncached call can block up to 15s offline and burns the cloud rate limit."""
    with _devices_lock:
        if _devices_cache["data"] is not None and time.time() - _devices_cache["t"] < max_age:
            return _devices_cache["data"]
    r = requests.get(f"{API_BASE}/v1/devices", headers=_hdr(), timeout=15)
    r.raise_for_status()
    data = r.json()
    with _devices_lock:
        _devices_cache.update(t=time.time(), data=data)
    return data


def control(device, model, cmd):
    body = {"device": device, "model": model, "cmd": cmd}
    r = requests.put(f"{API_BASE}/v1/devices/control", headers=_hdr(), json=body, timeout=15)
    r.raise_for_status()
    return r.json()


def get_state(device, model):
    r = requests.get(f"{API_BASE}/v1/devices/state",
                     params={"device": device, "model": model}, headers=_hdr(), timeout=15)
    r.raise_for_status()
    return r.json()


# ---- LAN control (UDP port 4003) — bypasses the cloud 10/min/bulb rate limit ----
LAN_PORT = 4003


LAN_MAP = _load_json("lan_devices.json", {}, _v_lan)  # {device_id: ip}


def _known_ip(ip):
    """Only send LAN commands to bulbs PrismLume knows about (not to any address a request names)."""
    ip = _ipv4(ip)
    return ip if ip and ip in LAN_MAP.values() else None

# last-known LAN state per bulb ip — served by /api/current so the dashboard mirrors live colors
CURRENT = {}


def lan_control(ip, cmd, data):
    """Fire-and-forget UDP command to a bulb's LAN API (no ACK, no rate limit)."""
    msg = json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(msg, (ip, LAN_PORT))
        s.close()
    except Exception:
        pass  # one bulb offline must not kill the whole effect


def lan_color(ip, rgb):
    s = CURRENT.setdefault(ip, {})
    s.update({"r": int(rgb[0]), "g": int(rgb[1]), "b": int(rgb[2])})
    lan_control(ip, "colorwc", {"color": {"r": rgb[0], "g": rgb[1], "b": rgb[2]}, "colorTemInKelvin": 0})


def lan_turn(ip, on):
    CURRENT.setdefault(ip, {})["on"] = bool(on)
    lan_control(ip, "turn", {"value": 1 if on else 0})
    if not on:
        # "off" is a one-shot that MUST land — retry so a dropped UDP packet
        # doesn't leave the bulb stuck on (sunrise-off missed 5 bulbs this way)
        for _ in range(2):
            time.sleep(0.15)
            lan_control(ip, "turn", {"value": 0})


def lan_brightness(ip, pct):
    CURRENT.setdefault(ip, {})["brightness"] = int(pct)
    lan_control(ip, "brightness", {"value": int(pct)})


def _kelvin_rgb(k):
    """Approximate on-screen colour of a white at k kelvin (for the dashboard's bulb glow)."""
    import math as _m
    t = k / 100.0
    r = 255 if t <= 66 else 329.7 * (t - 60) ** -0.1332
    g = 99.47 * _m.log(t) - 161.1 if t <= 66 else 288.1 * (t - 60) ** -0.0755
    b = 255 if t >= 66 else (0 if t <= 19 else 138.5 * _m.log(t - 10) - 305.0)
    return [int(max(0, min(255, v))) for v in (r, g, b)]


def lan_kelvin(ip, k):
    """Tunable white: the bulb's own white mode (warmer/cooler), not an RGB mix."""
    k = int(max(2000, min(9000, int(k))))
    s = CURRENT.setdefault(ip, {})
    r, g, b = _kelvin_rgb(k)
    s.update({"r": r, "g": g, "b": b, "kelvin": k})
    lan_control(ip, "colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": k})


# ---- reachability / offline indicator (throttled background probe) ----
ONLINE = {}  # {ip: bool}
_offline_count = {}  # {ip: consecutive missed checks}
_first_miss = {}     # {ip: when it stopped answering}
_offline_alerted = set()   # bulbs we've sent an "offline" alert for
_ALERT_AFTER_S = 300  # phone alert only for real outages: Wi-Fi bulbs blip out for a minute or two
_OFFLINE_AFTER = 3   # missed checks (30 s apart) before a bulb shows offline / counts as unplugged
_online_thread = None
_online_thread_lock = threading.Lock()
_ONLINE_INTERVAL = 30  # seconds between full sweeps


_ping_usable = None   # None = not checked yet


def _ping_works():
    """Can this process run ping at all? (Not as a non-root user in some Docker setups.)
    If it can't, the offline indicator stays quiet instead of showing every bulb as offline."""
    global _ping_usable
    if _ping_usable is None:
        import subprocess
        import platform as _plat
        cmd = ["ping", "-n", "1", "-w", "500", "127.0.0.1"] if _plat.system() == "Windows" \
            else ["ping", "-c", "1", "-W", "1", "127.0.0.1"]
        try:
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _ping_usable = r.returncode == 0
        except Exception:
            _ping_usable = False
        if not _ping_usable:
            _log("ping is not available here — the offline indicator is turned off")
    return _ping_usable


def _probe_ip(ip):
    import subprocess
    import platform as _plat
    # CREATE_NO_WINDOW keeps the Windows ping from flashing a console window
    # on every sweep (it is absent on POSIX, hence getattr).
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        import ipaddress
        ip = str(ipaddress.ip_address(str(ip).strip()))  # never pass e.g. "-f" through to ping
    except ValueError:
        return False
    if not _ping_works():
        return True          # can't tell: don't claim the bulb is offline
    try:
        # 2 s, not 1 s: bulbs on weak or power-saving Wi-Fi often take 0.5–1 s to answer
        if _plat.system() == "Windows":
            cmd = ["ping", "-n", "1", "-w", "2000", ip]
        else:
            cmd = ["ping", "-c", "1", "-W", "2", ip]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=4,
                           creationflags=no_win)
        if r.returncode == 0:
            return True
    except Exception:
        pass
    # no ping answer: ask the bulb itself before calling it offline (some ignore the odd ping)
    try:
        return ip in _query_status([ip], timeout=1.0)
    except Exception:
        return False


def _offline_alerts_on():
    """Only notify about offline/online bulbs while a show is actually running (night per the
    sunset automation, or a manual effect/party). During the day the bulbs are off on purpose,
    so going quiet isn't news worth a phone notification."""
    return bool(_show_running()) or _is_night() is True


def _online_loop():
    while True:
        try:
            ips = list(LAN_MAP.values())
            alerts = _offline_alerts_on()
            for ip in ips:
                now_up = _probe_ip(ip)
                misses = _offline_count.get(ip, 0)
                _offline_count[ip] = 0 if now_up else misses + 1
                # show "offline" only after three missed checks (~90 s): Wi-Fi bulbs go quiet now and then
                ONLINE[ip] = now_up or misses + 1 < _OFFLINE_AFTER
                name = NAMES.get(next((d for d, i in LAN_MAP.items() if i == ip), ""), ip)
                if now_up:
                    _first_miss.pop(ip, None)
                    if ip in _offline_alerted:
                        _offline_alerted.discard(ip)
                        if alerts:
                            _event("online", f"💡 {name} is back online", "", key=f"online:{ip}")
                else:
                    since = _first_miss.setdefault(ip, time.time())
                    if ip not in _offline_alerted and time.time() - since >= _ALERT_AFTER_S:
                        _offline_alerted.add(ip)
                        if alerts:
                            _event("offline", f"💡 {name} is offline", "It hasn't answered for 5 minutes. "
                                   "Check it has power and Wi-Fi.", key=f"offline:{ip}")
                if now_up and misses >= _OFFLINE_AFTER:
                    # a bulb was unplugged / lost power and just came back: smart bulbs power up ON,
                    # so put it straight back into whatever state it should be in right now
                    try:
                        _on_bulb_back(ip)
                    except Exception:
                        traceback.print_exc()
            for stale in [ip for ip in list(ONLINE.keys()) if ip not in ips]:
                ONLINE.pop(stale, None)
        except Exception:
            pass
        time.sleep(_ONLINE_INTERVAL)


def _ensure_online_thread():
    global _online_thread
    with _online_thread_lock:
        if _online_thread is None or not _online_thread.is_alive():
            _online_thread = threading.Thread(target=_online_loop, daemon=True)
            _online_thread.start()


def _hsv(h, s=1.0, v=1.0):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return [int(r * 255), int(g * 255), int(b * 255)]


# ---- effects engine (LAN UDP, no rate limit) ----
_effect_thread = None
_effect_stop = threading.Event()


def _bulb_positions(ip_list):
    """(x, y) of each bulb on the layout canvas, in show order; bulbs with no saved
    position are spread along a line so spatial shows still work."""
    ip2dev = {ip: dev for dev, ip in LAN_MAP.items()}
    pts = []
    for k, ip in enumerate(ip_list):
        p = LAYOUT.get(ip2dev.get(ip), {}) if isinstance(LAYOUT, dict) else {}
        try:
            pts.append((float(p["x"]), float(p["y"])))
        except (KeyError, TypeError, ValueError):
            pts.append((k / max(len(ip_list) - 1, 1), 0.5))
    return pts


def _show_speed(step_ms):
    return max(0.5, min(2.0, (400.0 / max(step_ms, 50)) ** 0.5))


# how long one effect needs to "play its part" before a party moves on
PART_MIN, PART_MAX = 10.0, 60.0
_AMBIENT = {  # no start or end of their own: give them a good look
    "twinkle": 15, "fire": 15, "strobe": 8, "sparkle": 15, "police": 12, "disco": 12, "jacko": 15,
    "confetti": 15, "fireflies": 18, "fireplace": 18, "movie": 15, "candycane": 12, "marquee": 12,
    "ocean": 18, "aurora": 20, "snowfall": 20, "star": 15, "ornament": 15,
    "lightning": 20, "thunderstorm": 20, "solid": 10, "gradient": 10,
}


def _effect_length(effect, n, nc, step_ms):
    """Seconds for one complete performance of `effect` on n bulbs: whole laps, sweeps or
    breaths (repeated until it has had at least PART_MIN), or the full story for effects
    that have an ending (countdown, sunset, the drop, stacker, bounce)."""
    n = max(int(n), 1)
    nc = max(int(nc), 1)
    s = max(int(step_ms), 50) / 1000.0
    if effect in shows.SHOWS:
        return round(shows.SHOWS[effect].length(n) / _show_speed(step_ms), 2)
    # effects that finish by themselves
    if effect == "countdown":
        return max(s, 3.0) + 1.5
    if effect == "sunset":
        return 6 * 20 + 9 * 3 + 1
    if effect in _AMBIENT:
        return float(_AMBIENT[effect])
    cycle = {
        "chase": n * s * nc,                       # every bulb has worn every colour
        "wave": n * s,
        "meteor": n * s,
        "comet": n * max(s, .08),
        "drip": n * max(s, .15),
        "rainbowsnake": n * max(s, .1),
        "snake2": n * max(s, .11),
        "icicle": n * (0.6 + max(s, .12)),
        "snakegrow": n * max(s, .12),
        "larson": 2 * (n - 1) * max(s, .08),       # there and back
        "snake": 2 * (n - 1) * max(s, .12),
        "breathe": 19 * s * 2,                     # two full breaths
        "heartbeat": 8 * (0.5 + max(s, .9)),       # eight beats
        "sos": 2 * 5.8,                            # SOS twice
        "rainbow": 25 * max(s, .08),               # one full turn of the colour wheel
        "pendulum": 2 * math.pi / 0.12 * max(s, .06),
        "plasma": 2 * math.pi / 0.06 * max(s, .06),
        "fireworks": 10 * 1.5,                     # ten bursts
    }.get(effect, 15.0)
    cycle = max(cycle, 0.5)
    reps = max(1, math.ceil(PART_MIN / cycle))     # whole cycles only: never cut one mid-way
    total = cycle * reps
    while total > PART_MAX and reps > 1:
        reps -= 1
        total = cycle * reps
    return round(total, 2)


@app.route("/api/effect_lengths")
def api_effect_lengths():
    """Natural length of every effect for this many bulbs at this speed (used by the preview)."""
    try:
        n = int(request.args.get("n", len(LAN_MAP) or 10))
        step = int(request.args.get("step_ms", 400))
        nc = int(request.args.get("nc", 3))
    except ValueError:
        return jsonify(error="n, step_ms and nc must be numbers"), 400
    return jsonify({e: _effect_length(e, n, nc, step) for e in EFFECTS})


def _worth_sending(prev, c, age):
    """Skip colour changes too small to see (fewer packets for the bulbs to chew through),
    but always send going fully dark, any real change, and a refresh every 2 s so a dropped
    UDP packet can't leave a bulb on the wrong colour."""
    if prev is None or age >= 2.0:
        return True
    if c == prev:
        return False
    if max(c) == 0:
        return True
    return max(abs(a - b) for a, b in zip(c, prev)) >= 6


def _run_show(ip_list, effect, colors, step_ms):
    """Drive a frame-based show from shows.py at ~14 fps, only sending colours that changed.
    The speed slider scales show time (400 ms = normal speed)."""
    is_song = effect == "songsync"          # a song played by the phone app (beat map, not live audio)
    is_seq = effect == "sequence"           # a song choreographed note by note (sequences/*.json)
    if is_seq:
        show = shows.SequenceShow(_bulb_positions(ip_list), SEQ_NOW["seq"])
    else:
        show = shows.SHOWS["musicsync" if is_song else effect](_bulb_positions(ip_list), colors)
    is_music = getattr(show, "MUSIC", False) and not is_song
    # music runs in real time and refreshes faster so beats land on time
    speed = 1.0 if (is_music or is_song or is_seq) else _show_speed(step_ms)
    tick = 0.04 if (is_music or is_song) else 0.03 if is_seq else 0.07
    if is_music:
        music.LISTENER.acquire()
    try:
        for ip in ip_list:
            lan_turn(ip, True)
            lan_brightness(ip, 100)
        sent, sent_at = {}, {}
        t, last = 0.0, time.monotonic()
        while not _effect_stop.is_set():
            now = time.monotonic()
            t += (now - last) * speed
            last = now
            if is_seq:
                st = time.time() - SEQ_NOW["start_at"]
                if st > show.duration + 0.5:
                    _log(f"song show finished: {SEQ_NOW['title']}")
                    threading.Thread(target=_after_song, daemon=True).start()
                    break
                frame = show.frame(st)
            elif is_song:
                snap = _song_snapshot()
                if snap["ended"]:
                    _log("song show finished")
                    threading.Thread(target=_after_song, daemon=True).start()
                    break
                frame = show.frame(t, snap)
            else:
                frame = show.frame(t, music.LISTENER.snapshot()) if is_music else show.frame(t)
            for ip, c in zip(ip_list, frame):
                c = shows.clamp(c)
                if _worth_sending(sent.get(ip), c, now - sent_at.get(ip, 0.0)):
                    sent[ip], sent_at[ip] = c, now
                    lan_color(ip, c)
            _effect_stop.wait(tick)
    finally:
        if is_music:
            music.LISTENER.release()


# ---- song shows from the phone app: the phone analyses the song, then plays it in sync ----
SONG = {"beats": [], "energy": [], "duration": 0.0, "start_at": 0.0, "title": "", "step": 0.5}


def _song_snapshot(now=None):
    """The same shape music.py's live listener gives MusicSync, but read from the song's beat map
    against the shared clock, so the lights land on the beat as the phone plays the song."""
    import bisect
    now = time.time() if now is None else now
    t = now - SONG["start_at"]
    if t < 0 or t > SONG["duration"]:
        return {"silent": True, "beats": 0, "bass": 0.0, "level": 0.0, "intense": False, "treble": 0.0,
                "ended": t > SONG["duration"]}
    n = bisect.bisect_right(SONG["beats"], t)
    since = t - SONG["beats"][n - 1] if n else 9.0
    en = SONG["energy"]
    i = min(int(t / SONG["step"]), len(en) - 1) if en else -1
    level = en[i] if i >= 0 else 0.5
    avg = (sum(en) / len(en)) if en else 0.5
    return {"silent": level < 0.03, "beats": n, "bass": max(0.0, 1.0 - since / 0.35) * (0.4 + 0.6 * level),
            "level": level, "intense": bool(en) and level > max(0.35, avg * 1.3), "treble": level * 0.5,
            "ended": False}


@app.route("/api/music/song", methods=["POST"])
def api_music_song():
    """Phone app: {title, duration, beats: [seconds], energy: [0..1 every `step` s], step, start_at}
    (start_at in this server's clock — the phone reads it from /ping). Lights follow the song."""
    body = request.get_json(force=True) or {}
    try:
        beats = sorted(float(b) for b in (body.get("beats") or [])[:20000] if 0 <= float(b) < 3600)
        energy = [max(0.0, min(1.0, float(e))) for e in (body.get("energy") or [])[:20000]]
        duration = max(1.0, min(float(body.get("duration", 0)), 3600.0))
        start_at = float(body.get("start_at", time.time() + 1))
        step = max(0.05, min(float(body.get("step", 0.5)), 5.0))
    except (TypeError, ValueError):
        return jsonify(error="beats, energy, duration and start_at must be numbers"), 400
    if not beats:
        return jsonify(error="no beats in this song"), 400
    if not -5 < start_at - time.time() < 60:
        return jsonify(error="start_at must be within a minute of now (check the phone's clock sync)"), 400
    ips = _ordered_ips()
    if not ips:
        return jsonify(error="no lights set up"), 400
    _note_song_starting()
    SONG.update(beats=beats, energy=energy, duration=duration, start_at=start_at, step=step,
                title=str(body.get("title", ""))[:80])
    _party_stop.set()
    colors = _clean_colors(body.get("colors")) if body.get("colors") else [[255, 0, 0]]
    _log(f"song show: {SONG['title'] or 'song'} ({len(beats)} beats, {duration:.0f}s)")
    start_effect(ips, "songsync", colors, 400)
    return jsonify(ok=True, starts_in=round(start_at - time.time(), 2), beats=len(beats))


@app.route("/api/music/song/stop", methods=["POST"])
def api_music_song_stop():
    """Stop the song show. {"resume": true} (the song player's own Stop) brings back the show that
    was on before the song; without it (the main Stop button) everything stays off."""
    body = request.get_json(silent=True) or {}
    SONG.update(duration=0.0)
    if _effect_name in ("songsync", "sequence"):
        _effect_stop.set()
    if body.get("resume"):
        threading.Thread(target=_after_song, daemon=True).start()
    else:
        _before_song["show"] = False
    return jsonify(stopped=True)


# ---- song shows choreographed note by note: <data>/sequences/<name>.json (+ <name>.mp3) ----
# Made with scripts/sequence_song.py. The song file stays on this PC: it's only played back here.
SEQ_NOW = {"seq": None, "name": "", "title": "", "start_at": 0.0}
_SEQ_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


def _seq_dir():
    return os.path.join(BASE_DIR, "sequences")


def _load_sequence(name):
    if not _SEQ_NAME.match(name or ""):
        return None
    try:
        with open(os.path.join(_seq_dir(), name + ".json"), encoding="utf-8") as f:
            seq = json.load(f)
        return seq if isinstance(seq.get("notes"), list) and float(seq.get("duration", 0)) > 0 else None
    except (OSError, ValueError, TypeError):
        return None


@app.route("/api/sequences")
def api_sequences():
    out = []
    try:
        names = sorted(f[:-5] for f in os.listdir(_seq_dir()) if f.endswith(".json"))
    except OSError:
        names = []
    for name in names:
        seq = _load_sequence(name)
        if seq:
            out.append({"name": name, "title": str(seq.get("title") or name)[:80],
                        "duration": seq["duration"], "bpm": seq.get("bpm", 0), "notes": len(seq["notes"]),
                        "audio": os.path.exists(os.path.join(_seq_dir(), name + ".mp3"))})
    return jsonify(out)


@app.route("/api/sequence/<name>/audio")
def api_sequence_audio(name):
    from flask import send_file
    path = os.path.join(_seq_dir(), name + ".mp3")
    if not _SEQ_NAME.match(name) or not os.path.exists(path):
        return jsonify(error="no song file for that show"), 404
    return send_file(path, mimetype="audio/mpeg", conditional=True)


@app.route("/api/sequence/play", methods=["POST"])
def api_sequence_play():
    """{name, start_at?}: start_at is when the song starts, in this server's clock (the page or
    phone plays the song itself and asks for the lights to start at the same moment)."""
    body = request.get_json(force=True) or {}
    if isinstance(body.get("seq"), dict):          # the Studio previewing unsaved changes on the house
        try:
            seq = _clean_sequence(body["seq"])
        except ValueError as e:
            return jsonify(error=str(e)), 400
        body.setdefault("name", "studio-preview")
    else:
        seq = _load_sequence(str(body.get("name", "")))
    if not seq:
        return jsonify(error="no song show by that name"), 404
    try:
        start_at = float(body.get("start_at", time.time() + 1.5))
    except (TypeError, ValueError):
        return jsonify(error="start_at must be a number"), 400
    # start_at may be in the past (the Studio playing from the middle of the song), but not by more
    # than the song lasts, and at most a minute ahead
    if not -(seq["duration"] + 5) < start_at - time.time() < 60:
        return jsonify(error="start_at must be within a minute of now"), 400
    ips = _ordered_ips()
    if not ips:
        return jsonify(error="no lights set up"), 400
    _note_song_starting()
    SEQ_NOW.update(seq=seq, name=body["name"], title=str(seq.get("title") or body["name"])[:80], start_at=start_at)
    _party_stop.set()
    _log(f"song show: {SEQ_NOW['title']} ({len(seq['notes'])} notes, {seq['duration']:.0f}s)")
    start_effect(ips, "sequence", [[255, 0, 0]], 400)
    return jsonify(ok=True, starts_in=round(start_at - time.time(), 2), title=SEQ_NOW["title"])


# ---- Show Studio: edit a song show next to its waveform, make new ones from any song ----
def _clean_sequence(d):
    """Check a song show sent by the Studio and keep only what PrismLume uses."""
    import math as _m

    def num(v, lo, hi, name):
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number")
        if not _m.isfinite(v):
            raise ValueError(f"{name} must be a number")
        return max(lo, min(hi, v))

    if not isinstance(d, dict):
        raise ValueError("the show must be an object")
    dur = num(d.get("duration"), 1, 3600, "duration")

    def events(key, fields, limit=50000):
        out = []
        for e in (d.get(key) or [])[:limit]:
            if isinstance(e, dict):
                out.append({f: num(e.get(f, dflt), lo, hi, f"{key}.{f}") for f, (lo, hi, dflt) in fields.items()})
        return sorted(out, key=lambda e: e["t"])

    seq = {"version": 1, "duration": dur, "title": str(d.get("title") or "Song show")[:80],
           "bpm": num(d.get("bpm", 0), 0, 400, "bpm"),
           "notes": events("notes", {"t": (0, dur, 0), "midi": (0, 140, 60), "pos": (0, 1, 0.5), "v": (0, 1, 1)}),
           "hits": events("hits", {"t": (0, dur, 0), "v": (0, 1, 1)}),
           "bangs": events("bangs", {"t": (0, dur, 0), "v": (0, 1, 1)}, limit=5000)}
    secs = []
    for s_ in (d.get("sections") or [])[:200]:
        if not isinstance(s_, dict):
            continue
        sec = {"t": num(s_.get("t"), 0, dur, "section start"), "end": num(s_.get("end", dur), 0, dur, "section end"),
               "level": num(s_.get("level", 0.6), 0, 1, "section level")}
        if s_.get("palette"):
            pal = _clean_colors(s_["palette"])
            if pal:
                sec["palette"] = pal[:8]
        secs.append(sec)
    secs.sort(key=lambda x: x["t"])
    if not secs or secs[0]["t"] > 0:
        secs.insert(0, {"t": 0.0, "end": secs[0]["t"] if secs else dur, "level": 0.6})
    seq["sections"] = secs
    blocks = []
    for b in (d.get("blocks") or [])[:2000]:
        if isinstance(b, dict) and b.get("kind") in shows.BLOCK_KINDS:
            t0, t1 = num(b.get("t"), 0, dur, "block start"), num(b.get("end"), 0, dur, "block end")
            if t1 > t0:
                blocks.append({"t": t0, "end": t1, "kind": b["kind"]})
    seq["blocks"] = sorted(blocks, key=lambda b: b["t"])
    if isinstance(d.get("loudness"), list):
        seq["loudness"] = [num(v, 0, 1, "loudness") for v in d["loudness"][:20000]]
        seq["loudness_step"] = num(d.get("loudness_step", 0.25), 0.05, 5, "loudness_step")
    return seq


def _seq_slug(title):
    slug = re.sub(r"[^a-z0-9]+", "-", str(title).lower()).strip("-")[:60] or "song-show"
    return slug if _SEQ_NAME.match(slug) else "song-show"


@app.route("/api/sequence/<name>")
def api_sequence_get(name):
    seq = _load_sequence(name)
    if not seq:
        return jsonify(error="no song show by that name"), 404
    seq.setdefault("blocks", [])
    seq["name"] = name
    seq["audio"] = os.path.exists(os.path.join(_seq_dir(), name + ".mp3"))
    return jsonify(seq)


@app.route("/api/sequence/<name>", methods=["PUT"])
def api_sequence_save(name):
    if not _SEQ_NAME.match(name or ""):
        return jsonify(error="names are lowercase letters, numbers and dashes"), 400
    try:
        seq = _clean_sequence(request.get_json(force=True))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    os.makedirs(_seq_dir(), exist_ok=True)
    _write_json(os.path.join(_seq_dir(), name + ".json"), seq)
    _log(f"studio: saved {seq['title']} ({len(seq['bangs'])} bangs, {len(seq['blocks'])} effect blocks)")
    return jsonify(saved=True, name=name)


@app.route("/api/sequence/<name>", methods=["DELETE"])
def api_sequence_delete(name):
    if not _SEQ_NAME.match(name or ""):
        return jsonify(error="no song show by that name"), 404
    gone = 0
    for ext in (".json", ".mp3", ".json.bak"):
        try:
            os.remove(os.path.join(_seq_dir(), name + ext))
            gone += 1
        except OSError:
            pass
    if not gone:
        return jsonify(error="no song show by that name"), 404
    _log(f"studio: deleted song show {name}")
    return jsonify(deleted=True)


@app.route("/api/sequence/<name>/audio", methods=["PUT"])
def api_sequence_audio_save(name):
    """The song file itself (MP3), so the dashboard and phone can play it."""
    if not _SEQ_NAME.match(name or ""):
        return jsonify(error="names are lowercase letters, numbers and dashes"), 400
    data = request.get_data()
    if len(data) < 1000 or not (data[:3] == b"ID3" or (data[0] == 0xFF and data[1] & 0xE0 == 0xE0)):
        return jsonify(error="that isn't an MP3 file"), 400
    os.makedirs(_seq_dir(), exist_ok=True)
    with open(os.path.join(_seq_dir(), name + ".mp3"), "wb") as f:
        f.write(data)
    return jsonify(saved=True, bytes=len(data))


@app.route("/api/sequence/analyse", methods=["POST"])
def api_sequence_analyse():
    """New show from a song: the browser decodes the MP3 and sends mono 16-bit samples at 22050 Hz;
    PrismLume finds the notes, bangs and sections and saves a first draft to edit."""
    import numpy as np
    import songmap
    title = (request.args.get("title") or "Song show").strip()[:80] or "Song show"
    name = _seq_slug(request.args.get("name") or title)
    raw = request.get_data()
    if len(raw) < songmap.SR * 2 * 4:
        return jsonify(error="the song is too short (under 4 seconds)"), 400
    x = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    try:
        seq = songmap.analyse(x)
    except Exception as e:
        return jsonify(error=f"couldn't read that song: {e}"), 400
    seq["title"] = title
    seq["blocks"] = []
    os.makedirs(_seq_dir(), exist_ok=True)
    _write_json(os.path.join(_seq_dir(), name + ".json"), _clean_sequence(seq))
    _log(f"studio: new song show {title} ({len(seq['notes'])} notes, {len(seq['bangs'])} bangs, {seq['duration']:.0f}s)")
    return jsonify(name=name, title=title, duration=seq["duration"], notes=len(seq["notes"]),
                   bangs=len(seq["bangs"]), sections=len(seq["sections"]), bpm=seq["bpm"])


@app.route("/api/sequence/render", methods=["POST"])
def api_sequence_render():
    """Every bulb's colour through the whole song (20 per second), for the Studio's preview and
    lights strip, drawn by the same code that drives the real bulbs."""
    import base64
    body = request.get_json(force=True) or {}
    try:
        seq = _clean_sequence(body.get("seq"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    ips = _ordered_ips()
    pts = _bulb_positions(ips) if ips else [(k / 9, 0.5) for k in range(10)]
    fps = 20
    show = shows.SequenceShow(pts, seq)
    buf = bytearray()
    for k in range(int(seq["duration"] * fps) + 1):
        for c in show.frame(k / fps):
            buf += bytes(shows.clamp(c))
    return jsonify(fps=fps, n=len(pts), pts=[[round(x, 4), round(y, 4)] for x, y in pts],
                   frames=base64.b64encode(bytes(buf)).decode())


@app.route("/api/sequence/sync", methods=["POST"])
def api_sequence_sync():
    """{start_at}: the player measured where the song really is (a stream can start late), so
    line the running lights up with it. Small corrections only."""
    body = request.get_json(force=True) or {}
    try:
        start_at = float(body.get("start_at"))
    except (TypeError, ValueError):
        return jsonify(error="start_at must be a number"), 400
    if _effect_name != "sequence" or not SEQ_NOW["seq"]:
        return jsonify(error="no song show is playing"), 409
    shift = start_at - SEQ_NOW["start_at"]
    if abs(shift) > 10:
        return jsonify(error="that's too far off to be the same song"), 400
    SEQ_NOW["start_at"] = start_at
    if abs(shift) >= 0.02:
        _log(f"song show: lights moved {shift * 1000:+.0f} ms to match the music")
    return jsonify(ok=True, shifted_ms=round(shift * 1000))


@app.route("/api/music/status")
def api_music_status():
    """Live view of what the music listener hears (level, bass, beats, BPM, big moments)."""
    ok, err = music.Listener.available()
    s = music.LISTENER.snapshot()
    s.update(available=ok, error=s.get("error") or err)
    s.pop("beat_at", None)
    return jsonify(s)


def _run_effect(ip_list, effect, colors, step_ms):
    """Run a lighting effect across the bulbs.
    effect: chase | wave | twinkle | meteor | breathe | fire | strobe | gradient | solid"""
    n = len(ip_list)
    nc = len(colors)

    if effect == "chase":
        for ip in ip_list: lan_turn(ip, False)
        lap = 0
        while not _effect_stop.is_set():
            for idx in range(n):
                if _effect_stop.is_set(): break
                lan_turn(ip_list[(idx - 1) % n], False)
                lan_color(ip_list[idx], colors[(idx + lap) % nc])
                lan_turn(ip_list[idx], True)
                _effect_stop.wait(step_ms / 1000.0)
            lap += 1

    elif effect == "wave":
        for ip in ip_list: lan_turn(ip, True)
        idx = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                lan_color(ip, colors[(idx + i) % nc])
            idx += 1
            _effect_stop.wait(step_ms / 1000.0)

    elif effect == "twinkle":
        for ip in ip_list: lan_turn(ip, False)
        while not _effect_stop.is_set():
            i = random.randrange(n)
            lan_color(ip_list[i], random.choice(colors))
            lan_turn(ip_list[i], True)
            _effect_stop.wait(max(step_ms, 60) / 1000.0)
            lan_turn(ip_list[i], False)

    elif effect == "meteor":
        for ip in ip_list: lan_turn(ip, True)
        tail = min(3, n - 1)
        head = colors[0]
        idx = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                dist = (i - idx) % n
                if dist == 0:
                    lan_color(ip, head); lan_brightness(ip, 100)
                elif dist <= tail:
                    lan_color(ip, head); lan_brightness(ip, max(5, 100 - dist * 30))
                else:
                    lan_brightness(ip, 5)
            idx = (idx + 1) % n
            _effect_stop.wait(step_ms / 1000.0)

    elif effect == "breathe":
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, colors[0])
        while not _effect_stop.is_set():
            for b in range(10, 101, 10):
                if _effect_stop.is_set(): break
                for ip in ip_list: lan_brightness(ip, b)
                _effect_stop.wait(step_ms / 1000.0)
            for b in range(90, 0, -10):
                if _effect_stop.is_set(): break
                for ip in ip_list: lan_brightness(ip, b)
                _effect_stop.wait(step_ms / 1000.0)

    elif effect == "fire":
        warm = colors or [[255, 60, 0], [255, 120, 0], [255, 40, 10], [255, 150, 40], [200, 30, 0]]
        for ip in ip_list: lan_turn(ip, True)
        while not _effect_stop.is_set():
            for ip in ip_list:
                lan_color(ip, random.choice(warm))
                lan_brightness(ip, random.randint(40, 100))
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "strobe":
        on = False
        while not _effect_stop.is_set():
            on = not on
            for ip in ip_list:
                if on:
                    lan_color(ip, colors[0]); lan_turn(ip, True)
                else:
                    lan_turn(ip, False)
            _effect_stop.wait(step_ms / 1000.0)

    elif effect == "sparkle":
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, colors[0]); lan_brightness(ip, 10)
        while not _effect_stop.is_set():
            i = random.randrange(n)
            lan_brightness(ip_list[i], 100)
            _effect_stop.wait(0.12)
            lan_brightness(ip_list[i], 10)
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "heartbeat":
        while not _effect_stop.is_set():
            for _ in range(2):
                for ip in ip_list:
                    lan_turn(ip, True); lan_color(ip, colors[0]); lan_brightness(ip, 100)
                _effect_stop.wait(0.15)
                for ip in ip_list: lan_brightness(ip, 30)
                _effect_stop.wait(0.1)
            _effect_stop.wait(max(step_ms, 900) / 1000.0)

    elif effect == "lightning":
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, colors[0]); lan_brightness(ip, 15)
        while not _effect_stop.is_set():
            _effect_stop.wait(random.uniform(2, 8))
            if _effect_stop.is_set(): break
            i = random.randrange(n)
            for _ in range(3):
                lan_color(ip_list[i], [255, 255, 255]); lan_brightness(ip_list[i], 100)
                _effect_stop.wait(0.08)
                lan_brightness(ip_list[i], 15)
                _effect_stop.wait(0.05)
            lan_color(ip_list[i], colors[0])

    elif effect == "police":
        half = max(1, n // 2)
        flip = False
        while not _effect_stop.is_set():
            flip = not flip
            for i, ip in enumerate(ip_list):
                left = i < half
                c = [255, 0, 0] if (left == flip) else [0, 40, 255]
                lan_turn(ip, True); lan_color(ip, c)
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "rainbow":
        for ip in ip_list: lan_turn(ip, True)
        t = 0.0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                lan_color(ip, _hsv(i / max(n, 1) + t))
            t += 0.04
            _effect_stop.wait(max(step_ms, 80) / 1000.0)

    elif effect == "countdown":
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, colors[0])
        total_s = max(step_ms, 3000) / 1000.0
        for i in range(n):
            if _effect_stop.is_set(): return
            _effect_stop.wait(total_s / max(n, 1))
            lan_turn(ip_list[i], False)
        for _ in range(4):
            if _effect_stop.is_set(): return
            for ip in ip_list: lan_turn(ip, True)
            _effect_stop.wait(0.15)
            for ip in ip_list: lan_turn(ip, False)
            _effect_stop.wait(0.15)
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, colors[0])

    elif effect == "sos":
        def blink(dur):
            for ip in ip_list:
                lan_turn(ip, True); lan_color(ip, colors[0])
            _effect_stop.wait(dur)
            for ip in ip_list: lan_turn(ip, False)
            _effect_stop.wait(0.2)
        while not _effect_stop.is_set():
            for _ in range(3): blink(0.2)
            for _ in range(3): blink(0.6)
            for _ in range(3): blink(0.2)
            _effect_stop.wait(1.0)

    elif effect == "ocean":
        depths = colors or [[0, 40, 120], [0, 90, 150], [0, 140, 170], [20, 170, 180]]
        for ip in ip_list: lan_turn(ip, True)
        t = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                lan_color(ip, depths[(i + t) % len(depths)])
            if random.random() < 0.3:
                lan_color(ip_list[random.randrange(n)], [120, 240, 255])
            t += 1
            _effect_stop.wait(max(step_ms, 300) / 1000.0)

    elif effect == "candycane":
        for ip in ip_list: lan_turn(ip, True)
        off = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                c = [255, 0, 0] if (i + off) % 2 == 0 else [255, 255, 255]
                lan_color(ip, c)
            off += 1
            _effect_stop.wait(max(step_ms, 300) / 1000.0)

    elif effect == "jacko":
        for ip in ip_list: lan_turn(ip, True)
        while not _effect_stop.is_set():
            for ip in ip_list:
                if random.random() < 0.15:
                    lan_color(ip, [200, 30, 0]); lan_brightness(ip, random.randint(30, 70))
                else:
                    lan_color(ip, [255, 140, 20]); lan_brightness(ip, random.randint(60, 100))
            _effect_stop.wait(0.12)

    elif effect == "fireworks":
        for ip in ip_list:
            lan_turn(ip, True); lan_brightness(ip, 5)
        burst = colors or [[255, 0, 0], [0, 255, 0], [0, 120, 255], [255, 220, 0], [255, 80, 180], [255, 255, 255]]
        while not _effect_stop.is_set():
            i = random.randrange(n)
            lan_brightness(ip_list[i], 100)
            _effect_stop.wait(0.15)
            c = random.choice(burst)
            lan_color(ip_list[i], c)
            for k in range(1, min(4, n)):
                if _effect_stop.is_set(): break
                for j in range(n):
                    dist = (j - i) % n
                    if dist == k:
                        lan_color(ip_list[j], c); lan_brightness(ip_list[j], 100)
                    elif dist < k:
                        lan_color(ip_list[j], c); lan_brightness(ip_list[j], 15)
                _effect_stop.wait(0.12)
            for ip in ip_list: lan_brightness(ip, 5)
            _effect_stop.wait(random.uniform(0.5, 1.5))

    elif effect == "disco":
        for ip in ip_list: lan_turn(ip, True)
        while not _effect_stop.is_set():
            for ip in ip_list:
                lan_color(ip, _hsv(random.random()))
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "aurora":
        aur = colors or [[0, 200, 120], [0, 160, 180], [80, 60, 180], [40, 200, 140], [120, 80, 200]]
        for ip in ip_list: lan_turn(ip, True)
        t = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                lan_color(ip, aur[(i + t) % len(aur)])
            t += 1
            _effect_stop.wait(max(step_ms, 500) / 1000.0)

    elif effect == "sunset":
        steps = [[255, 200, 60], [255, 160, 30], [255, 110, 10], [255, 60, 5], [200, 30, 0], [120, 10, 0]]
        for ip in ip_list: lan_turn(ip, True)
        for c in steps:
            if _effect_stop.is_set(): return
            for ip in ip_list: lan_color(ip, c)
            _effect_stop.wait(20)
        for b in range(90, 0, -10):
            if _effect_stop.is_set(): return
            for ip in ip_list: lan_brightness(ip, b)
            _effect_stop.wait(3)
        for ip in ip_list: lan_turn(ip, False)

    elif effect == "movie":
        for ip in ip_list:
            lan_turn(ip, True); lan_color(ip, [255, 180, 100]); lan_brightness(ip, 15)
        while not _effect_stop.is_set():
            _effect_stop.wait(1)

    elif effect == "pendulum":
        import math
        for ip in ip_list: lan_turn(ip, True)
        t = 0.0
        while not _effect_stop.is_set():
            pos = (math.sin(t) + 1) / 2.0
            idx = int(round(pos * (n - 1)))
            for i, ip in enumerate(ip_list):
                if i == idx:
                    lan_color(ip, colors[0]); lan_brightness(ip, 100)
                else:
                    lan_brightness(ip, 6)
            t += 0.12
            _effect_stop.wait(max(step_ms, 60) / 1000.0)

    elif effect == "larson":
        head = colors[0] if colors else [255, 0, 0]
        for ip in ip_list: lan_turn(ip, True)
        idx = 0; direction = 1; tail = 3
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                d = abs(i - idx)
                if d == 0:
                    lan_color(ip, head); lan_brightness(ip, 100)
                elif d <= tail:
                    lan_color(ip, head); lan_brightness(ip, max(4, 100 - d * 28))
                else:
                    lan_brightness(ip, 3)
            idx += direction
            if idx >= n - 1 or idx <= 0:
                direction *= -1
            _effect_stop.wait(max(step_ms, 80) / 1000.0)

    elif effect == "confetti":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 4)
        while not _effect_stop.is_set():
            i = random.randrange(n)
            lan_color(ip_list[i], _hsv(random.random())); lan_brightness(ip_list[i], 100)
            _effect_stop.wait(0.12)
            lan_brightness(ip_list[i], 4)
            _effect_stop.wait(max(step_ms, 120) / 1000.0)

    elif effect == "fireflies":
        warm = [[255, 200, 60], [255, 170, 30], [220, 180, 40]]
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 3)
        while not _effect_stop.is_set():
            for _ in range(random.randint(1, 2)):
                i = random.randrange(n)
                lan_color(ip_list[i], random.choice(warm))
                for b in (30, 60, 40):
                    if _effect_stop.is_set(): break
                    lan_brightness(ip_list[i], b)
                    _effect_stop.wait(0.3)
                lan_brightness(ip_list[i], 3)
            _effect_stop.wait(random.uniform(0.5, 1.5))

    elif effect == "comet":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 3)
        tail = 3
        while not _effect_stop.is_set():
            i = random.randrange(n)
            c = _hsv(random.random())
            for _ in range(n):
                if _effect_stop.is_set(): break
                for j in range(n):
                    d = (j - i) % n
                    if d == 0:
                        lan_color(ip_list[j], c); lan_brightness(ip_list[j], 100)
                    elif d <= tail:
                        lan_color(ip_list[j], c); lan_brightness(ip_list[j], max(4, 100 - d * 28))
                    else:
                        lan_brightness(ip_list[j], 3)
                i = (i + 1) % n
                _effect_stop.wait(max(step_ms, 80) / 1000.0)

    elif effect == "drip":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 6)
        c = colors[0]; idx = 0
        while not _effect_stop.is_set():
            lan_color(ip_list[idx], c); lan_brightness(ip_list[idx], 100)
            _effect_stop.wait(max(step_ms, 150) / 1000.0)
            lan_brightness(ip_list[idx], 6)
            idx = (idx + 1) % n

    elif effect == "marquee":
        gap = 3
        for ip in ip_list: lan_turn(ip, True)
        off = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                if (i + off) % gap == 0:
                    lan_color(ip, colors[0]); lan_brightness(ip, 100)
                else:
                    lan_color(ip, colors[1] if nc > 1 else [0, 0, 0]); lan_brightness(ip, 15)
            off += 1
            _effect_stop.wait(max(step_ms, 250) / 1000.0)

    elif effect == "snake":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 4)
        idx = 0; direction = 1
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                if i == idx:
                    lan_color(ip, colors[0]); lan_brightness(ip, 100)
                else:
                    lan_brightness(ip, 4)
            idx += direction
            if idx >= n - 1:
                idx = n - 1
                direction = -1
            elif idx <= 0:
                idx = 0
                direction = 1
            elif random.random() < 0.06:
                direction *= -1
            _effect_stop.wait(max(step_ms, 120) / 1000.0)

    elif effect == "snakegrow":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 4)
        idx = 0
        length = 1
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                dist = (idx - i) % n
                if dist < length:
                    lan_color(ip, colors[dist % nc])
                    lan_brightness(ip, max(8, int(100 * (1.0 - dist / max(length, 1) * 0.85))))
                else:
                    lan_brightness(ip, 4)
            idx += 1
            if idx >= n:
                idx = 0
                length = 1
            else:
                length = idx + 1
            _effect_stop.wait(max(step_ms, 120) / 1000.0)

    elif effect == "snowfall":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 6)
        flakes = []
        while not _effect_stop.is_set():
            if random.random() < 0.4 and len(flakes) < n:
                flakes.append(0.0)
            for i in range(len(flakes)):
                flakes[i] += random.uniform(0.5, 1.2)
            flakes = [f for f in flakes if f < n - 0.5]
            for i, ip in enumerate(ip_list):
                if any(int(f) == i for f in flakes):
                    lan_color(ip, colors[0]); lan_brightness(ip, 100)
                else:
                    lan_brightness(ip, 6)
            _effect_stop.wait(max(step_ms, 90) / 1000.0)

    elif effect == "icicle":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 5)
        idx = 0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                if i <= idx:
                    lan_color(ip, colors[i % nc]); lan_brightness(ip, 100)
                else:
                    lan_brightness(ip, 5)
            idx = (idx + 1) % n
            if idx == 0:
                _effect_stop.wait(0.6)
            _effect_stop.wait(max(step_ms, 120) / 1000.0)

    elif effect == "fireplace":
        for ip in ip_list: lan_turn(ip, True)
        while not _effect_stop.is_set():
            for ip in ip_list:
                lan_color(ip, random.choice(colors))
                lan_brightness(ip, random.randint(35, 100))
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "star":
        import math
        for ip in ip_list: lan_turn(ip, True)
        t = 0.0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                p = (math.sin(t + i * 1.3) + 1) / 2
                lan_color(ip, colors[0])
                lan_brightness(ip, max(4, int(20 + 80 * p * random.uniform(0.6, 1.0))))
            t += 0.25
            _effect_stop.wait(max(step_ms, 90) / 1000.0)

    elif effect == "ornament":
        for ip in ip_list: lan_turn(ip, True)
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                lan_color(ip, colors[i % nc]); lan_brightness(ip, 100)
            _effect_stop.wait(max(step_ms, 250) / 1000.0)
            if random.random() < 0.7:
                i = random.randrange(n)
                lan_color(ip_list[i], [255, 255, 255]); lan_brightness(ip_list[i], 100)
                _effect_stop.wait(0.12)
                lan_color(ip_list[i], colors[i % nc])

    elif effect == "snake2":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 4)
        h1 = 0; h2 = n - 1
        length = 4
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                d1 = (i - h1) % n
                d2 = (h2 - i) % n
                if d1 < length:
                    lan_color(ip, colors[0]); lan_brightness(ip, max(8, 100 - d1 * 22))
                elif d2 < length:
                    lan_color(ip, colors[1 % nc]); lan_brightness(ip, max(8, 100 - d2 * 22))
                else:
                    lan_brightness(ip, 4)
            h1 = (h1 + 1) % n
            h2 = (h2 - 1) % n
            _effect_stop.wait(max(step_ms, 110) / 1000.0)

    elif effect == "rainbowsnake":
        for ip in ip_list: lan_turn(ip, True); lan_brightness(ip, 4)
        idx = 0
        length = max(4, n // 3)
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                dist = (idx - i) % n
                if dist < length:
                    lan_color(ip, _hsv(dist / max(length, 1)))
                    lan_brightness(ip, max(8, 100 - dist * 14))
                else:
                    lan_brightness(ip, 4)
            idx = (idx + 1) % n
            _effect_stop.wait(max(step_ms, 100) / 1000.0)

    elif effect == "thunderstorm":
        base = (colors or [[20, 40, 90]])[0]
        for ip in ip_list: lan_turn(ip, True); lan_color(ip, base); lan_brightness(ip, 20)
        while not _effect_stop.is_set():
            _effect_stop.wait(random.uniform(1, 5))
            if _effect_stop.is_set(): break
            i = random.randrange(n)
            for _ in range(random.randint(2, 4)):
                lan_color(ip_list[i], [255, 255, 255]); lan_brightness(ip_list[i], 100)
                _effect_stop.wait(0.06)
                lan_brightness(ip_list[i], 20)
                _effect_stop.wait(0.04)
            lan_color(ip_list[i], base)

    elif effect == "plasma":
        import math
        for ip in ip_list: lan_turn(ip, True)
        t = 0.0
        while not _effect_stop.is_set():
            for i, ip in enumerate(ip_list):
                h = (math.sin(i * 0.35 + t) + math.sin(i * 0.15 - t * 0.6)) / 2.0 + 0.5
                lan_color(ip, _hsv(h % 1.0))
            t += 0.06
            _effect_stop.wait(max(step_ms, 60) / 1000.0)

    elif effect in shows.SHOWS or effect in ("songsync", "sequence"):
        _run_show(ip_list, effect, colors, step_ms)

    elif effect in ("gradient", "solid"):
        for i, ip in enumerate(ip_list):
            c = colors[i % nc] if effect == "gradient" else colors[0]
            lan_color(ip, c); lan_turn(ip, True)
        while not _effect_stop.is_set():
            _effect_stop.wait(1)


# ---- chase engine (timed color sequence across bulbs) ----
_chase_thread = None
_chase_stop = threading.Event()


def _run_chase(devices, colors, step_ms):
    """devices: list of {device, model}; colors: list of [r,g,b]; step_ms: per-step delay.
    Each bulb advances one color every step_ms, offset per bulb to form a wave."""
    idx = 0
    while not _chase_stop.is_set():
        for i, dev in enumerate(devices):
            c = colors[(idx + i) % len(colors)]
            try:
                control(dev["device"], dev["model"], {"name": "color", "value": {"r": c[0], "g": c[1], "b": c[2]}})
            except Exception:
                pass
        idx += 1
        _chase_stop.wait(step_ms / 1000.0)


# ---- routes ----
@app.route("/ping")
def ping():
    # "time" lets the phone app line its clock up with this server for song shows
    return jsonify(ping="pong", app="prismlume", version=VERSION, time=time.time())


# ---- events: what the phone app turns into notifications ----
EVENTS = collections.deque(maxlen=200)
_event_seq = [int(time.time())]       # ids keep increasing across restarts, so the phone never misses one
_event_last = {}                      # key -> time, to avoid repeating the same alert
_events_lock = threading.Lock()


def _event(kind, title, text="", key=None, cooldown=600):
    """Record something worth a phone notification. Kinds: show_start, show_end, offline, online,
    rain, update, info. The same key isn't repeated within `cooldown` seconds."""
    now = time.time()
    with _events_lock:
        if key and now - _event_last.get(key, 0) < cooldown:
            return None
        if key:
            _event_last[key] = now
        _event_seq[0] += 1
        e = {"id": _event_seq[0], "at": now, "kind": kind, "title": title, "text": text}
        EVENTS.append(e)
        return e


@app.route("/api/events")
def api_events():
    """Events newer than ?since=<id> (oldest first). The phone polls this."""
    try:
        since = int(request.args.get("since", 0))
    except ValueError:
        since = 0
    with _events_lock:
        out = [e for e in EVENTS if e["id"] > since]
        last = EVENTS[-1]["id"] if EVENTS else _event_seq[0]
    return jsonify(events=out[-50:], last_id=last)


def _fmt12(hhmm):
    try:
        h, m = (int(x) for x in hhmm.split(":"))
    except (ValueError, AttributeError):
        return hhmm
    return f"{(h % 12) or 12}:{m:02d} {'PM' if h >= 12 else 'AM'}"


_bg = {"weather_at": 0.0, "update_at": 0.0, "rain_day": None, "update_ver": None}


def _background_checks():
    """Hourly: rain/snow heads-up for tonight's show. Every 6 hours: is there a newer release?"""
    now = time.time()
    if AUTOMATION.get("enabled") and now - _bg["weather_at"] > 3600:
        _bg["weather_at"] = now
        try:
            with app.test_request_context("/api/weather"):
                resp = api_weather()
            data = resp.get_json() if hasattr(resp, "get_json") else None
            alert = (data or {}).get("alert")
            today = time.strftime("%Y-%m-%d")
            if alert and _bg["rain_day"] != today:
                _bg["rain_day"] = today
                when = time.strftime("%I:%M %p", time.localtime(alert["at"])).lstrip("0")
                word = "Snow" if alert["kind"] == "snow" else "Rain"
                _event("rain", f"🌧️ {word} likely around {when}",
                       f"{alert['prob']}% chance before tonight's show ends. Cover any bulbs that "
                       "aren't rated for rain.", key="rain:" + today, cooldown=86400)
        except Exception:
            traceback.print_exc()
    if now - _bg["update_at"] > 6 * 3600:
        _bg["update_at"] = now
        try:
            rel = _latest_release(timeout=8)
            tag = rel.get("tag_name", "")
            if _parse_ver(tag) > _parse_ver(VERSION) and _bg["update_ver"] != tag:
                _bg["update_ver"] = tag
                _event("update", f"⬆️ PrismLume {tag} is available",
                       "Open PrismLume and tap Update now.", key="update:" + tag, cooldown=86400 * 30)
        except Exception:
            pass


@app.route("/version")
def version():
    return jsonify(
        version=VERSION,
        commit="n/a",
        build_date=BUILD_DATE,
        features=[f"{len(EFFECTS)} effects", "show-over transitions","drag-and-drop layout", "party themes", "presets", "scenes", "schedules", "sunset automation", "zero rate limit", "setup wizard", "per-bulb control", "master all on/off", "edit schedules", "offline bulb indicator", "watchdog", "start with Windows"],
    )


GITHUB_REPO = "Predator04/PrismLume"


def _parse_ver(v):
    import re
    try:
        parts = []
        for x in v.lstrip("v").split("."):
            m = re.match(r"\d+", x)
            parts.append(int(m.group()) if m else 0)
        return tuple((parts + [0, 0, 0])[:3])
    except Exception:
        return (0, 0, 0)


def _latest_release(timeout=10):
    """Newest published release. Reads the release *list* and takes the highest version:
    GitHub's /releases/latest answer is cached and can lag minutes behind a new release,
    which made Update now say "already up to date" right after one went out."""
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": f"PrismLume/{VERSION}"}
    rels = []
    try:
        r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=10",
                         headers=hdr, timeout=timeout)
        if r.status_code == 200:
            rels = [x for x in r.json() if not x.get("draft") and not x.get("prerelease")]
    except Exception:
        rels = []
    if not rels:
        r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest", headers=hdr, timeout=timeout)
        r.raise_for_status()
        return r.json()
    return max(rels, key=lambda x: _parse_ver(x.get("tag_name", "")))


@app.route("/api/update")
def api_update():
    """Check the GitHub releases feed for a newer version (update notification only)."""
    try:
        try:
            data = _latest_release(timeout=8)
        except requests.HTTPError as e:
            return jsonify(current=VERSION, latest=None, update_available=False,
                           error=f"release check unavailable ({e.response.status_code if e.response is not None else '?'})")
        latest = data.get("tag_name", "")
        return jsonify(current=VERSION, latest=latest,
                       update_available=_parse_ver(latest) > _parse_ver(VERSION),
                       url=data.get("html_url", ""),
                       can_self_update=_can_self_update(),
                       install=("exe" if getattr(sys, "frozen", False)
                                else "docker" if os.path.exists("/.dockerenv") else "source"))
    except Exception as e:
        return jsonify(current=VERSION, latest=None, update_available=False, error=str(e))


# ---- one-click self-update (Windows .exe only) ----
UPDATE_ASSET = "PrismLume.exe"
_update_lock = threading.Lock()


def _can_self_update():
    """Only the packaged Windows .exe can replace itself; Docker / source installs update differently."""
    return bool(getattr(sys, "frozen", False)) and os.name == "nt"


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


@app.route("/api/update/apply", methods=["POST"])
def api_update_apply():
    """Download the latest release .exe next to the running one, then swap it in and restart.
    The swap runs in a small hidden PowerShell helper that waits for this process to exit
    (a running .exe can't be overwritten), keeps the old one as PrismLume.exe.bak, and relaunches."""
    if not _can_self_update():
        return jsonify(error="one-click update only works for the Windows .exe — "
                             "Docker: docker compose pull && docker compose up -d; source: git pull"), 400
    if not _update_lock.acquire(blocking=False):
        return jsonify(error="an update is already in progress"), 409
    try:
        rel = _latest_release()
        latest = rel.get("tag_name", "")
        if _parse_ver(latest) <= _parse_ver(VERSION):
            _update_lock.release()
            return jsonify(error=f"already up to date ({VERSION})"), 400
        asset = next((a for a in rel.get("assets", []) if a.get("name") == UPDATE_ASSET), None)
        if not asset:
            _update_lock.release()
            return jsonify(error=f"release {latest} has no {UPDATE_ASSET} yet — try again in a few minutes"), 404

        exe = os.path.abspath(sys.executable)
        new = exe + ".new"
        _log(f"update: downloading {latest} ({asset.get('size', 0)} bytes)")
        with requests.get(asset["browser_download_url"], stream=True, timeout=60,
                          headers={"User-Agent": f"PrismLume/{VERSION}"}) as dl:
            dl.raise_for_status()
            with open(new, "wb") as f:
                for chunk in dl.iter_content(1 << 16):
                    f.write(chunk)
        size = os.path.getsize(new)
        with open(new, "rb") as f:
            magic = f.read(2)
        if size != asset.get("size") or magic != b"MZ":
            os.remove(new)
            _update_lock.release()
            return jsonify(error="download was incomplete or not a Windows program — nothing was changed"), 502

        script = os.path.join(os.path.dirname(exe), "prismlume-update.ps1")
        ps = f"""$ErrorActionPreference = 'SilentlyContinue'
$exe = {_ps_quote(exe)}
$ids = @({os.getpid()})
$parent = Get-Process -Id {os.getppid()}
if ($parent -and $parent.Path -eq $exe) {{ $ids += $parent.Id }}
Wait-Process -Id $ids -Timeout 30
Start-Sleep -Milliseconds 500
for ($i = 0; $i -lt 40; $i++) {{
  try {{ Move-Item -LiteralPath $exe -Destination ($exe + '.bak') -Force -ErrorAction Stop; break }}
  catch {{ Start-Sleep -Milliseconds 500 }}
}}
if (-not (Test-Path -LiteralPath $exe)) {{ Move-Item -LiteralPath ($exe + '.new') -Destination $exe -Force }}
# don't hand the old PyInstaller temp-folder settings to the new exe (it would show "Error" and never start)
Get-ChildItem Env: | Where-Object {{ $_.Name -like '_MEI*' -or $_.Name -like '_PYI*' }} | ForEach-Object {{ Remove-Item -LiteralPath ('Env:' + $_.Name) }}
$env:PYINSTALLER_RESET_ENVIRONMENT = '1'
Start-Process -FilePath $exe -WorkingDirectory (Split-Path -LiteralPath $exe)
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force
"""
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(ps)
        import subprocess
        # hidden console (not DETACHED_PROCESS: PowerShell started with no console silently does nothing)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-File", script],
                         creationflags=flags, close_fds=True,
                         env={k: v for k, v in os.environ.items()
                              if not k.upper().startswith(("_MEI", "_PYI"))} | {"PYINSTALLER_RESET_ENVIRONMENT": "1"})
        _write_heartbeat("updating")
        _log(f"update: installing {latest} and restarting")
        # answer the browser first, then exit so the helper can swap the file
        threading.Timer(1.5, lambda: os._exit(0)).start()
        return jsonify(ok=True, version=latest)
    except Exception as e:
        _log(f"update failed: {e}")
        try:
            _update_lock.release()
        except RuntimeError:
            pass
        return jsonify(error=f"update failed: {e}"), 500


@app.route("/api/devices")
def api_devices():
    if not API_KEY:
        return jsonify(error="GOVEE_API_KEY not set"), 400
    data = list_devices()
    return jsonify(data)


@app.route("/api/control", methods=["POST"])
def api_control():
    if not API_KEY:
        return jsonify(error="GOVEE_API_KEY not set"), 400
    body = request.get_json(force=True) or {}
    dev = body.get("device")
    model = body.get("model")
    cmd = body.get("cmd")
    if not (dev and model and cmd):
        return jsonify(error="device, model and cmd are required"), 400
    return jsonify(control(dev, model, cmd))


@app.route("/api/live")
def api_live():
    """What every bulb is showing right now (the colour last sent to it) and where it sits on the
    layout, so the phone app can draw the show live."""
    ips = _ordered_ips()
    ip2dev = {ip: dev for dev, ip in LAN_MAP.items()}
    out = []
    for ip, (x, y) in zip(ips, _bulb_positions(ips)):
        s = CURRENT.get(ip, {})
        on = s.get("on", True)
        rgb = [s.get("r", 0), s.get("g", 0), s.get("b", 0)] if on else [0, 0, 0]
        out.append({"ip": ip, "name": NAMES.get(ip2dev.get(ip, ""), ip), "x": round(x, 4), "y": round(y, 4),
                    "rgb": rgb, "on": bool(on), "online": ONLINE.get(ip, True)})
    return jsonify(bulbs=out, t=round(time.time(), 3))


@app.route("/api/state")
def api_state():
    if not API_KEY:
        return jsonify(error="GOVEE_API_KEY not set"), 400
    dev = request.args.get("device")
    model = request.args.get("model")
    if not (dev and model):
        return jsonify(error="device and model are required"), 400
    return jsonify(get_state(dev, model))


@app.route("/api/chase/start", methods=["POST"])
def api_chase_start():
    global _chase_thread
    if not API_KEY:
        return jsonify(error="GOVEE_API_KEY not set"), 400
    body = request.get_json(force=True) or {}
    devices = body.get("devices")
    colors = body.get("colors")
    if not isinstance(devices, list) or not isinstance(colors, list) or not colors:
        return jsonify(error="devices and colors (lists) are required"), 400
    step_ms = max(500, _clean_step(body.get("step_ms", 1000), 1000))  # cloud API is rate-limited
    colors = _clean_colors(colors)
    # stop any previous cloud chase first, or pressing Start twice runs two threads (→ 429s)
    _chase_stop.set()
    if _chase_thread and _chase_thread.is_alive():
        _chase_thread.join(timeout=3)
    _chase_stop.clear()
    _chase_thread = threading.Thread(target=_run_chase, args=(devices, colors, step_ms), daemon=True)
    _chase_thread.start()
    return jsonify(started=True, devices=len(devices), colors=len(colors), step_ms=step_ms)


@app.route("/api/chase/stop", methods=["POST"])
def api_chase_stop():
    _chase_stop.set()
    return jsonify(stopped=True)


@app.route("/api/lan/devices")
def api_lan_devices():
    return jsonify(LAN_MAP)


@app.route("/api/current")
def api_current():
    return jsonify(CURRENT)


@app.route("/api/status")
def api_status():
    """Reachability map: {ip: bool}. Starts the probe thread lazily on first call."""
    _ensure_online_thread()
    return jsonify(online=ONLINE)


@app.route("/api/lan/add", methods=["POST"])
def api_lan_add():
    body = request.get_json(force=True) or {}
    device_id = (body.get("device_id") or "").strip()
    ip = (body.get("ip") or "").strip()
    if not device_id or not ip:
        return jsonify(error="device_id and ip are required"), 400
    ip = _ipv4(ip)
    if not ip:
        return jsonify(error="invalid ipv4"), 400
    LAN_MAP[device_id[:64]] = ip
    device_id = device_id[:64]
    _log(f"bulb add: {device_id} ({ip})")
    _write_json(os.path.join(BASE_DIR, "lan_devices.json"), LAN_MAP)
    try:
        refresh_names()
    except Exception:
        pass
    return jsonify(saved=True, bulbs=len(LAN_MAP), name=NAMES.get(device_id, device_id))


@app.route("/api/lan/remove", methods=["POST"])
def api_lan_remove():
    body = request.get_json(force=True) or {}
    device_id = (body.get("device_id") or "").strip()
    if not device_id:
        return jsonify(error="device_id is required"), 400
    LAN_MAP.pop(device_id, None)
    _write_json(os.path.join(BASE_DIR, "lan_devices.json"), LAN_MAP)
    return jsonify(removed=True, bulbs=len(LAN_MAP))


@app.route("/api/lan/rename", methods=["POST"])
def api_lan_rename():
    body = request.get_json(force=True) or {}
    device_id = (body.get("device_id") or "").strip()
    name = (body.get("name") or "").strip()
    if not device_id or not name:
        return jsonify(error="device_id and name are required"), 400
    NAMES[device_id] = name
    _write_json(os.path.join(BASE_DIR, "names.json"), NAMES)
    return jsonify(saved=True, name=name)


@app.route("/api/lan/control", methods=["POST"])
def api_lan_control():
    body = request.get_json(force=True) or {}
    ip = body.get("ip")
    cmd = body.get("cmd") or {}
    name = cmd.get("name")
    val = cmd.get("value")
    if not ip or not name:
        return jsonify(error="ip and cmd.name are required"), 400
    ip = _known_ip(ip)
    if not ip:
        return jsonify(error="unknown bulb — add it first"), 404
    if not (name == "turn" and not val):
        _mark_manual()      # switched on / recoloured by hand: daytime auto-off leaves it alone
    if name == "color":
        if not isinstance(val, dict) or not all(isinstance(val.get(k), int) for k in ("r", "g", "b")):
            return jsonify(error="color needs {r,g,b} ints"), 400
        lan_color(ip, (val["r"], val["g"], val["b"]))
    elif name == "turn":
        lan_turn(ip, bool(val))
    elif name == "brightness":
        try:
            b = int(val)
        except (TypeError, ValueError):
            return jsonify(error="brightness must be an int"), 400
        lan_brightness(ip, b)
    elif name == "kelvin":
        try:
            lan_kelvin(ip, int(val))
        except (TypeError, ValueError):
            return jsonify(error="kelvin must be a number (2000-9000)"), 400
    else:
        return jsonify(error=f"unknown cmd name: {name}"), 400
    return jsonify(ok=True)


@app.route("/api/lan/all", methods=["POST"])
def api_lan_all():
    """Master switch — turn every known bulb on or off."""
    body = request.get_json(force=True) or {}
    on = bool(body.get("on"))
    if on:
        _mark_manual()
    count = 0
    for ip in LAN_MAP.values():
        lan_turn(ip, on)
        count += 1
    return jsonify(ok=True, count=count, on=on)


EFFECTS = ["chase", "wave", "twinkle", "meteor", "breathe", "fire", "strobe",
          "gradient", "solid", "sparkle", "heartbeat", "lightning", "police",
          "rainbow", "countdown", "sos", "ocean", "candycane", "jacko",
          "fireworks", "disco", "aurora", "sunset", "movie",
          "pendulum", "larson", "confetti", "fireflies", "comet", "drip",
          "marquee", "snake", "snakegrow", "thunderstorm", "plasma",
          "snowfall", "icicle", "fireplace", "star", "ornament",
          "snake2", "rainbowsnake"] + list(shows.SHOWS)


_effect_lock = threading.RLock()


def _clean_step(step_ms, default=400):
    """Clamp effect speed: 0 or negative step_ms busy-loops the CPU and floods UDP."""
    try:
        v = int(step_ms)
    except (TypeError, ValueError):
        v = default
    return max(50, min(v, 60000))


def _clean_colors(colors, default=((255, 0, 0),)):
    """Keep only valid [r,g,b] 0-255 triples; never return an empty list (effects do `% len`)."""
    out = []
    if isinstance(colors, list):
        for c in colors:
            if isinstance(c, (list, tuple)) and len(c) == 3:
                try:
                    out.append([max(0, min(255, int(x))) for x in c])
                except (TypeError, ValueError):
                    pass
    return out or [list(c) for c in default]


_effect_name = None


def start_effect(ips, effect, colors, step_ms):
    global _effect_thread, _effect_name
    colors = _clean_colors(colors)
    step_ms = _clean_step(step_ms)
    ips = [ip for ip in (ips or []) if isinstance(ip, str)]
    if effect not in EFFECTS and effect not in ("songsync", "sequence"):   # started only by their own APIs
        effect = "chase"
    # one effect at a time: HTTP handlers, the party loop, the scheduler and automation all call this
    with _effect_lock:
        _effect_stop.set()
        if _effect_thread and _effect_thread.is_alive():
            _effect_thread.join(timeout=2)
        _effect_stop.clear()
        _effect_name = effect
        _effect_thread = threading.Thread(target=_run_effect, args=(ips, effect, colors, step_ms), daemon=True)
        _effect_thread.start()


@app.route("/api/effect/start", methods=["POST"])
def api_effect_start():
    body = request.get_json(force=True) or {}
    ips = body.get("ips") or []
    effect = body.get("effect", "chase")
    colors = body.get("colors") or [[255, 0, 0]]
    step_ms = _clean_step(body.get("step_ms", 400))
    if not ips or not isinstance(ips, list):
        return jsonify(error="ips is required"), 400
    ips = [ip for ip in (_known_ip(i) for i in ips) if ip]
    if not ips:
        return jsonify(error="none of those bulbs are known"), 400
    if effect not in EFFECTS:
        return jsonify(error=f"unknown effect: {effect}"), 400
    if not isinstance(colors, list) or not colors:
        return jsonify(error="colors must be a non-empty list"), 400
    _party_stop.set()  # a manual effect takes over from the party loop
    if effect != "musicsync":    # Music Sync needs the PC's audio; resume is for light shows
        LAST_SHOW.clear()
        LAST_SHOW.update(kind="effect", ips=list(ips), effect=effect, colors=colors, step_ms=step_ms)
    _log(f"effect start: {effect} ({len(ips)} bulbs)")
    start_effect(ips, effect, colors, step_ms)
    return jsonify(started=True, effect=effect, ips=len(ips), step_ms=step_ms)


@app.route("/api/effect/status")
def api_effect_status():
    """What's running right now, so the page shows the right Start/Stop state after a reload."""
    running = bool(_effect_thread and _effect_thread.is_alive() and not _effect_stop.is_set())
    song = None
    if running and _effect_name == "sequence":
        song = {"title": SEQ_NOW["title"], "at": round(time.time() - SEQ_NOW["start_at"], 3),
                "duration": SEQ_NOW["seq"]["duration"]}
    return jsonify(running=running, effect=_effect_name if running else None,
                   party=PARTY_NOW.get("theme"), song=song)


@app.route("/api/effect/stop", methods=["POST"])
def api_effect_stop():
    _effect_stop.set()
    _log("effect stop")
    return jsonify(stopped=True)


# ---- party mode (server-side rotation; keeps running with the page closed) ----
_party_thread = None
_party_stop = threading.Event()

DEFAULT_PARTY_THEMES = {
    # classic Christmas effects + the Neon Nights shows, in big multicolour Christmas palettes
    "christmas": {
        "effects": ["candycane", "chase", "sparkle", "twinkle", "fireflies", "wave", "gradient", "breathe",
                    "synthwave", "drop", "glitch", "searchlight", "ripple", "dna", "bounce", "stacker",
                    "sleighride", "candyswirl", "snowglobe", "fairylights", "starofbethlehem", "jinglebells"],
        "palettes": [
            # old-school multicolour C9 string lights
            [[255, 0, 0], [0, 220, 40], [0, 60, 255], [255, 120, 0], [255, 0, 200], [255, 255, 255],
             [140, 0, 255], [255, 190, 0], [0, 230, 255]],
            # neon Christmas
            [[255, 0, 0], [0, 255, 70], [255, 190, 0], [0, 230, 255], [255, 0, 200], [255, 255, 255], [140, 0, 255]],
            # tree and ornaments
            [[0, 120, 30], [255, 0, 0], [255, 190, 0], [200, 200, 255], [0, 60, 255], [140, 0, 255], [255, 220, 160]],
            # candy cane neon
            [[255, 0, 0], [255, 255, 255], [255, 60, 160], [60, 255, 160], [170, 0, 20], [255, 0, 200]],
            # frosty Christmas
            [[255, 0, 0], [0, 220, 40], [150, 220, 255], [255, 255, 255], [200, 200, 255], [0, 60, 255], [0, 230, 255]],
            # gingerbread and gold
            [[255, 120, 0], [255, 190, 0], [170, 0, 20], [0, 220, 40], [255, 220, 160], [255, 0, 0]],
            # the classic trio, plus gold and white
            [[0, 220, 40], [255, 0, 0], [255, 255, 255], [255, 190, 0], [0, 120, 30], [170, 0, 20]],
        ],
    },
    "random": {
        "effects": ["chase", "wave", "twinkle", "meteor", "confetti", "fireworks", "disco", "rainbow",
                    "strobe", "comet", "snake", "plasma", "fireflies", "larson", "drip", "pendulum", "marquee"],
        "palettes": [],
    },
    "snow": {
        "effects": ["snowfall", "icicle", "wave", "breathe", "twinkle", "star", "aurora"],
        "palettes": [
            [[255, 255, 255], [180, 220, 255]],
            [[200, 230, 255], [255, 255, 255]],
            [[120, 180, 255], [220, 240, 255], [255, 255, 255]],
        ],
        "interval": 15,
    },
    "snakes": {
        "effects": ["snake", "snakegrow", "snake2", "rainbowsnake", "chase", "comet"],
        "palettes": [
            [[200, 0, 0]],
            [[0, 200, 0]],
            [[200, 0, 0], [0, 180, 0], [255, 255, 255]],
        ],
        "interval": 15,
    },
    "show": {
        "effects": ["chase", "snakegrow", "fire", "strobe", "disco", "fireworks", "aurora", "rainbow",
                    "plasma", "meteor", "snake2", "rainbowsnake", "snowfall",
                    "ripple", "searchlight", "dna", "bounce", "drop", "glitch"],
        "palettes": [],
        "interval": 9,
    },
    # new: the position-aware shows from shows.py with their own colour palettes
    "neon nights": {
        "effects": ["synthwave", "drop", "glitch", "searchlight", "ripple", "dna", "bounce", "stacker"],
        "palettes": [shows.PALETTES["Neon"], shows.PALETTES["Synthwave"], shows.PALETTES["Cyberpunk"],
                     shows.PALETTES["Toxic"], shows.PALETTES["Cotton Candy"]],
        "interval": 16,
    },
    "cosmic": {
        "effects": ["galaxy", "lavalamp", "ripple", "aurora", "plasma", "dna", "searchlight"],
        "palettes": [shows.PALETTES["Galaxy"], shows.PALETTES["Lava Lamp"], shows.PALETTES["Ice & Fire"],
                     shows.PALETTES["Tropical"]],
        "interval": 20,
    },
}


# "show over" cue played between two shows in a party theme, so viewers can tell one ended
TRANSITIONS = ("curtain", "blackout", "flash", "none")
DEFAULT_TRANSITION = "curtain"


def _stop_effect():
    with _effect_lock:
        _effect_stop.set()
        if _effect_thread and _effect_thread.is_alive():
            _effect_thread.join(timeout=2)


def _play_transition(ips, kind, stop=None):
    """Short intermission between shows. Returns False if interrupted (party stopped)."""
    stop = stop or _party_stop
    if kind not in TRANSITIONS or kind == "none" or not ips:
        return True
    _stop_effect()
    black, white = [0, 0, 0], [255, 255, 255]
    if kind == "curtain":
        # dark wipe across the bulbs in show order, then a beat of darkness
        for ip in ips:
            lan_color(ip, black)
            if stop.wait(0.12):
                return False
        return not stop.wait(1.2)
    if kind == "blackout":
        for ip in ips:
            lan_color(ip, black)
        return not stop.wait(1.5)
    if kind == "flash":
        # two quick white flashes, like house lights blinking, then dark
        for col, hold in ((white, 0.25), (black, 0.25), (white, 0.25), (black, 1.0)):
            for ip in ips:
                lan_color(ip, col)
            if stop.wait(hold):
                return False
    return True


PARTY_NOW = {"theme": None, "effect": None, "length": 0, "started": 0}


@app.route("/api/party/now")
def api_party_now():
    """What the party is playing right now and how much of its part is left."""
    left = max(0.0, PARTY_NOW["started"] + PARTY_NOW["length"] - time.time()) if PARTY_NOW["effect"] else 0
    return jsonify(theme=PARTY_NOW["theme"], effect=PARTY_NOW["effect"],
                   length=PARTY_NOW["length"], remaining=round(left, 1),
                   resume=None if _anything_playing() else _last_show_label())


# ---- resume: Stop, then bring back the last show with one tap ----
LAST_SHOW = {}   # {"kind": "party", "theme"} or {"kind": "effect", "ips", "effect", "colors", "step_ms"}


def _anything_playing():
    """A party or an effect is running right now (the party's own thread, not just its label)."""
    party = bool(_party_thread and _party_thread.is_alive() and not _party_stop.is_set())
    effect = bool(_effect_thread and _effect_thread.is_alive() and not _effect_stop.is_set())
    return party or effect


def _last_show_label():
    if LAST_SHOW.get("kind") == "party":
        t = LAST_SHOW["theme"]
        return "🎄 Christmas" if t == "christmas" else "🎉 Party" if t == "random" else f"🎭 {t}"
    if LAST_SHOW.get("kind") == "effect":
        return f"✨ {LAST_SHOW['effect']}"
    return None


def _resume_last():
    """Start LAST_SHOW again. Returns an error message, or None when it started."""
    last = dict(LAST_SHOW)
    if last.get("kind") == "party" and last.get("theme") in PARTY_THEMES:
        _effect_stop.set()
        _log(f"resume: party {last['theme']}")
        _start_party(last["theme"])
    elif last.get("kind") == "effect":
        ips = [ip for ip in (_known_ip(i) for i in last.get("ips", [])) if ip]
        if not ips:
            return "those lights aren't set up any more"
        _party_stop.set()
        _log(f"resume: effect {last['effect']}")
        start_effect(ips, last["effect"], last["colors"], last["step_ms"])
    else:
        return "nothing to resume yet: start a show first"
    return None


@app.route("/api/resume", methods=["POST"])
def api_resume():
    """Start the last party theme or effect again (after Stop, All off or the show turning off)."""
    err = _resume_last()
    if err:
        return jsonify(error=err), 400
    return jsonify(resumed=True, show=_last_show_label())


# ---- after a song: whatever show was on before it comes back by itself ----
_before_song = {"show": False}
_before_song_lock = threading.Lock()


def _note_song_starting():
    """Call before a song show takes over: remember if a light show was playing."""
    song_now = _effect_name in ("songsync", "sequence") and bool(
        _effect_thread and _effect_thread.is_alive() and not _effect_stop.is_set())
    if song_now:
        return                                   # a song replacing a song: keep what was before
    _before_song["show"] = _anything_playing() and bool(LAST_SHOW)


def _after_song():
    """The song ended (or its player was stopped): bring back the show from before it."""
    with _before_song_lock:
        if not _before_song["show"]:
            return
        _before_song["show"] = False
    deadline = time.time() + 3
    while time.time() < deadline and _effect_thread and _effect_thread.is_alive() \
            and _effect_name in ("songsync", "sequence"):
        time.sleep(0.05)
    if _anything_playing():
        return                                   # something else already started
    _resume_last()


_party_next = []                      # shows queued with "play now" from the playlist
_party_skip = threading.Event()       # cut the current show short to play the queued one


@app.route("/api/party/play", methods=["POST"])
def api_party_play():
    """Playlist ▶: play this show next (right away) in the running party."""
    body = request.get_json(force=True) or {}
    effect = body.get("effect")
    if effect not in EFFECTS:
        return jsonify(error=f"unknown effect: {effect}"), 400
    if not PARTY_NOW.get("effect"):
        return jsonify(error="no party is running"), 409
    _party_next[:] = [effect]
    _party_skip.set()
    return jsonify(queued=effect)


@app.route("/api/preview_frames", methods=["POST"])
def api_preview_frames():
    """Render a shows.py show for the Party Builder preview, so it looks exactly like the real thing."""
    body = request.get_json(force=True) or {}
    effect = body.get("effect")
    pts = body.get("pts") or []
    if effect not in shows.SHOWS:
        return jsonify(error="not a frame-based show"), 400
    try:
        pts = [(float(p[0]), float(p[1])) for p in pts][:200]
    except (TypeError, ValueError, IndexError):
        return jsonify(error="pts must be [[x, y], ...]"), 400
    if not pts:
        return jsonify(error="pts is required"), 400
    seconds = max(1.0, min(float(body.get("seconds", 0) or shows.SHOWS[effect].length(len(pts))), 60.0))
    fps = 15
    s = shows.SHOWS[effect](pts, _clean_colors(body.get("colors")) if body.get("colors") else None)
    frames = [[shows.clamp(c) for c in s.frame(k / fps)] for k in range(int(seconds * fps))]
    return jsonify(fps=fps, frames=frames)


def _party_loop(theme):
    cfg = PARTY_THEMES.get(theme) or PARTY_THEMES.get("random") or {"effects": [], "palettes": []}
    transition = cfg.get("transition", DEFAULT_TRANSITION)
    step_lo = 250 if theme == "christmas" else 150
    step_hi = 650 if theme == "christmas" else 550
    first, last = True, None
    _party_next.clear()
    _party_skip.clear()
    while not _party_stop.is_set():
        # re-read the theme each show, so playlist edits apply to the running party
        cfg = PARTY_THEMES.get(theme) or cfg
        effects = cfg.get("effects") or ["chase", "wave", "twinkle", "disco", "rainbow", "strobe", "fireflies"]
        palettes = cfg.get("palettes") or []
        ips = _ordered_ips_for_theme(cfg)
        if not ips:
            _party_stop.wait(5)
            continue
        queued = _party_next.pop(0) if _party_next else None
        if not first and not queued and not _play_transition(ips, transition):
            break
        first = False
        _party_skip.clear()
        # never the same show twice in a row (when there's a choice)
        choices = [e for e in effects if e != last] or effects
        effect = queued or random.choice(choices)
        last = effect
        if palettes:
            colors = list(random.choice(palettes))
        else:
            n = random.randint(3, 7)
            colors = [[random.randint(0, 255), random.randint(0, 255), random.randint(0, 255)] for _ in range(n)]
        step = random.randint(step_lo, step_hi)
        # each show plays its whole part (full laps, the whole build-up and drop, a full stack...)
        # instead of being cut off after a fixed number of seconds
        length = _effect_length(effect, len(ips), len(colors), step)
        PARTY_NOW.update(theme=theme, effect=effect, length=length, started=time.time())
        _log(f"party: {effect} for {length:.0f}s")
        start_effect(ips, effect, colors, step)
        end = time.time() + length
        while not _party_stop.is_set() and not _party_skip.is_set() and time.time() < end:
            _party_stop.wait(min(0.25, max(0.0, end - time.time())))
    PARTY_NOW.update(theme=None, effect=None, length=0, started=0)


def _start_party(theme):
    global _party_thread
    if not theme or theme not in PARTY_THEMES:
        theme = "random"
    LAST_SHOW.clear()
    LAST_SHOW.update(kind="party", theme=theme)
    _party_stop.set()
    if _party_thread and _party_thread.is_alive():
        _party_thread.join(timeout=2)
    _party_stop.clear()
    _party_thread = threading.Thread(target=_party_loop, args=(theme,), daemon=True)
    _party_thread.start()


@app.route("/api/party/start", methods=["POST"])
def api_party_start():
    body = request.get_json(force=True) or {}
    theme = body.get("theme", "random")
    if not theme or theme not in PARTY_THEMES:
        return jsonify(error=f"unknown theme: {theme}"), 400
    _effect_stop.set()  # a manual party takes over from the running effect
    _log(f"party start: {theme}")
    _start_party(theme)
    return jsonify(started=True, theme=theme)


@app.route("/api/party/stop", methods=["POST"])
def api_party_stop():
    _party_stop.set()
    _effect_stop.set()
    _log("party stop")
    return jsonify(stopped=True)


@app.route("/api/party/themes")
def api_party_themes():
    return jsonify(PARTY_THEMES)


@app.route("/api/party/themes", methods=["POST"])
def api_party_themes_save():
    body = request.get_json(force=True) or {}
    name = body.get("name")
    effects = body.get("effects") or []
    palettes = body.get("palettes") or []
    if not isinstance(name, str):
        return jsonify(error="name must be a string"), 400
    name = name.strip()
    if not name:
        return jsonify(error="name is required"), 400
    if any(c in name for c in "/?#"):
        return jsonify(error="name cannot contain / ? #"), 400
    if not isinstance(effects, list) or not isinstance(palettes, list):
        return jsonify(error="effects and palettes must be lists"), 400
    order = body.get("order") or []
    if not isinstance(order, list):
        return jsonify(error="order must be a list"), 400
    prev = PARTY_THEMES.get(name) or {}
    PARTY_THEMES[name] = {"effects": effects, "palettes": palettes, "order": order}
    # keep settings the caller didn't send (editing chips used to silently drop a theme's interval)
    for k in ("interval", "transition"):
        if k in prev:
            PARTY_THEMES[name][k] = prev[k]
    interval = body.get("interval")
    if interval is not None:
        if not isinstance(interval, (int, float)):
            return jsonify(error="interval must be a number"), 400
        PARTY_THEMES[name]["interval"] = max(3, min(int(interval), 3600))
    transition = body.get("transition")
    if transition is not None:
        if transition not in TRANSITIONS:
            return jsonify(error=f"transition must be one of {', '.join(TRANSITIONS)}"), 400
        PARTY_THEMES[name]["transition"] = transition
    PARTY_THEMES[name] = _v_theme(PARTY_THEMES[name])   # drop unknown effects / bad colours
    _write_json(os.path.join(BASE_DIR, "party.json"), PARTY_THEMES)
    return jsonify(saved=True, name=name)


@app.route("/api/party/themes/<name>", methods=["DELETE"])
def api_party_theme_delete(name):
    if name in ("christmas", "random"):
        return jsonify(error="built-in themes cannot be deleted"), 400
    PARTY_THEMES.pop(name, None)
    _write_json(os.path.join(BASE_DIR, "party.json"), PARTY_THEMES)
    return jsonify(deleted=True, name=name)


@app.route("/api/lan/chase/start", methods=["POST"])
def api_lan_chase_start():
    """Backward-compat alias for the chase effect."""
    return api_effect_start()


@app.route("/api/lan/chase/stop", methods=["POST"])
def api_lan_chase_stop():
    return api_effect_stop()


# ---- visual layout dashboard (drag & drop) ----
LAYOUT = _load_json("layout.json", {}, _v_layout)
NAMES = _load_json("names.json", {}, _v_names)


def refresh_names():
    try:
        data = list_devices()
        for d in ((data.get("data") or {}).get("devices") or []):
            dev = d.get("device"); name = d.get("deviceName")
            if dev and name and dev not in NAMES:
                NAMES[dev] = name
        _write_json(os.path.join(BASE_DIR, "names.json"), NAMES)
    except Exception:
        pass


@app.route("/api/layout", methods=["GET"])
def api_layout_get():
    if not NAMES:
        refresh_names()
    bulbs = []
    items = list(LAN_MAP.items())
    n = len(items)
    for i, (device_id, ip) in enumerate(items):
        pos = LAYOUT.get(device_id) or {}
        x, y = pos.get("x"), pos.get("y")
        if x is None or y is None:
            # default: spread in a horizontal chain so bulbs never pile up
            x, y = (i + 0.5) / max(n, 1), 0.5
        order = pos.get("order")
        bulbs.append({"id": device_id, "name": NAMES.get(device_id, device_id),
                      "ip": ip, "x": x, "y": y, "order": order})
    return jsonify({"bulbs": bulbs})


@app.route("/api/layout", methods=["POST"])
def api_layout_save():
    global LAYOUT
    data = request.get_json(force=True)
    if not isinstance(data, dict):
        return jsonify(error="layout must be a {device_id: {x, y, order}} object"), 400
    LAYOUT = _v_layout(data)   # bad entries are dropped instead of breaking every page
    _write_json(os.path.join(BASE_DIR, "layout.json"), LAYOUT)
    return jsonify(saved=True, count=len(LAYOUT))


@app.route("/api/show", methods=["GET"])
def api_show():
    """All known lights — in-show (ordered) + not-in-show — for the sidebar."""
    all_devs = []
    if API_KEY:
        try:
            data = list_devices()
            all_devs = [d for d in data.get("data", {}).get("devices", []) if d.get("controllable")]
        except Exception:
            all_devs = []
    in_show, not_show = [], []
    known = set()
    for d in all_devs:
        dev = d.get("device")
        if not dev:
            continue
        known.add(dev)
        item = {"id": dev, "name": NAMES.get(dev, d.get("deviceName", dev)),
                "ip": LAN_MAP.get(dev), "order": (LAYOUT.get(dev) or {}).get("order"),
                "in_show": dev in LAN_MAP}
        (in_show if dev in LAN_MAP else not_show).append(item)
    # include any in-show device the cloud didn't return (offline / different SKU)
    for dev, ip in LAN_MAP.items():
        if dev not in known:
            in_show.append({"id": dev, "name": NAMES.get(dev, dev), "ip": ip,
                            "order": (LAYOUT.get(dev) or {}).get("order"), "in_show": True})

    def sk(item):
        if item.get("order") is not None:
            return (0, item["order"], _name_key(item["id"]))
        return (1, 0, _name_key(item["id"]))

    in_show.sort(key=sk)
    not_show.sort(key=lambda i: _name_key(i["id"]))
    return jsonify({"show": in_show, "not_show": not_show})


@app.route("/api/show/reorder", methods=["POST"])
def api_show_reorder():
    body = request.get_json(force=True) or {}
    order = body.get("order")
    if not isinstance(order, list):
        return jsonify(error="order list required"), 400
    idx = 0
    for dev in order:
        if dev in LAN_MAP:
            pos = LAYOUT.get(dev) or {}
            pos["order"] = idx
            LAYOUT[dev] = pos
            idx += 1
    # any in-show device absent from the list gets appended so _ordered_ips() stays deterministic
    for dev in LAN_MAP:
        if dev not in order:
            pos = LAYOUT.get(dev) or {}
            pos["order"] = idx
            LAYOUT[dev] = pos
            idx += 1
    _write_json(os.path.join(BASE_DIR, "layout.json"), LAYOUT)
    return jsonify(saved=True, count=len(LAN_MAP))


def _res(name):
    for d in (os.path.join(RES_DIR, "assets"), RES_DIR, os.path.join(BASE_DIR, "assets"), BASE_DIR):
        path = os.path.join(d, name)
        if os.path.exists(path):
            return path
    return os.path.join(RES_DIR, "assets", name)


def _res_dir(name):
    for d in (os.path.join(RES_DIR, name), os.path.join(BASE_DIR, name)):
        if os.path.isdir(d):
            return d
    return os.path.join(RES_DIR, name)


@app.route("/layout")
def layout_page():
    p = _res("layout.html")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1>layout.html missing</h1>"


@app.route("/studio")
def studio_page():
    """Show Studio: edit song shows next to the song's waveform."""
    try:
        with open(_res("studio.html"), encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1>studio.html missing</h1>"


@app.route("/setup")
def setup_page():
    p = _res("setup.html")
    try:
        with open(p, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return "<h1>setup.html missing</h1>"


@app.route("/assets/<path:filename>")
def serve_asset(filename):
    from flask import send_from_directory
    assets_dir = _res_dir("assets")
    return send_from_directory(assets_dir, filename)


# ---- chase presets ----
DEFAULT_PRESETS = {
    "Christmas": {"colors": [[0, 200, 0], [255, 0, 0], [0, 70, 255], [140, 0, 220],
                             [255, 200, 0], [255, 255, 255], [255, 80, 180]], "step_ms": 350},
    "Classic Red/Green": {"colors": [[255, 0, 0], [0, 200, 0]], "step_ms": 400},
    "All White": {"colors": [[255, 255, 255]], "step_ms": 400},
    "Red White Blue": {"colors": [[255, 0, 0], [255, 255, 255], [0, 70, 255]], "step_ms": 350},
    "Candy": {"colors": [[255, 80, 180], [0, 200, 0], [255, 255, 255], [255, 0, 0]], "step_ms": 350},
}
for _name, _pal in shows.PALETTES.items():  # the new colour palettes, as one-tap presets
    DEFAULT_PRESETS.setdefault(_name, {"colors": _pal, "step_ms": 400})
PRESETS = _load_json("presets.json", DEFAULT_PRESETS)
for _k, _v in DEFAULT_PRESETS.items():
    PRESETS.setdefault(_k, _v)
PARTY_THEMES = _load_json("party.json", _v_themes(DEFAULT_PARTY_THEMES), _v_themes)
for _k, _v in DEFAULT_PARTY_THEMES.items():
    PARTY_THEMES.setdefault(_k, _v)  # new default themes always appear, even with a saved party.json


@app.route("/api/presets")
def api_presets():
    return jsonify(PRESETS)


# ---- setup + discovery ----
@app.route("/api/effects")
def api_effects():
    return jsonify(EFFECTS)


_last_scan_error = None


_udp_4002_lock = threading.Lock()   # bulbs answer on UDP 4002: scan and status checks take turns


def _query_status(ips, timeout=1.5):
    """Ask bulbs whether they're on (Govee LAN "devStatus"). Read-only.
    Returns {ip: {"on": bool, "brightness": int, "color": [r, g, b]}} for the bulbs that answered."""
    out = {}
    want = set(ips)
    if not want:
        return out
    msg = json.dumps({"msg": {"cmd": "devStatus", "data": {}}}).encode()
    with _udp_4002_lock:
        rx = tx = None
        try:
            rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            rx.bind(("0.0.0.0", 4002))
            rx.settimeout(0.25)
            tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            for ip in want:
                tx.sendto(msg, (ip, LAN_PORT))
            end = time.time() + timeout
            while time.time() < end and len(out) < len(want):
                try:
                    data, addr = rx.recvfrom(65535)
                except socket.timeout:
                    continue
                try:
                    d = json.loads(data)["msg"]
                    if d.get("cmd") == "devStatus" and addr[0] in want:
                        s = d.get("data") or {}
                        c = s.get("color") or {}
                        out[addr[0]] = {"on": bool(s.get("onOff")), "brightness": s.get("brightness"),
                                        "color": [c.get("r", 0), c.get("g", 0), c.get("b", 0)]}
                except Exception:
                    continue
        except OSError:
            pass
        finally:
            for s in (rx, tx):
                try:
                    s and s.close()
                except Exception:
                    pass
    return out


def _lan_scan(timeout=1.2, passes=3):
    """UDP broadcast scan for Govee bulbs. Returns {device_id: ip}.
    A failure (e.g. port 4002 already taken by Home Assistant) is kept in _last_scan_error."""
    with _udp_4002_lock:
        return _lan_scan_locked(timeout, passes)


def _lan_scan_locked(timeout, passes):
    global _last_scan_error
    _last_scan_error = None
    found = {}
    scan = json.dumps({"msg": {"cmd": "scan", "data": {"account_topic": "reserve"}}}).encode()
    try:
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        rx.bind(("0.0.0.0", 4002))
        rx.settimeout(timeout)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            mreq = socket.inet_aton("239.255.255.250") + socket.inet_aton("0.0.0.0")
            tx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        except Exception:
            pass
        for _ in range(passes):
            tx.sendto(scan, ("239.255.255.250", 4001))
            tx.sendto(scan, ("255.255.255.255", 4001))
            while True:
                try:
                    data, addr = rx.recvfrom(65535)
                except socket.timeout:
                    break
                try:
                    j = json.loads(data)
                    dev = j["msg"]["data"].get("device")
                    if dev:
                        found[dev] = addr[0]
                except Exception:
                    continue
        tx.close(); rx.close()
    except OSError as e:
        if getattr(e, "errno", None) in (98, 10048) or getattr(e, "winerror", None) == 10048:
            _last_scan_error = ("UDP port 4002 is already in use by another program "
                                "(often Home Assistant's Govee integration). Close it and scan again.")
        else:
            _last_scan_error = f"Network scan failed: {e}. Check that your firewall allows UDP port 4002."
        _log(f"scan error: {e}")
    except Exception as e:
        _last_scan_error = f"Network scan failed: {e}"
        _log(f"scan error: {e}")
    return found


def _rediscover_loop():
    """Periodically re-scan and update bulb IPs when DHCP reassigns them."""
    while True:
        time.sleep(15 * 60)
        try:
            found = _lan_scan()
            changed = False
            for dev, ip in found.items():
                if dev in LAN_MAP and LAN_MAP[dev] != ip:
                    _log(f"bulb IP changed: {NAMES.get(dev, dev)} {LAN_MAP[dev]} -> {ip}")
                    LAN_MAP[dev] = ip
                    changed = True
                    # usually means it was power-cycled: put it back in the right state
                    try:
                        _on_bulb_back(ip)
                    except Exception:
                        traceback.print_exc()
            if changed:
                _write_json(os.path.join(BASE_DIR, "lan_devices.json"), LAN_MAP)
        except Exception:
            pass


@app.route("/api/scan")
def api_scan():
    """LAN discovery: multicast/broadcast scan for Govee bulbs (UDP 4001 -> 4002)."""
    refresh_names()  # pull friendly names from Govee cloud so new bulbs show real names
    found = _lan_scan()
    out = {dev: {"ip": ip, "name": NAMES.get(dev, dev)} for dev, ip in found.items()}
    return jsonify({"found": out, "count": len(out), "error": _last_scan_error})


@app.route("/api/setup", methods=["POST"])
def api_setup():
    """One-shot setup: save API key + LAN device map, then refresh names."""
    global LAN_MAP, API_KEY
    body = request.get_json(force=True) or {}
    cfg_dir = BASE_DIR
    key = body.get("api_key", "")
    devices = body.get("devices", {})
    if not key and not devices:
        return jsonify(error="api_key or devices is required"), 400
    if devices:
        import ipaddress
        clean = {}
        for k, v in (devices.items() if isinstance(devices, dict) else []):
            try:
                if isinstance(k, str) and k.strip() and isinstance(v, str):
                    clean[k.strip()] = str(ipaddress.IPv4Address(v.strip()))
            except ValueError:
                pass
        if not clean:
            return jsonify(error="devices must be {device_id: ipv4}"), 400
        devices = clean
    if key:
        _write_json(os.path.join(cfg_dir, "config.json"), {"api_key": key})
        API_KEY = key
    if devices:
        # merge, don't replace: re-running setup must not drop bulbs added earlier by hand
        merged = dict(LAN_MAP)
        merged.update(devices)
        _write_json(os.path.join(cfg_dir, "lan_devices.json"), merged)
        LAN_MAP = merged
    if key:
        refresh_names()
    return jsonify(saved=True, api_key=bool(key), bulbs=len(LAN_MAP))


# ---- scheduler (run an effect at a set time) ----
def _name_key(device_id):
    """Order key: 'Giant LED Bulb N' first (numeric), then named zones by their physical walk order."""
    name = NAMES.get(device_id, device_id)
    n = name.strip().lower()
    # "giant led bulb N" -> group 0, numeric N
    m = re.search(r"giant\s+led\s+bulb\s+(\d+)", n)
    if m:
        return (0, int(m.group(1)), n)
    # named zones in explicit walk order (garage right -> garage left -> front door)
    if "garage" in n and "right" in n:
        return (1, 0, n)
    if "garage" in n and "left" in n:
        return (1, 1, n)
    if "front" in n:
        return (1, 2, n)
    # any other trailing number -> group 2, numeric
    m = re.search(r"(\d+)\s*$", n)
    if m:
        return (2, int(m.group(1)), n)
    # no number -> group 3, alphabetical
    return (3, 0, n)


def _ordered_ips():
    entries = []
    for device_id, ip in LAN_MAP.items():
        pos = LAYOUT.get(device_id) or {}
        entries.append((pos.get("order"), _name_key(device_id), ip))
    if entries and all(e[0] is not None for e in entries):
        entries.sort(key=lambda e: e[0])
    else:
        entries.sort(key=lambda e: e[1])
    return [e[2] for e in entries]


def _ordered_ips_for_theme(cfg):
    order = cfg.get("order") or []
    if not order:
        return _ordered_ips()
    by_id = {device_id: ip for device_id, ip in LAN_MAP.items()}
    ips = [by_id[d] for d in order if d in by_id]
    seen = set(ips)
    for device_id, ip in LAN_MAP.items():
        if ip not in seen:
            ips.append(ip)
            seen.add(ip)
    return ips


SCHEDULES = _load_json("schedules.json", [], _v_schedules)


def _save_schedules():
    _write_json(os.path.join(BASE_DIR, "schedules.json"), SCHEDULES)


def _scheduler_loop():
    last_fired = {}
    while True:
        try:
            now = time.localtime()
            hm = f"{now.tm_hour:02d}:{now.tm_min:02d}"
            ymd_hm = f"{now.tm_year}-{now.tm_mon:02d}-{now.tm_mday:02d} {hm}"
            wd = now.tm_wday
            for sch in list(SCHEDULES):
                # one malformed schedule must not stop every other schedule (or automation)
                try:
                    if not isinstance(sch, dict): continue
                    if not sch.get("enabled", True): continue
                    if sch.get("time") != hm: continue
                    days = sch.get("days")
                    if isinstance(days, list) and days and wd not in days: continue
                    sid = sch.get("id", "")
                    if last_fired.get(sid) == ymd_hm: continue
                    last_fired[sid] = ymd_hm
                    ips = _ordered_ips()
                    if ips:
                        _party_stop.set()  # a schedule takes over from a running party
                        _log(f"schedule fired: {sch.get('name') or sid}")
                        _event("show_start", f"⏰ {sch.get('name') or 'Schedule'} started",
                               f"Playing {sch.get('effect', 'chase')}.")
                        start_effect(ips, sch.get("effect", "chase"),
                                     sch.get("colors", [[255, 0, 0]]),
                                     sch.get("step_ms", 400))
                except Exception:
                    traceback.print_exc()
        except Exception:
            traceback.print_exc()
        try:
            _check_automation()
        except Exception:
            traceback.print_exc()
        try:
            _background_checks()
        except Exception:
            traceback.print_exc()
        time.sleep(20)


@app.route("/api/schedules", methods=["GET"])
def api_schedules():
    return jsonify(SCHEDULES)


@app.route("/api/schedules", methods=["POST"])
def api_schedules_add():
    body = request.get_json(force=True) or {}
    given_id = (str(body.get("id") or "")).strip() or None
    sch = _v_schedule({
        "id": given_id or f"sch{int(time.time()*1000)}",
        "time": body.get("time", ""),
        "days": body.get("days"),
        "effect": body.get("effect", "chase"),
        "colors": body.get("colors", [[255, 0, 0]]),
        "step_ms": body.get("step_ms", 400),
        "name": body.get("name", ""),
        "enabled": True,
    })
    if not sch:
        return jsonify(error="time must be HH:MM (24-hour)"), 400
    if given_id:
        for i, s in enumerate(SCHEDULES):
            if s.get("id") == given_id:
                sch["enabled"] = s.get("enabled", True)
                SCHEDULES[i] = sch
                _save_schedules()
                return jsonify(saved=True, schedule=sch, updated=True)
    SCHEDULES.append(sch)
    _save_schedules()
    return jsonify(saved=True, schedule=sch)


@app.route("/api/schedules/<sid>", methods=["DELETE"])
def api_schedules_del(sid):
    global SCHEDULES
    before = len(SCHEDULES)
    SCHEDULES = [s for s in SCHEDULES if s.get("id") != sid]
    if len(SCHEDULES) == before:
        return jsonify(error="not found"), 404
    _save_schedules()
    return jsonify(deleted=True)


@app.route("/api/schedules/<sid>/toggle", methods=["POST"])
def api_schedules_toggle(sid):
    for s in SCHEDULES:
        if s.get("id") == sid:
            s["enabled"] = not s.get("enabled", True)
            _save_schedules()
            return jsonify(toggled=True, enabled=s["enabled"])
    return jsonify(error="not found"), 404


# ---- sunrise/sunset automation (dusk → dawn) ----
AUTOMATION = _load_json("automation.json", dict(AUTOMATION_DEFAULTS), _v_automation)

_sun_cache = {"date": None, "sunrise": None, "sunset": None, "failed_at": 0.0}


def _get_sun_times(lat, lon):
    import datetime as _dt
    today = _dt.date.today()
    if _sun_cache["date"] == today and _sun_cache["sunrise"] is not None:
        return _sun_cache["sunrise"], _sun_cache["sunset"]
    # offline: don't hang the scheduler for 10 s every 20 s — retry every 10 minutes,
    # and keep using yesterday's times meanwhile (they're within a couple of minutes)
    if time.time() - _sun_cache["failed_at"] < 600:
        return _sun_cache["sunrise"], _sun_cache["sunset"]
    try:
        r = requests.get("https://api.sunrise-sunset.org/json",
                         params={"lat": lat, "lng": lon, "formatted": 0}, timeout=10)
        d = r.json().get("results", {})

        def to_min(iso):
            dt = _dt.datetime.fromisoformat(iso)  # aware UTC
            local = dt.astimezone()
            return local.hour * 60 + local.minute
        sunrise = to_min(d["sunrise"])
        sunset = to_min(d["sunset"])
        _sun_cache.update({"date": today, "sunrise": sunrise, "sunset": sunset, "failed_at": 0.0})
        return sunrise, sunset
    except Exception:
        _sun_cache["failed_at"] = time.time()
        return _sun_cache["sunrise"], _sun_cache["sunset"]


_auto_on = False
_manual_override = False    # you turned lights on by hand during the day: don't fight it until the next sunset/sunrise
_last_enforce = 0.0


def _off_minute(sr, ss):
    """Minute of day the show turns off: the "Turn off at" time if one is set (and it's at night),
    otherwise sunrise."""
    t = AUTOMATION.get("off_time") or ""
    if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
        m = int(t[:2]) * 60 + int(t[3:])
        daytime = (sr <= m < ss) if ss > sr else not (ss <= m < sr)
        if not daytime:          # an off time in the middle of the day makes no sense: use sunrise
            return m
    return sr


def _is_night():
    """True while the lights should be on: from sunset until the off time (sunrise, or the
    "Turn off at" time). False outside that window, None if sun times aren't known yet."""
    sr, ss = _get_sun_times(AUTOMATION.get("lat"), AUTOMATION.get("lon"))
    if sr is None or ss is None:
        return None
    end = _off_minute(sr, ss)
    now = time.localtime()
    cur = now.tm_hour * 60 + now.tm_min
    # the window can wrap past midnight (off at sunrise or 1 AM; or sunset after midnight in UTC)
    return (ss <= cur < end) if ss < end else (cur >= ss or cur < end)


def _show_running():
    return bool(PARTY_NOW.get("theme")) or bool(
        _effect_thread and _effect_thread.is_alive() and not _effect_stop.is_set())


def _desired_state():
    """What the lights should be doing right now: "show" (an effect/party is running),
    "off" (sunset automation says it's daytime and nobody switched them on by hand, or tonight's
    show was skipped), or None."""
    if _show_running():
        return "show"
    if AUTOMATION.get("enabled") and _skip_active():
        return "off"
    if AUTOMATION.get("enabled") and AUTOMATION.get("off_at_sunrise") and not _manual_override \
            and _is_night() is False:
        return "off"
    return None


_manual_since = 0.0     # when lights were switched on by hand during the day
_last_status_check = 0.0


def _manual_minutes():
    """Settings: how long lights switched on by hand in the day stay on (0 = until sunset)."""
    return int(SETTINGS.get("manual_minutes", 60))


def _mark_manual(source="PrismLume"):
    """Someone switched lights on by hand during the day: leave them on for the time set in
    Settings (default 60 min), then switch them off again."""
    global _manual_override, _manual_since
    if _is_night() is False and AUTOMATION.get("enabled") and AUTOMATION.get("off_at_sunrise"):
        if not _manual_override:
            mins = _manual_minutes()
            _log(f"lights switched on by hand ({source}) — "
                 + (f"they'll go off again in {mins} min" if mins else "leaving them on until sunset"))
            _manual_since = time.time()
        _manual_override = True


def _daytime_manual_check():
    """During the day (sunset automation on, no show running), once a minute:
    - ask the bulbs if they're on, so lights switched on in the Govee app or by hand are noticed;
    - when the hand-on time from Settings runs out, switch them off again;
    - if everything was switched off by hand, forget the hand-on."""
    global _manual_override, _manual_since, _last_status_check
    if not (AUTOMATION.get("enabled") and AUTOMATION.get("off_at_sunrise")) or _show_running() \
            or _is_night() is not False:
        return
    now = time.time()
    mins = _manual_minutes()
    if _manual_override and mins and now - _manual_since >= mins * 60:
        _manual_override = False
        _manual_since = 0.0
        _log(f"hand-on time ({mins} min) is up — switching the lights off (sunset automation)")
        _event("show_end", "💡 Lights switched off", f"They were on by hand for {mins} minutes.")
        for ip in LAN_MAP.values():
            lan_turn(ip, False)
        return
    if now - _last_status_check < 60:
        return
    _last_status_check = now
    status = _query_status(list(LAN_MAP.values()))
    on = [ip for ip, s in status.items() if s["on"]]
    for ip, s in status.items():
        CURRENT.setdefault(ip, {})["on"] = s["on"]
    if on and not _manual_override:
        _mark_manual(source="Govee app or switch")
    elif not on and status and _manual_override:
        _manual_override = False          # all switched off again by hand: back to normal
        _manual_since = 0.0


def _on_bulb_back(ip):
    want = _desired_state()
    name = NAMES.get(next((d for d, i in LAN_MAP.items() if i == ip), ""), ip)
    if want == "off":
        _log(f"{name} came back on during the day — turning it off (sunset automation)")
        lan_turn(ip, False)
        # a bulb that has just booted can answer ping a moment before it listens for commands
        threading.Timer(6.0, lambda: _desired_state() == "off" and lan_turn(ip, False)).start()
    elif want == "show":
        _log(f"{name} came back — rejoining the running show")
        lan_turn(ip, True)
        lan_brightness(ip, 100)


def _enforce_daytime_off():
    """Keep the lights off during the day. Runs once right after startup / sunrise (lights may have
    been left on, or PrismLume was restarted). After that, replugged bulbs are caught by the online
    check; only where ping can't run (some Docker setups) is "off" re-sent every 5 minutes."""
    global _last_enforce
    if _desired_state() != "off":
        return
    now = time.time()
    if _last_enforce and (_ping_works() or now - _last_enforce < 300):
        return
    _last_enforce = now
    for ip in LAN_MAP.values():
        lan_control(ip, "turn", {"value": 0})
        CURRENT.setdefault(ip, {})["on"] = False


# ---- skip tonight's show (tray menu / API): the lights stay off until tonight's show would end.
# Saved to disk so a restart or a replugged bulb doesn't bring the show back.
_skip = _load_json("skip_tonight.json", {"until": 0.0},
                   lambda d: {"until": float(d.get("until", 0) or 0)} if isinstance(d, dict) else {"until": 0.0})


def _skip_active(now=None):
    return (time.time() if now is None else now) < _skip["until"]


def _tonight_end(now=None):
    """When tonight's show would end: the off time after tonight's sunset (or now, if it's night)."""
    now = time.time() if now is None else now
    try:
        sr, ss = _get_sun_times(AUTOMATION.get("lat"), AUTOMATION.get("lon"))
        if sr is None or ss is None:
            raise ValueError
        off_m = _off_minute(sr, ss)
        start = now if _is_night() else next(a for a in (_at_minute(0, ss), _at_minute(1, ss)) if a > now)
        return next(a for a in (_at_minute(d, off_m) for d in range(0, 3)) if a > start)
    except Exception:
        return now + 18 * 3600


def _set_skip_tonight(on):
    """Skip (or un-skip) tonight's sunset show. Returns when the skip ends (0 when off)."""
    global _auto_on
    if on:
        _skip["until"] = _tonight_end()
        _write_json(os.path.join(BASE_DIR, "skip_tonight.json"), _skip)
        _log("tonight's show skipped until " + time.strftime("%a %I:%M %p", time.localtime(_skip["until"])))
        if _is_night() and (_auto_on or _show_running()):
            _party_stop.set()
            _effect_stop.set()
            if _effect_thread and _effect_thread.is_alive():
                _effect_thread.join(timeout=3)
            for ip in LAN_MAP.values():
                lan_turn(ip, False)
    else:
        _skip["until"] = 0.0
        _write_json(os.path.join(BASE_DIR, "skip_tonight.json"), _skip)
        _log("skip cancelled — tonight's show is back on")
        if _is_night() and not _show_running():
            _auto_on = False             # the automation starts the show on its next check
    return _skip["until"]


@app.route("/api/skip_tonight")
def api_skip_tonight():
    return jsonify(skip=_skip_active(), until=_skip["until"] if _skip_active() else None)


@app.route("/api/skip_tonight", methods=["POST"])
def api_skip_tonight_set():
    body = request.get_json(force=True) or {}
    if not isinstance(body.get("skip"), bool):
        return jsonify(error="skip must be true or false"), 400
    until = _set_skip_tonight(body["skip"])
    if body["skip"]:
        threading.Thread(target=_check_automation, daemon=True).start()
    return jsonify(skip=body["skip"], until=until or None)


def _check_automation():
    global _auto_on, _manual_override, _last_enforce
    if not AUTOMATION.get("enabled"):
        return
    _ensure_online_thread()     # needed to notice bulbs that get plugged back in
    nighttime = _is_night()
    if nighttime is None:
        return
    if nighttime and AUTOMATION.get("on_at_sunset") and not _auto_on and _skip_active():
        _auto_on = True                  # tonight is skipped: count it as handled, lights stay off
        _log("automation: sunset, but tonight's show is skipped (tray menu) — lights stay off")
    elif nighttime and AUTOMATION.get("on_at_sunset") and not _auto_on:
        _auto_on = True
        _manual_override = False
        _last_enforce = 0.0
        _log("automation: sunset — turning on")
        theme_name = AUTOMATION.get("theme") or AUTOMATION.get("effect") or "the show"
        off_t = AUTOMATION.get("off_time")
        _event("show_start", f"🎄 {theme_name.title()} show started",
               "Lights on for sunset" + (f" — they'll go off at {_fmt12(off_t)}." if off_t else " — until sunrise."))
        ips = _ordered_ips()
        if ips:
            theme = AUTOMATION.get("theme")
            if theme:
                _start_party(theme)
            else:
                _party_stop.set()
                start_effect(ips, AUTOMATION.get("effect", "chase"),
                             AUTOMATION.get("colors", [[255, 200, 120]]),
                             AUTOMATION.get("step_ms", 400))
    elif not nighttime and AUTOMATION.get("off_at_sunrise") and _auto_on:
        _auto_on = False
        _manual_override = False
        _last_enforce = time.time()      # the full "off" below counts as this morning's enforcement
        _log("automation: " + (f"show ends ({AUTOMATION['off_time']})" if AUTOMATION.get("off_time") else "sunrise")
             + " — turning off")
        _event("show_end", "🌙 Show ended", "The lights are off" +
               (" for the night." if AUTOMATION.get("off_time") else " — good morning."))
        _party_stop.set()
        _effect_stop.set()
        # join the effect thread so no late color command lands after the off
        if _effect_thread and _effect_thread.is_alive():
            _effect_thread.join(timeout=3)
        for ip in LAN_MAP.values():
            lan_turn(ip, False)
    _enforce_daytime_off()
    _daytime_manual_check()


def _at_minute(day_offset, minute):
    """Epoch time for local date today+day_offset at a minute-of-day (handles DST via mktime)."""
    import datetime as _dt
    d = _dt.date.today() + _dt.timedelta(days=day_offset)
    return time.mktime((d.year, d.month, d.day, int(minute) // 60, int(minute) % 60, 0, 0, 0, -1))


def _next_events(now=None):
    """Upcoming moments the lights switch on or off by themselves, soonest first:
    sunset/sunrise automation, your schedules, and the hand-on timer."""
    now = time.time() if now is None else now
    ev = []
    if AUTOMATION.get("enabled"):
        sr, ss = _get_sun_times(AUTOMATION.get("lat"), AUTOMATION.get("lon"))
        if sr is not None and ss is not None:
            off_m = _off_minute(sr, ss)
            for want, minute, kind, label in (("on_at_sunset", ss, "on", "Sunset"),
                                              ("off_at_sunrise", off_m, "off",
                                               "Sunrise" if off_m == sr else "Show ends")):
                if AUTOMATION.get(want):
                    at = _at_minute(0, minute)
                    if at <= now:
                        at = _at_minute(1, minute)   # tomorrow's is within a minute or two of today's
                    detail = (AUTOMATION.get("theme") or AUTOMATION.get("effect") or "") if kind == "on" else ""
                    ev.append({"kind": kind, "at": at, "label": label, "detail": detail})
    mins = _manual_minutes()
    if _manual_override and mins and _manual_since:
        ev.append({"kind": "off", "at": _manual_since + mins * 60, "label": "Hand-on timer", "detail": ""})
    for sch in SCHEDULES:
        if not sch.get("enabled", True):
            continue
        try:
            hh, mm = (int(x) for x in sch["time"].split(":"))
        except (KeyError, ValueError):
            continue
        days = sch.get("days") or None
        for off in range(0, 8):
            at = _at_minute(off, hh * 60 + mm)
            if at <= now:
                continue
            if days and time.localtime(at).tm_wday not in days:
                continue
            ev.append({"kind": "on", "at": at, "label": sch.get("name") or "Schedule",
                       "detail": sch.get("effect", "")})
            break
    ev.sort(key=lambda e: e["at"])
    return ev


# ---- weather (Open-Meteo: free, no account or key) ----
_WMO = {0: ("Clear", "☀️"), 1: ("Mostly clear", "🌤️"), 2: ("Partly cloudy", "⛅"), 3: ("Cloudy", "☁️"),
        45: ("Fog", "🌫️"), 48: ("Fog", "🌫️"), 51: ("Light drizzle", "🌦️"), 53: ("Drizzle", "🌦️"),
        55: ("Heavy drizzle", "🌧️"), 56: ("Freezing drizzle", "🌧️"), 57: ("Freezing drizzle", "🌧️"),
        61: ("Light rain", "🌦️"), 63: ("Rain", "🌧️"), 65: ("Heavy rain", "🌧️"), 66: ("Freezing rain", "🌧️"),
        67: ("Freezing rain", "🌧️"), 71: ("Light snow", "🌨️"), 73: ("Snow", "🌨️"), 75: ("Heavy snow", "❄️"),
        77: ("Snow grains", "🌨️"), 80: ("Showers", "🌦️"), 81: ("Showers", "🌧️"), 82: ("Heavy showers", "⛈️"),
        85: ("Snow showers", "🌨️"), 86: ("Snow showers", "❄️"), 95: ("Thunderstorm", "⛈️"),
        96: ("Thunderstorm, hail", "⛈️"), 99: ("Thunderstorm, hail", "⛈️")}
_weather_cache = {"at": 0.0, "key": None, "data": None}


def _wet_kind(code):
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if 51 <= code <= 67 or 80 <= code <= 82 or code >= 95:
        return "rain"
    return None


def _weather_summary(raw, unit, show_until=None, now=None):
    """Current conditions plus the first hour of likely rain/snow before the show ends."""
    now = time.time() if now is None else now
    cur = raw.get("current") or {}
    code = int(cur.get("weather_code", 0) or 0)
    text, icon = _WMO.get(code, ("", "🌡️"))
    if code in (0, 1) and not cur.get("is_day", 1):
        icon = "🌙"
    out = {"temp": round(cur.get("temperature_2m", 0)), "unit": unit, "text": text, "icon": icon,
           "wind": round(cur.get("wind_speed_10m", 0) or 0), "wind_unit": "mph" if unit == "F" else "km/h",
           "alert": None}
    h = raw.get("hourly") or {}
    until = show_until or now + 12 * 3600
    for t, p, c in zip(h.get("time") or [], h.get("precipitation_probability") or [], h.get("weather_code") or []):
        if t + 3600 <= now or t > until:
            continue
        kind = _wet_kind(int(c or 0))
        if (p or 0) >= 40 or (kind and (p or 0) >= 25):
            out["alert"] = {"kind": kind or "rain", "at": max(t, now), "prob": int(p or 0),
                            "text": _WMO.get(int(c or 0), ("", ""))[0]}
            break
    return out


@app.route("/api/weather")
def api_weather():
    """Weather at the sunset-automation location, and a heads-up if rain or snow is likely
    before tonight's show ends (H6008-style bulbs aren't rain-rated)."""
    lat, lon = AUTOMATION.get("lat"), AUTOMATION.get("lon")
    if lat is None or lon is None:
        return jsonify(error="set your ZIP code in ⏰ Schedule first"), 404
    unit = SETTINGS.get("temp_unit", "F")
    key = (round(float(lat), 2), round(float(lon), 2), unit)
    now = time.time()
    if not (_weather_cache["data"] and _weather_cache["key"] == key and now - _weather_cache["at"] < 900):
        err = None
        for _try in range(2):     # the first connection is sometimes slow to set up: try twice
            try:
                r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=8, params={
                    "latitude": lat, "longitude": lon, "timezone": "auto", "timeformat": "unixtime",
                    "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
                    "hourly": "precipitation_probability,weather_code", "forecast_hours": 18,
                    "temperature_unit": "fahrenheit" if unit == "F" else "celsius",
                    "wind_speed_unit": "mph" if unit == "F" else "kmh"})
                r.raise_for_status()
                _weather_cache.update(at=now, key=key, data=r.json())
                err = None
                break
            except Exception as e:
                err = e
        if err is not None and not _weather_cache["data"]:
            return jsonify(error=f"weather unavailable ({err.__class__.__name__})"), 503
    off = next((e for e in _next_events(now) if e["kind"] == "off"), None)
    return jsonify(_weather_summary(_weather_cache["data"], unit, off["at"] if off else None, now))


@app.route("/api/next")
def api_next():
    """When the lights next switch on and off by themselves (for the countdown by the clock)."""
    now = time.time()
    ev = _next_events(now)
    nxt = lambda k: next((e for e in ev if e["kind"] == k), None)   # noqa: E731
    return jsonify(now=now, running=_show_running(), next_on=nxt("on"), next_off=nxt("off"), events=ev[:6])


@app.route("/api/automation", methods=["GET"])
def api_automation():
    sr, ss = _get_sun_times(AUTOMATION.get("lat"), AUTOMATION.get("lon"))
    def fmt(m):
        if m is None:
            return None
        h, mm = m // 60, m % 60
        hr = h % 12
        if hr == 0:
            hr = 12
        return f"{hr}:{mm:02d} {'PM' if h >= 12 else 'AM'}"
    return jsonify({**AUTOMATION, "sunrise": fmt(sr), "sunset": fmt(ss)})


@app.route("/api/automation", methods=["POST"])
def api_automation_set():
    global AUTOMATION
    body = request.get_json(force=True) or {}
    merged = dict(AUTOMATION)
    for k in ("enabled", "lat", "lon", "on_at_sunset", "off_at_sunrise", "theme", "effect", "colors", "step_ms",
              "zip", "city", "state", "off_time"):
        if k in body:
            merged[k] = body[k]
    if body.get("off_time"):
        merged["off_at_sunrise"] = True      # picking an off time means "do turn them off"
    AUTOMATION = _v_automation(merged)
    _write_json(os.path.join(BASE_DIR, "automation.json"), AUTOMATION)
    return jsonify(saved=True, automation=AUTOMATION)


@app.route("/api/geocode")
def api_geocode():
    zipc = request.args.get("zip", "").strip()
    if not zipc:
        return jsonify(error="zip is required"), 400
    try:
        r = requests.get(f"https://api.zippopotam.us/us/{zipc}", timeout=10)
        if r.status_code != 200:
            return jsonify(error=f"zip not found ({r.status_code})"), 404
        d = r.json()
        place = d["places"][0]
        return jsonify(zip=zipc,
                       lat=float(place["latitude"]), lon=float(place["longitude"]),
                       city=place.get("place name", ""), state=place.get("state", ""))
    except Exception as e:
        return jsonify(error=str(e)), 500


# ---- scenes (save/recall per-bulb colors) + trigger URL ----
SCENES = _load_json("scenes.json", {}, _v_scenes)


def _save_scenes():
    _write_json(os.path.join(BASE_DIR, "scenes.json"), SCENES)


@app.route("/api/scenes", methods=["GET"])
def api_scenes():
    return jsonify(SCENES)


@app.route("/api/scenes", methods=["POST"])
def api_scenes_save():
    body = request.get_json(force=True) or {}
    name = (body.get("name") or "").strip()
    state = body.get("state") or {}
    if not name or not state:
        return jsonify(error="name and state are required"), 400
    if any(c in name for c in "/?#"):
        return jsonify(error="name cannot contain / ? #"), 400
    state = _v_scenes({name: state}).get(name[:60]) or {}
    if not state:
        return jsonify(error="state must be {ip: [r, g, b]}"), 400
    SCENES[name[:60]] = state
    _save_scenes()
    return jsonify(saved=True, name=name, bulbs=len(state))


@app.route("/api/scenes/<name>", methods=["DELETE"])
def api_scenes_del(name):
    if name in SCENES:
        del SCENES[name]
        _save_scenes()
        return jsonify(deleted=True)
    return jsonify(error="not found"), 404


@app.route("/api/scenes/<name>/apply", methods=["POST"])
def api_scenes_apply(name):
    state = SCENES.get(name)
    _mark_manual()
    if not state:
        return jsonify(error="scene not found"), 404
    n = 0
    for ip, rgb in state.items():
        if _known_ip(ip):
            lan_turn(ip, True)
            lan_color(ip, rgb)
            n += 1
    return jsonify(applied=True, name=name, bulbs=n)


@app.route("/api/trigger_url/<name>")
def api_trigger_url(name):
    """Shareable trigger path for a scene; includes a token so it keeps working when a PIN is set."""
    if name not in SCENES:
        return jsonify(error="scene not found"), 404
    from urllib.parse import quote
    return jsonify(path=f"/trigger/{quote(name, safe='')}?k={_trigger_token(name)}")


@app.route("/trigger/<name>")
def trigger_scene(name):
    """Public trigger URL — hit /trigger/<scene> to recall a scene (Siri, Stream Deck, bookmark)."""
    state = SCENES.get(name)
    _mark_manual()
    if not state:
        return jsonify(error="unknown trigger"), 404
    for ip, rgb in state.items():
        if _known_ip(ip):
            lan_turn(ip, True)
            lan_color(ip, rgb)
    return jsonify(applied=True, name=name)


@app.route("/")
def index():
    """Send people to the right page: setup until a bulb is configured, then the dashboard."""
    from flask import redirect
    return redirect("/layout" if LAN_MAP else "/setup")


@app.route("/classic")
def classic():
    """Legacy cloud-API control page (kept for bulbs without LAN Control)."""
    return render_template_string(INDEX_HTML)


INDEX_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Govee Controller</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:-apple-system,Segoe UI,Roboto,sans-serif; background:radial-gradient(1200px 800px at 20% -10%, #1a2440 0%, #0b0f1a 55%, #05070d 100%); color:#e8ecf5; min-height:100vh; }
  header { padding:28px 32px 8px; }
  h1 { margin:0; font-size:26px; font-weight:700; letter-spacing:-.3px; }
  .sub { color:#8b95b0; font-size:13px; margin-top:4px; }
  main { padding:20px 32px 40px; display:grid; gap:16px; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); }
  .card { background:rgba(255,255,255,.045); border:1px solid rgba(255,255,255,.08); border-radius:16px; padding:18px;
          backdrop-filter:blur(14px); box-shadow:0 8px 30px rgba(0,0,0,.35); }
  .card h2 { margin:0 0 6px; font-size:16px; }
  .mac { color:#8b95b0; font-size:11px; font-family:monospace; margin-bottom:12px; }
  .row { display:flex; align-items:center; gap:10px; margin:8px 0; }
  button { background:linear-gradient(135deg,#3b5bdb,#7048e8); color:#fff; border:0; border-radius:10px; padding:9px 14px; font-size:13px; cursor:pointer; }
  button.off { background:linear-gradient(135deg,#5c6573,#39404d); }
  input[type=color] { width:42px; height:42px; border:0; border-radius:8px; background:none; cursor:pointer; }
  input[type=range] { flex:1; }
  .bar { display:flex; gap:8px; margin:14px 0 0; flex-wrap:wrap; }
  .chasepanel { grid-column:1 / -1; }
  .chasepanel .swatches { display:flex; gap:10px; margin:10px 0; }
  .sw { width:34px; height:34px; border-radius:50%; border:2px solid rgba(255,255,255,.25); cursor:pointer; }
</style></head>
<body>
<header><h1>Govee Controller</h1><div class="sub">Direct control · no app · no ads</div></header>
<main id="grid"></main>
<div class="chasepanel card" style="grid-column:1/-1">
  <h2>Chase</h2>
  <div class="row">Palette: <span id="palette" class="swatches"></span> <button onclick="addSwatch()">+ color</button></div>
  <div class="row">Step: <input id="stepms" type="range" min="200" max="5000" step="100" value="1000"> <span id="steplbl">1000ms</span></div>
  <div class="bar"><button id="chaseBtn" onclick="toggleChase()">Start chase</button> <button class="off" onclick="stopChase()">Stop</button></div>
</div>
<script>
let devices = [];
let chaseColors = [[255,0,0],[0,255,0],[0,0,255]];
let chasing = false;

function hex(rgb){ return '#'+rgb.map(c=>c.toString(16).padStart(2,'0')).join(''); }
function esc(v){ return String(v==null?'':v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;'); }

async function load(){
  const r = await fetch('/api/devices'); const d = await r.json();
  devices = (d.data && d.data.devices) ? d.data.devices.filter(x=>x.controllable) : [];
  document.getElementById('grid').innerHTML = devices.map((dev,i)=>`
    <div class="card">
      <h2>${esc(dev.deviceName || ('Bulb '+(i+1)))}</h2>
      <div class="mac">${esc(dev.model)} · ${esc(dev.device)}</div>
      <div class="row">
        <input type="color" value="#ffffff" oninput="setColor(${i},this.value)">
        <button onclick="toggle(${i})">On/Off</button>
        <button class="off" onclick="setBright(${i},100)">100%</button>
      </div>
      <div class="row"><input type="range" min="1" max="100" value="100" onchange="setBright(${i},this.value)"></div>
    </div>`).join('');
}

function post(url, body){ return fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()); }

function toggle(i){ const d=devices[i]; post('/api/control',{device:d.device,model:d.model,cmd:{name:'turn',value:'off'}}); setTimeout(()=>post('/api/control',{device:d.device,model:d.model,cmd:{name:'turn',value:'on'}}),120); }

function setColor(i, hexval){
  const c=[parseInt(hexval.slice(1,3),16),parseInt(hexval.slice(3,5),16),parseInt(hexval.slice(5,7),16)];
  const d=devices[i];
  post('/api/control',{device:d.device,model:d.model,cmd:{name:'color',value:{r:c[0],g:c[1],b:c[2]}}});
}

function setBright(i, v){ const d=devices[i]; post('/api/control',{device:d.device,model:d.model,cmd:{name:'brightness',value:parseInt(v)}}); }

function renderPalette(){ document.getElementById('palette').innerHTML = chaseColors.map((c,idx)=>`<div class="sw" style="background:${hex(c)}" onclick="chaseColors.splice(${idx},1);renderPalette()"></div>`).join(''); }
function addSwatch(){ const c=[Math.floor(Math.random()*255),Math.floor(Math.random()*255),Math.floor(Math.random()*255)]; chaseColors.push(c); renderPalette(); }

async function toggleChase(){
  const step=parseInt(document.getElementById('stepms').value);
  if(!chasing){ await post('/api/chase/start',{devices:devices.map(d=>({device:d.device,model:d.model})),colors:chaseColors,step_ms:step}); document.getElementById('chaseBtn').textContent='Chasing…'; chasing=true; }
  else { stopChase(); }
}
async function stopChase(){ await post('/api/chase/stop',{}); document.getElementById('chaseBtn').textContent='Start chase'; chasing=false; }

document.getElementById('stepms').oninput=function(){ document.getElementById('steplbl').textContent=this.value+'ms'; };
renderPalette(); load();
</script>
</body></html>"""



# ---- background photo + backup export/import ----
_BG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")


@app.route("/api/background", methods=["POST"])
def api_background_upload():
    f = request.files.get("image")
    if not f:
        return jsonify(error="no image file"), 400
    ext = os.path.splitext(f.filename or "")[1].lower() or ".jpg"
    if ext not in _BG_EXTS:
        return jsonify(error="unsupported image type"), 400
    for e in _BG_EXTS:
        old = os.path.join(BASE_DIR, "background" + e)
        if os.path.exists(old):
            try:
                os.remove(old)
            except Exception:
                pass
    f.save(os.path.join(BASE_DIR, "background" + ext))
    return jsonify(saved=True)


@app.route("/api/background")
def api_background_get():
    from flask import send_from_directory
    for ext in _BG_EXTS:
        if os.path.exists(os.path.join(BASE_DIR, "background" + ext)):
            return send_from_directory(BASE_DIR, "background" + ext)
    return jsonify(error="no background"), 404


@app.route("/api/background", methods=["DELETE"])
def api_background_delete():
    removed = False
    for e in _BG_EXTS:
        p = os.path.join(BASE_DIR, "background" + e)
        if os.path.exists(p):
            try:
                os.remove(p)
                removed = True
            except Exception:
                pass
    return jsonify(removed=removed)


@app.route("/api/backup")
def api_backup():
    return jsonify({
        "version": VERSION,
        "exported": time.strftime("%Y-%m-%d %H:%M"),
        "layout": LAYOUT,
        "names": NAMES,
        "scenes": SCENES,
        "schedules": SCHEDULES,
        "party_themes": PARTY_THEMES,
        "automation": AUTOMATION,
        "lan_devices": LAN_MAP,
    })


@app.route("/api/backup", methods=["POST"])
def api_backup_restore():
    global LAYOUT, NAMES, SCENES, SCHEDULES, PARTY_THEMES, AUTOMATION, LAN_MAP
    body = request.get_json(force=True) or {}
    restored = []
    # every section is validated first: a hand-edited or old backup can't break the app
    if isinstance(body.get("layout"), dict):
        LAYOUT = _v_layout(body["layout"]); _write_json(os.path.join(BASE_DIR, "layout.json"), LAYOUT); restored.append("layout")
    if isinstance(body.get("names"), dict):
        NAMES = _v_names(body["names"]); _write_json(os.path.join(BASE_DIR, "names.json"), NAMES); restored.append("names")
    if isinstance(body.get("scenes"), dict):
        SCENES = _v_scenes(body["scenes"]); _write_json(os.path.join(BASE_DIR, "scenes.json"), SCENES); restored.append("scenes")
    if isinstance(body.get("schedules"), list):
        SCHEDULES = _v_schedules(body["schedules"]); _write_json(os.path.join(BASE_DIR, "schedules.json"), SCHEDULES); restored.append("schedules")
    if isinstance(body.get("party_themes"), dict):
        PARTY_THEMES = _v_themes(body["party_themes"]); _write_json(os.path.join(BASE_DIR, "party.json"), PARTY_THEMES); restored.append("party_themes")
    if isinstance(body.get("automation"), dict):
        AUTOMATION = _v_automation(body["automation"]); _write_json(os.path.join(BASE_DIR, "automation.json"), AUTOMATION); restored.append("automation")
    if isinstance(body.get("lan_devices"), dict):
        LAN_MAP = _v_lan(body["lan_devices"]); _write_json(os.path.join(BASE_DIR, "lan_devices.json"), LAN_MAP); restored.append("lan_devices")
    return jsonify(restored=restored)


# ---- settings: port + allowed host names, phone link / QR code, self-restart ----
PORT_NOTE = None   # set at startup if the saved port was busy


def _port_free(p):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", p))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _lan_addresses():
    """Addresses a phone can use: the one this PC uses on the home network, plus Tailscale.
    Virtual adapters (Hyper-V, WSL, Docker, VPNs) are left out — a phone can't reach them."""
    import ipaddress
    out = []
    try:  # the address used to reach the network (connect on UDP sends no packets)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        primary = s.getsockname()[0]
        s.close()
        if not primary.startswith("127."):
            out.append({"ip": primary, "kind": "Home Wi-Fi"})
    except OSError:
        pass
    try:
        tailnet = ipaddress.ip_network("100.64.0.0/10")
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ipaddress.ip_address(ip) in tailnet and ip not in [o["ip"] for o in out]:
                out.append({"ip": ip, "kind": "Tailscale (works away from home)"})
    except OSError:
        pass
    return out


def _current_port():
    if RUNNING_PORT:
        return RUNNING_PORT
    try:
        return int((request.host or "").rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return 80


@app.route("/api/settings")
def api_settings():
    port = _current_port()
    return jsonify(port=port, saved_port=SETTINGS.get("port"), env_port=os.environ.get("PORT") or None,
                   allowed_hosts=SETTINGS.get("allowed_hosts", []), note=PORT_NOTE,
                   manual_minutes=_manual_minutes(), temp_unit=SETTINGS.get("temp_unit", "F"),
                   autostart=bool(SETTINGS.get("autostart", False)),
                   docker=os.path.exists("/.dockerenv"),
                   links=[{"kind": a["kind"], "url": f"http://{a['ip']}:{port}"} for a in _lan_addresses()])


@app.route("/api/qr")
def api_qr():
    """QR code (SVG) for one of this app's own phone links."""
    text = request.args.get("text", "")
    if not re.fullmatch(r"http://[0-9.]+:\d{2,5}(/[a-z]*)?", text):
        return jsonify(error="only PrismLume links can be turned into a QR code"), 400
    try:
        import segno
    except ImportError:
        return jsonify(error="QR codes need the 'segno' package"), 501
    import io
    from flask import Response
    buf = io.BytesIO()   # a full SVG document (with xmlns) so browsers can show it as an <img>
    segno.make(text, error="m").save(buf, kind="svg", scale=6, dark="#0b0f1e", light="#ffffff",
                                     border=2, xmldecl=False)
    return Response(buf.getvalue(), mimetype="image/svg+xml")


@app.route("/api/settings", methods=["POST"])
def api_settings_save():
    global SETTINGS
    body = request.get_json(force=True) or {}
    new = dict(SETTINGS)
    if "allowed_hosts" in body:
        hosts = body["allowed_hosts"]
        if isinstance(hosts, str):
            hosts = [h for h in re.split(r"[\s,]+", hosts) if h]
        new["allowed_hosts"] = hosts
    if body.get("temp_unit") in ("F", "C"):
        new["temp_unit"] = body["temp_unit"]
        _weather_cache.update(at=0.0)
    if "manual_minutes" in body:
        try:
            new["manual_minutes"] = int(body["manual_minutes"])
        except (TypeError, ValueError):
            return jsonify(error="minutes must be a number"), 400
    restart = False
    if "port" in body:
        p = body["port"]
        if p in (None, "", 0, "auto"):
            new["port"] = None
        else:
            try:
                p = int(p)
            except (TypeError, ValueError):
                return jsonify(error="port must be a number"), 400
            if not 1024 <= p <= 65535:
                return jsonify(error="pick a port between 1024 and 65535"), 400
            if p != _current_port() and not _port_free(p):
                return jsonify(error=f"port {p} is already in use by another program — try another"), 409
            new["port"] = p
        restart = new["port"] is not None and new["port"] != _current_port()
    if "autostart" in body:
        if not isinstance(body["autostart"], bool):
            return jsonify(error="autostart must be true or false"), 400
        new["autostart"] = body["autostart"]
    SETTINGS = _v_settings(new)
    _write_json(os.path.join(BASE_DIR, "settings.json"), SETTINGS)
    _log(f"settings saved: port={SETTINGS['port']} hosts={SETTINGS['allowed_hosts']} autostart={SETTINGS.get('autostart', False)}")
    autostart_result = None
    try:
        autostart_result = _set_autostart(SETTINGS.get("autostart", False))
    except Exception as e:
        autostart_result = {"autostart": SETTINGS.get("autostart", False), "applied": False, "note": str(e)}
    if restart:
        if os.environ.get("PORT"):
            return jsonify(saved=True, restarting=False, autostart=autostart_result,
                           note="Saved, but the PORT environment variable overrides it (Docker: change PORT in docker-compose.yml).")
        threading.Timer(1.0, _restart_self).start()
    return jsonify(saved=True, restarting=restart, port=SETTINGS["port"] or _current_port(),
                   autostart=autostart_result)


def _restart_self():
    """Start a fresh copy of PrismLume (picking up the new port), then exit this one."""
    import subprocess
    _log("restarting to apply settings")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_MEI", "_PYI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    if getattr(sys, "frozen", False) and os.name == "nt":
        exe = os.path.abspath(sys.executable)
        script = os.path.join(os.path.dirname(exe), "prismlume-restart.ps1")
        ps = f"""$ErrorActionPreference = 'SilentlyContinue'
$ids = @({os.getpid()})
$parent = Get-Process -Id {os.getppid()}
if ($parent -and $parent.Path -eq {_ps_quote(exe)}) {{ $ids += $parent.Id }}
Wait-Process -Id $ids -Timeout 30
Start-Process -FilePath {_ps_quote(exe)} -WorkingDirectory {_ps_quote(os.path.dirname(exe))}
Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force
"""
        with open(script, "w", encoding="utf-8-sig") as f:
            f.write(ps)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                          "-File", script], creationflags=flags, close_fds=True, env=env)
    else:
        # running from source: start the new copy after this one has released its port
        code = ("import os,sys,time,subprocess\n"
                f"time.sleep(2)\nsubprocess.Popen([{sys.executable!r}] + {sys.argv!r}, cwd={os.getcwd()!r})\n")
        subprocess.Popen([sys.executable, "-c", code], env=env, close_fds=True)
    time.sleep(0.5)
    os._exit(0)


def _find_free_port(start=8813, tries=40):
    for p in range(start, start + tries):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("0.0.0.0", p))
            s.close()
            return p
        except OSError:
            s.close()
            continue
    return 8813


def _heartbeat_path():
    return os.path.join(BASE_DIR, "heartbeat.txt")


_hb_state = "running"


def _write_heartbeat(state=None):
    """Tell the watchdog we're alive. state: "running", "quit" (stopped on purpose: don't
    relaunch) or "updating" (the updater is swapping the exe: wait). The state sticks, so the
    5-second loop doesn't overwrite it."""
    global _hb_state
    if state:
        _hb_state = state
    state = _hb_state
    try:
        path = _heartbeat_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "ts": time.time(), "port": RUNNING_PORT, "state": state,
                       "version": VERSION}, f)
        for _ in range(5):                      # the watchdog may be reading it this instant
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                time.sleep(0.1)
    except Exception:
        pass


def _quit_on_purpose():
    """Tray → Quit: tell the watchdog this was on purpose, then exit."""
    _write_heartbeat("quit")
    _log("quit from the tray")
    os._exit(0)


def _watchdog_alive():
    try:
        with open(os.path.join(BASE_DIR, "watchdog.lock"), encoding="utf-8") as f:
            return _pid_alive(f.read().strip())
    except Exception:
        return False


def _heartbeat_loop():
    beats = 0
    while True:
        try:
            _write_heartbeat()
        except Exception:
            pass
        beats += 1
        if beats % 12 == 0 and _hb_state == "running" and not _watchdog_alive():
            try:
                _spawn_watchdog()       # none running (or an older one stepped aside after an update)
            except Exception:
                pass
        try:
            time.sleep(5)
        except Exception:
            time.sleep(5)


def _pid_alive(pid):
    """Is this pid currently running? Safe on Windows (os.kill(pid, 0) would TerminateProcess it)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _terminate_pid(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return
    if pid <= 0 or pid == os.getpid():
        return
    try:
        if os.name == "nt":
            import subprocess
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["taskkill", "/F", "/PID", str(pid)],
                             creationflags=flags, close_fds=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).wait(timeout=10)
        else:
            import signal
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
            time.sleep(2)
            if _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass
    except Exception:
        pass


def _in_job():
    """Is this process inside a Windows job object? Programs started from some launchers (a
    terminal tab, an AI coding session, a game launcher...) are, and the whole job is closed
    when that launcher exits, taking PrismLume and a plain child watchdog down with it."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, os.getpid())
        r = ctypes.c_int(0)
        try:
            k.IsProcessInJob(h, None, ctypes.byref(r))
        finally:
            k.CloseHandle(h)
        return bool(r.value)
    except Exception:
        return False


def _app_cmd(*extra):
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable), *extra]
    return [sys.executable, os.path.abspath(__file__), *extra]           # the code, not the data folder


def _start_detached(cmd):
    """Start cmd so it outlives this process and whatever launched it. Returns how it was started.
    Inside a job: break away if the job allows it, otherwise ask Windows' own WMI service to start
    it (the new process belongs to WMI, not to the job)."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_MEI", "_PYI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    quiet = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if os.name == "nt" and _in_job():
        try:
            subprocess.Popen(cmd, cwd=BASE_DIR, close_fds=True, env=env,
                             creationflags=group | quiet | 0x01000000,       # CREATE_BREAKAWAY_FROM_JOB
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "broke away from job"
        except OSError:
            pass
        # WMI starts a hidden PowerShell outside the job; it sets PrismLume's own environment
        # (data folder, port, no tray...) and starts the real command, then exits
        keep = {k: v for k, v in env.items() if k.upper().startswith("PRISMLUME_") or k.upper() in ("PORT", "PYINSTALLER_RESET_ENVIRONMENT")}
        inner = "".join(f"$env:{k} = {_ps_quote(v)}; " for k, v in keep.items())
        inner += (f"Start-Process -FilePath {_ps_quote(cmd[0])} -WorkingDirectory {_ps_quote(BASE_DIR)} -WindowStyle Hidden"
                  + (f" -ArgumentList @({', '.join(_ps_quote(a) for a in cmd[1:])})" if len(cmd) > 1 else ""))
        import base64
        enc = base64.b64encode(inner.encode("utf-16-le")).decode()
        line = f"powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {enc}"
        ps = ("$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
              f"@{{CommandLine={_ps_quote(line)}; CurrentDirectory={_ps_quote(BASE_DIR)}}}; exit $r.ReturnValue")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                           creationflags=quiet, env=env, timeout=30,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return "via WMI (outside the job)"
    subprocess.Popen(cmd, cwd=BASE_DIR, close_fds=True, env=env, creationflags=group,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "normally"


def _launch_main_app():
    """Spawn a fresh PrismLume in NORMAL mode (no --watchdog)."""
    try:
        return _start_detached(_app_cmd())
    except Exception as e:
        try:
            _log(f"watchdog: launch failed ({e})")
        except Exception:
            pass
        return None


_instance_handle = None


def _claim_single_instance(wait_s=10.0):
    """Only one PrismLume per data folder. Waits a little (a restart or update may still be
    closing the old copy). False if another copy keeps running."""
    global _instance_handle
    import hashlib
    tag = hashlib.sha1(os.path.abspath(BASE_DIR).lower().encode()).hexdigest()[:16]
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.CreateMutexW.restype = ctypes.c_void_p
            h = k.CreateMutexW(None, False, f"Local\\PrismLume-{tag}")
            if not h:
                return True                     # can't tell: don't block startup
            r = k.WaitForSingleObject(ctypes.c_void_p(h), int(wait_s * 1000))
            if r in (0, 0x80):                  # ours (0x80: the last owner exited without releasing)
                _instance_handle = h
                return True
            k.CloseHandle(ctypes.c_void_p(h))
            return False
        except Exception:
            return True
    try:
        import fcntl
        f = open(os.path.join(BASE_DIR, "prismlume.instance"), "w")
        end = time.time() + wait_s
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                _instance_handle = f
                return True
            except OSError:
                if time.time() >= end:
                    f.close()
                    return False
                time.sleep(0.5)
    except Exception:
        return True


def _spawn_watchdog():
    """Fire-and-forget: ensure a watchdog process is running. Its own lock file prevents duplicates.
    Not in Docker: the container's restart policy does this job."""
    if os.path.exists("/.dockerenv") or os.environ.get("PRISMLUME_NO_WATCHDOG"):
        return
    try:
        how = _start_detached(_app_cmd("--watchdog"))
        _log(f"watchdog: started ({how})")
    except Exception as e:
        try:
            _log(f"watchdog: spawn failed ({e})")
        except Exception:
            pass


def _watchdog_main():
    """Supervisor loop — never binds Flask, never opens browser or tray. Restarts PrismLume if it
    dies or its HTTP thread hangs. Exits silently if another watchdog already holds the lock."""
    lock_path = os.path.join(BASE_DIR, "watchdog.lock")
    # single-instance lock
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode("utf-8"))
        finally:
            os.close(fd)
    except FileExistsError:
        existing = None
        try:
            with open(lock_path, encoding="utf-8") as f:
                existing = f.read().strip()
        except Exception:
            existing = None
        if existing and _pid_alive(existing):
            return 0  # another watchdog is already running
        # stale lock — take it over
        try:
            with open(lock_path, "w", encoding="utf-8") as f:
                f.write(str(os.getpid()))
        except Exception:
            return 0
    except Exception:
        return 0

    try:
        _log("watchdog: supervising")
    except Exception:
        pass

    import urllib.request

    def read_heartbeat():
        for _ in range(4):                      # the app may be replacing the file this instant
            try:
                with open(_heartbeat_path(), encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                time.sleep(0.3)
        return None

    def answering(port):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/ping", timeout=3) as r:
                return r.status == 200 and b"prismlume" in r.read(200)
        except Exception:
            return False

    last_good = {}                              # pid/port from the last heartbeat we could read
    http_fail_streak = 0
    recent_launches = []   # timestamps of our recent (re)launches
    consecutive_rapid = 0
    gave_up = False
    last_launch_at = 0.0

    while True:
        try:
            now = time.time()
            hb = read_heartbeat()
            if hb:
                last_good = {"pid": hb.get("pid"), "port": hb.get("port")}
                if hb.get("version") and hb["version"] != VERSION:
                    _log(f"watchdog: PrismLume is now {hb['version']} — this {VERSION} watchdog hands over")
                    try:
                        with open(lock_path, encoding="utf-8") as f:
                            mine = f.read().strip() == str(os.getpid())
                        if mine:
                            os.remove(lock_path)
                    except OSError:
                        pass
                    return 0

            age = (now - float(hb["ts"])) if (hb and "ts" in hb) else None
            pid = hb.get("pid") if hb else None
            port = hb.get("port") if hb else None
            state = hb.get("state", "running") if hb else "running"
            if state == "quit":
                _log("watchdog: PrismLume was quit on purpose, so the watchdog stops too")
                try:
                    os.remove(lock_path)
                except OSError:
                    pass
                return 0
            if state == "updating" and age is not None and age < 180:
                time.sleep(15)          # the updater is swapping the exe and will start the new one
                continue

            in_grace = (now - last_launch_at) < 30 if last_launch_at else False
            fresh = age is not None and age <= 45

            need_restart = False
            reason = ""

            if not fresh:
                if not in_grace:
                    pid0 = pid or last_good.get("pid")
                    port0 = port or last_good.get("port")
                    if (pid0 and _pid_alive(pid0)) and (not port0 or answering(port0)):
                        # the app is running and answering: a heartbeat hiccup, not a crash
                        if not last_good.get("noted"):
                            _log("watchdog: heartbeat unreadable, but PrismLume is running and answering — leaving it alone")
                            last_good["noted"] = True
                    else:
                        need_restart = True
                        reason = "heartbeat missing" if age is None else f"heartbeat stale ({int(age)}s)"
            else:
                # HTTP health check — 3 consecutive failures = HTTP thread hung
                if port:
                    ok = False
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/ping", timeout=2) as r:
                            ok = r.status == 200
                    except Exception:
                        ok = False
                    if ok:
                        http_fail_streak = 0
                    else:
                        http_fail_streak += 1
                    if http_fail_streak >= 3 and not in_grace:
                        need_restart = True
                        reason = "HTTP /ping failed 3x"
                else:
                    http_fail_streak = 0

            # reset crash-loop counter once we've been healthy for > 5 minutes
            if fresh and recent_launches and (now - recent_launches[-1]) > 300:
                consecutive_rapid = 0
                gave_up = False

            if need_restart:
                if gave_up:
                    try:
                        _log(f"watchdog: still down ({reason}) but gave up after rapid crashes")
                    except Exception:
                        pass
                else:
                    # crash-loop guard: count rapid relaunches (within 90s of the previous)
                    if recent_launches and (now - recent_launches[-1]) < 90:
                        consecutive_rapid += 1
                    else:
                        consecutive_rapid = 1
                    if consecutive_rapid >= 5:
                        gave_up = True
                        try:
                            _log("watchdog: giving up after 5 rapid crashes — start PrismLume manually")
                        except Exception:
                            pass
                    else:
                        if pid and _pid_alive(pid):
                            _terminate_pid(pid)
                        try:
                            _log(f"watchdog: relaunching PrismLume ({reason})")
                        except Exception:
                            pass
                        _launch_main_app()
                        recent_launches.append(now)
                        if len(recent_launches) > 20:
                            recent_launches = recent_launches[-20:]
                        last_launch_at = now
                        http_fail_streak = 0
        except Exception:
            try:
                _log("watchdog: loop error " + traceback.format_exc().splitlines()[-1])
            except Exception:
                pass

        try:
            time.sleep(15)
        except Exception:
            time.sleep(15)


def _autostart_command():
    """Command line to register for Windows auto-start (always boots into --watchdog)."""
    if getattr(sys, "frozen", False):
        exe = os.path.abspath(sys.executable)
        return f'"{exe}" --watchdog'
    py = os.path.abspath(sys.executable)
    app_py = os.path.abspath(__file__)
    return f'"{py}" "{app_py}" --watchdog'


def _set_autostart(enable):
    """Toggle HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\\PrismLume. No-op off Windows."""
    if os.name != "nt":
        return {"autostart": bool(enable), "applied": False, "note": "autostart is Windows-only"}
    try:
        import winreg
    except Exception as e:
        return {"autostart": bool(enable), "applied": False, "note": f"winreg unavailable: {e}"}
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path, 0,
                                 winreg.KEY_SET_VALUE | winreg.KEY_CREATE_SUB_KEY)
    except Exception as e:
        return {"autostart": bool(enable), "applied": False, "note": f"open key failed: {e}"}
    try:
        if enable:
            cmd = _autostart_command()
            winreg.SetValueEx(key, "PrismLume", 0, winreg.REG_SZ, cmd)
            return {"autostart": True, "applied": True, "note": "registered under HKCU Run"}
        try:
            winreg.DeleteValue(key, "PrismLume")
        except (FileNotFoundError, OSError):
            pass
        return {"autostart": False, "applied": True, "note": "removed from HKCU Run"}
    except Exception as e:
        return {"autostart": bool(enable), "applied": False, "note": f"write failed: {e}"}
    finally:
        try:
            winreg.CloseKey(key)
        except Exception:
            pass


def _toggle_autostart(icon, item):
    global SETTINGS
    try:
        new_val = not bool(SETTINGS.get("autostart"))
        merged = dict(SETTINGS)
        merged["autostart"] = new_val
        SETTINGS = _v_settings(merged)
        _write_json(os.path.join(BASE_DIR, "settings.json"), SETTINGS)
        _set_autostart(SETTINGS.get("autostart", False))
        _log(f"autostart: {'on' if SETTINGS.get('autostart') else 'off'}")
    except Exception as e:
        _log(f"autostart toggle failed: {e}")


def _open_browser(url):
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def _serve(port):
    app.run(host="0.0.0.0", port=port, debug=False)


LOG_BUFFER = collections.deque(maxlen=400)
_log_lock = threading.Lock()


def _log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with _log_lock:
        LOG_BUFFER.append(line)
        try:
            p = os.path.join(BASE_DIR, "prismlume.log")
            if os.path.exists(p) and os.path.getsize(p) > 500_000:
                with open(p, "w") as f:  # reset when it grows large
                    f.write("")
            with open(p, "a") as f:
                f.write(line + "\n")
        except Exception:
            pass


@app.route("/api/logs")
def api_logs():
    with _log_lock:
        return jsonify(logs=list(LOG_BUFFER))


@app.route("/api/logs/clear", methods=["POST"])
def api_logs_clear():
    with _log_lock:
        LOG_BUFFER.clear()
        try:
            open(os.path.join(BASE_DIR, "prismlume.log"), "w").close()
        except Exception:
            pass
    return jsonify(cleared=True)


def _tray_now():
    """First line of the tray menu (and its tooltip): what the lights are doing right now."""
    def mmss(t):
        t = max(0, int(t))
        return f"{t // 60}:{t % 60:02d}"
    try:
        running = bool(_effect_thread and _effect_thread.is_alive() and not _effect_stop.is_set())
        if running and _effect_name == "sequence" and SEQ_NOW.get("seq"):
            return f"🎻 {SEQ_NOW['title']} · {mmss(time.time() - SEQ_NOW['start_at'])} / {mmss(SEQ_NOW['seq']['duration'])}"
        if running and _effect_name == "songsync":
            return f"🎶 {SONG.get('title') or 'Song from the phone'}"
        if PARTY_NOW.get("theme"):
            t = PARTY_NOW["theme"]
            name = "Christmas" if t == "christmas" else "Party" if t == "random" else t.title()
            return f"▶ {name} · {PARTY_NOW.get('effect') or ''}".rstrip(" ·")
        if running:
            return f"▶ {_effect_name}"
        if AUTOMATION.get("enabled") and _skip_active():
            return "🌙 Tonight's show is skipped"
        return "💤 Nothing playing"
    except Exception:
        return "PrismLume"


def _tray_next():
    """Second line: the next time the lights switch on or off by themselves."""
    try:
        ev = _next_events()
        if not ev:
            return ""
        e = ev[0]
        when = time.strftime("%I:%M %p", time.localtime(e["at"])).lstrip("0")
        if time.localtime(e["at"]).tm_yday != time.localtime().tm_yday:
            when = "tomorrow " + when
        return ("🌇 On " if e["kind"] == "on" else "🌙 Off ") + when + f"  ({e['label']})"
    except Exception:
        return ""


def _tray_stop():
    SONG.update(duration=0.0)
    _before_song["show"] = False
    _party_stop.set()
    _effect_stop.set()


def _tray_all(on):
    if not on:
        _tray_stop()
    elif _is_night() is False:
        _mark_manual("tray")
    for ip in LAN_MAP.values():
        lan_turn(ip, on)


def _tray_update():
    with app.test_request_context("/api/update/apply", method="POST"):
        api_update_apply()


def _open_path(path):
    try:
        os.startfile(path)                      # Windows: Explorer / the default text editor
    except Exception as e:
        _log(f"tray: couldn't open {path} ({e})")


def _run_tray(port):
    import pystray
    from PIL import Image
    ip = _res("icon.png")
    try:
        img = Image.open(ip).convert("RGBA")
    except Exception:
        img = Image.new("RGBA", (64, 64), (107, 140, 255, 255))
    M = pystray.MenuItem

    def act(fn, label):
        def run(icon, item):
            try:
                fn()
                _log(f"tray: {label}")
            except Exception as e:
                _log(f"tray: {label} failed ({e})")
            icon.update_menu()
        return run

    icon = pystray.Icon(
        "PrismLume",
        img,
        "PrismLume",
        menu=pystray.Menu(
            M(lambda item: _tray_now(), None, enabled=False),
            M(lambda item: _tray_next(), None, enabled=False, visible=lambda item: bool(_tray_next())),
            pystray.Menu.SEPARATOR,
            M("🎄 Start Christmas", act(lambda: (_effect_stop.set(), _start_party("christmas")), "start Christmas"),
              visible=lambda item: "christmas" in PARTY_THEMES),
            M(lambda item: f"▶ Resume {_last_show_label() or 'last show'}", act(_resume_last, "resume"),
              visible=lambda item: not (_anything_playing() or _show_running()) and bool(_last_show_label())),
            M("⏹ Stop show", act(_tray_stop, "stop"), visible=lambda item: _anything_playing() or _show_running()),
            M("💡 All lights on", act(lambda: _tray_all(True), "all on")),
            M("⚫ All lights off", act(lambda: _tray_all(False), "all off")),
            M("🌙 Skip tonight's show", act(lambda: _set_skip_tonight(not _skip_active()), "skip tonight"),
              checked=lambda item: _skip_active(), visible=lambda item: bool(AUTOMATION.get("enabled"))),
            pystray.Menu.SEPARATOR,
            M("Open PrismLume", lambda icon, item: _open_browser(f"http://localhost:{port}/layout"), default=True),
            M("🎼 Show Studio", lambda icon, item: _open_browser(f"http://localhost:{port}/studio")),
            M(lambda item: f"⬆ Update to {_bg.get('update_ver')}", act(_tray_update, "update"),
              visible=lambda item: _can_self_update() and _parse_ver(_bg.get("update_ver") or "") > _parse_ver(VERSION)),
            pystray.Menu.SEPARATOR,
            M("📂 Open PrismLume folder", lambda icon, item: _open_path(BASE_DIR)),
            M("📜 Open log", lambda icon, item: _open_path(os.path.join(BASE_DIR, "prismlume.log"))),
            M("Start with Windows", _toggle_autostart, checked=lambda item: bool(SETTINGS.get("autostart"))),
            M(f"Quit  (v{VERSION})", lambda icon, item: (icon.stop(), _quit_on_purpose())),
        ),
    )

    def refresh():
        # keep "what's playing" (menu and hover tooltip) current
        while True:
            time.sleep(3)
            try:
                icon.title = ("PrismLume — " + _tray_now())[:120]
                icon.update_menu()
            except Exception:
                pass
    threading.Thread(target=refresh, daemon=True).start()
    icon.run()


def _cli_scan():
    """`python app.py --scan` (or PrismLume.exe --scan): list Govee bulbs with LAN Control on."""
    found = _lan_scan()
    if _last_scan_error:
        print("Scan problem:", _last_scan_error)
    if not found:
        print("No bulbs found. Turn on LAN Control for each bulb in the Govee app, and make sure "
              "this computer is on the same Wi-Fi (UDP port 4002 must be allowed in).")
    for dev, ip in sorted(found.items(), key=lambda kv: kv[1]):
        print(f"{ip:15s}  {dev}  {NAMES.get(dev, '')}")
    return 0 if found else 1


if __name__ == "__main__" and "--scan" in sys.argv:
    sys.exit(_cli_scan())

if __name__ == "__main__" and "--watchdog" in sys.argv:
    sys.exit(_watchdog_main())

if __name__ == "__main__":
    try:
        for _w in _STARTUP_WARNINGS:
            _log("warning: " + _w)
        # one PrismLume at a time: a second copy would run its own show on the same bulbs
        if not _claim_single_instance():
            _log("another PrismLume is already running — not starting a second copy")
            try:
                with open(_heartbeat_path(), encoding="utf-8") as _f:
                    _other = json.load(_f).get("port")
            except Exception:
                _other = SETTINGS.get("port")
            if _other and not os.environ.get("PRISMLUME_NO_BROWSER"):
                _open_browser(f"http://localhost:{_other}/layout")
            sys.exit(0)
        # port: PORT environment variable > ⚙️ Settings > first free port from 8813
        _port = int(os.environ.get("PORT", "0") or "0")
        if _port <= 0 and SETTINGS.get("port"):
            if _port_free(SETTINGS["port"]):
                _port = SETTINGS["port"]
            else:
                PORT_NOTE = f"Port {SETTINGS['port']} from Settings was busy, so PrismLume used another one."
                _log("warning: " + PORT_NOTE)
        if _port <= 0:
            _port = _find_free_port()
        RUNNING_PORT = _port
        _log(f"starting on port {_port}")
        # keep the HKCU Run key in sync with the saved autostart setting (self-healing)
        try:
            _as = _set_autostart(SETTINGS.get("autostart", False))
            if _as.get("applied") or SETTINGS.get("autostart"):
                _log(f"autostart: {_as.get('note', '')}")
        except Exception as _e:
            _log(f"autostart sync failed: {_e}")
        _write_heartbeat()   # first beat before anything can wedge
        threading.Thread(target=_heartbeat_loop, daemon=True).start()
        threading.Thread(target=_scheduler_loop, daemon=True).start()
        threading.Thread(target=_rediscover_loop, daemon=True).start()
        _ensure_online_thread()   # notices bulbs that are plugged back in (see _on_bulb_back)
        threading.Thread(target=_serve, args=(_port,), daemon=True).start()
        # make sure a watchdog is running (its own lock stops duplicates)
        try:
            _spawn_watchdog()
        except Exception as _e:
            _log(f"watchdog spawn failed: {_e}")
        # PRISMLUME_NO_BROWSER=1 / PRISMLUME_NO_TRAY=1: for servers, or starting it in the background
        if not os.environ.get("PRISMLUME_NO_BROWSER"):
            threading.Timer(1.5, lambda: _open_browser(f"http://localhost:{_port}/layout")).start()
        try:
            if os.environ.get("PRISMLUME_NO_TRAY"):
                raise RuntimeError("disabled by PRISMLUME_NO_TRAY")
            _run_tray(_port)
        except Exception as e:
            _log(f"tray unavailable ({e}) — staying alive in background")
            while True:
                time.sleep(3600)
    except Exception:
        _log("FATAL: " + traceback.format_exc())

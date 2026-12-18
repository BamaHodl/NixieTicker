#!/usr/bin/env python3
"""
Nixie config portal — always available on LAN, hotspot only as fallback.
"""

import os
import sys
import subprocess
import threading
import time
from pathlib import Path
from flask import Flask, request, render_template_string, Response, redirect
from functools import wraps
from werkzeug.serving import WSGIRequestHandler
import logging
import urllib.request
import shutil
import zipfile

import RPi.GPIO as GPIO


RESET_BUTTON_OUT = 17   # driven pin
RESET_BUTTON_IN  = 10   # sensed pin
LONG_PRESS_SEC = 3.0

LINK_FILE="/etc/nixie-release-link"

script_dir = Path(__file__).resolve().parent
sys.path.insert(0, script_dir)

from lower_tubes import lower_tubes

has_lower=(lower_tubes['configs'] != [])


BASE_PATH="/home/nixie"
CONFIG_PATH = Path(BASE_PATH+"/config.txt")
WIFI_CONFIG_PATH = Path(BASE_PATH+"/wifi_config.txt")
SCRIPT_DIR = Path(__file__).parent.resolve()
LOG_DIR=SCRIPT_DIR

DEFAULTS = {
    "on_time" : "06:00",
    "off_time" : "18:00",
    "timezone" : "America/Chicago",
    "function1_upper" : "btc",
    "function1_lower" : "ethbtc",
    "function2_upper" : "mempool_info",
    "function2_lower" : "blockheight",
    "function3_upper" : "halving_pct",
    "function3_lower" : "halving_date",
    "function4_upper" : "time",
    "function4_lower" : "date",
    "stock_ticker"    : "MSTR",
    "finnhub_key"     : "",
    "update_frequency_milliseconds" : "400",
    "display_commas" : "1",
}

upper_functions = [
    "btc",
    "mempool_info",
    "halving_pct",
    "halving_date",
    "time",
    "date",
    "stock_price",
    "blank",
]
lower_functions = [
    "btc",
    "ethbtc",
    "blockheight",
    "halving_date",
    "time",
    "date",
    "stock_price",
    "blank",
]

#AP_SSID = "NixieSetup"
#AP_PASSWORD = None          # or a string ≥ 8 chars
PORT = 80
HOSTNAME = "nixietest"          # will be reachable as nixie.local
BASIC_USER = None           # set to a username to enable basic auth
BASIC_PASS = None           # set to a password to enable basic auth

app = Flask(__name__)
config = {}
wifi_config = {}

CAPTIVE_PATHS = [
    "/generate_204",
    "/gen_204",
    "/hotspot-detect.html",
    "/library/test/success.html",
    "/connecttest.txt",
    "/ncsi.txt",
    "/success.txt",
    "/canonical.html",
]

#try:
    #from zoneinfo import available_timezones
    #TIMEZONES = sorted(available_timezones())
#except ImportError:
    # Fallback if zoneinfo isn't available
TIMEZONES = [
    "UTC", "America/New_York", "America/Chicago", "America/Denver",
    "America/Los_Angeles", "Europe/London", "Europe/Paris", "Asia/Tokyo"
]

def get_mode():
    return "Hotspot" if "10.42." in get_ip() or "192.168.4." in get_ip() else "LAN"

def load_config():
    global config
    config = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            config[k.strip()] = v.strip()
    for key in DEFAULTS:
        if key not in config:
            config[key] = DEFAULTS[key]
    return config

def load_wifi_config():
    global wifi_config
    wifi_config = {}
    if WIFI_CONFIG_PATH.exists():
        for line in WIFI_CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            wifi_config[k.strip()] = v.strip()
    return wifi_config


def save_config():
    
    lines = [f"{k}={v}" for k, v in sorted(config.items())]
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text("\n".join(lines) + "\n")
    os.chmod(CONFIG_PATH, 0o644)


    lines = [f"{k}={v}" for k, v in sorted(wifi_config.items())]
    WIFI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    WIFI_CONFIG_PATH.write_text("\n".join(lines) + "\n")
    os.chmod(WIFI_CONFIG_PATH, 0o644)

def run(cmd, check=False):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60)

def has_wifi_credentials():
    load_wifi_config()
    return bool(wifi_config.get("wifi_ssid"))

def is_connected():
    result = run("nmcli -t -f STATE general")
    return "connected" in result.stdout.lower()

def start_hotspot():
    print("Starting hotspot fallback...")
    run(f"{SCRIPT_DIR}/stop_ticker.sh")
    run(f"{SCRIPT_DIR}/start_captive.sh >> {LOG_DIR}/hotspot.log 2>&1")
    #run("nmcli connection down Hotspot 2>/dev/null || true")
    #run("nmcli connection delete Hotspot 2>/dev/null || true")
    #cmd = f'nmcli device wifi hotspot ifname wlan0 ssid "{AP_SSID}"'
    #if AP_PASSWORD:
        #cmd += f' password "{AP_PASSWORD}"'
    #run(cmd)
    #run("nmcli connection modify Hotspot remove wifi-sec remove 802-1x")
    #run("nmcli connection up Hotspot")

def stop_hotspot():
    run(f"{SCRIPT_DIR}/stop_captive.sh >> {LOG_DIR}/hotspot.log 2>&1")
    #run("nmcli connection down Hotspot 2>/dev/null || true")
    #run("nmcli connection delete Hotspot 2>/dev/null || true")

def try_connect_wifi():
    load_wifi_config()
    ssid = wifi_config.get("wifi_ssid")
    password = wifi_config.get("wifi_password", "")
    if not ssid:
        return False
    cmd = f'nmcli device wifi connect "{ssid}"'
    if password:
        cmd += f' password "{password}"'
    result = run(cmd)
    return result.returncode == 0

def scan_networks():
    result = run("nmcli -t -f SSID,SIGNAL,SECURITY device wifi list")
    networks = []
    seen = set()
    for line in result.stdout.splitlines():
        if not line or ":" not in line:
            continue
        parts = line.split(":")
        ssid = parts[0].strip()
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        networks.append({
            "ssid": ssid,
            "signal": parts[1] if len(parts) > 1 else "",
            "security": parts[2] if len(parts) > 2 else ""
        })
    return networks

def check_auth(username, password):
    return username == BASIC_USER and password == BASIC_PASS

def authenticate():
    return Response(
        "Authentication required", 401,
        {"WWW-Authenticate": 'Basic realm="Nixie Setup"'}
    )

def requires_auth(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if BASIC_USER is None:
            return f(*args, **kwargs)
        auth = request.authorization
        if not auth or not check_auth(auth.username, auth.password):
            return authenticate()
        return f(*args, **kwargs)
    return decorated

HTML = """
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Nixie Setup</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 520px; margin: 20px auto; padding: 12px; background: #111; color: #eee; }
h1 { color: #f90; }
label { display: block; margin-top: 12px; font-weight: 600; }
input, select { width: 100%; padding: 10px; margin-top: 4px; box-sizing: border-box; background: #222; color: #eee; border: 1px solid #555; border-radius: 4px; }
input, select, textarea { font-size: 16px;          /* prevents iOS zoom */ }
button { margin-top: 16px; padding: 12px; background: #f90; color: #000; border: none; border-radius: 4px; font-size: 1.05em; width: 100%; }
.msg { padding: 10px; margin: 10px 0; border-radius: 4px; }
.error { background: #522; }
.success { background: #252; }
.networks { list-style: none; padding: 0; }
.networks li { padding: 8px; background: #222; margin: 4px 0; border-radius: 4px; cursor: pointer; }
.networks li:hover { background: #333; }
.status { font-size: 0.9em; color: #aaa; margin-bottom: 16px; }
button.danger {
  background: #c33;
  color: #fff;
}
button.danger:hover {
  background: #a22;
}
</style>
</head>
<body>
<h1>Nixie Display</h1>
<div class="status">
  Mode: {{ mode }}<br>
  IP: {{ ip }}<br>
  Config: {{ config_path }}
</div>
{% if error %}<div class="msg error">{{ error }}</div>{% endif %}
{% if success %}<div class="msg success">{{ success }}</div>{% endif %}

<form method="POST" action="/save">
  {% if mode == 'Hotspot' %}
  <h2>WiFi</h2>
  <ul class="networks">
    {% for n in networks %}
    <li onclick="document.getElementById('ssid').value='{{ n.ssid }}'">
      {{ n.ssid }} ({{ n.signal }}% {{ n.security }})
    </li>
    {% endfor %}
  </ul>
  <label>SSID</label>
  <input type="text" id="ssid" name="wifi_ssid" value="{{ wifi_config.get('wifi_ssid','') }}" required>
  <label>Password</label>
  <input type="password" name="wifi_password" value="{{ wifi_config.get('wifi_password','') }}">
  {% endif %}

  <h2>Other Settings</h2>
    {% for k, v in config.items() %}
      {% if k not in ['wifi_ssid', 'wifi_password'] and (not (k.endswith('_lower') and not has_lower)) %}
      <label>{{ k }}</label>
      {% if k == 'timezone' %}
        <select name="cfg_{{ k }}">
          {% for tz in timezones %}
            <option value="{{ tz }}" {% if tz == v %}selected{% endif %}>{{ tz }}</option>
          {% endfor %}
        </select>
      {% elif k in ['function1_upper', 'function2_upper', 'function3_upper', 'function4_upper'] %}
        <select name="cfg_{{ k }}">
          {% for function in upper_functions %}
            <option value="{{ function }}" {% if function == v %}selected{% endif %}>{{ function }}</option>
          {% endfor %}
        </select>
      {% elif k in ['function1_lower', 'function2_lower', 'function3_lower', 'function4_lower'] %}
        <select name="cfg_{{ k }}">
          {% for function in lower_functions %}
            <option value="{{ function }}" {% if function == v %}selected{% endif %}>{{ function }}</option>
          {% endfor %}
        </select>
      {% elif k == 'on_time' %}
        <input type="time" name="cfg_{{ k }}" value="{{ v }}" step="60">
      {% elif k == 'off_time' %}
        <input type="time" name="cfg_{{ k }}" value="{{ v }}" step="60">
      {% elif k == 'update_frequency_milliseconds' %}
        <input type="range" name="cfg_{{ k }}" value="{{ v }}" min="100" max="5000" step="100"
           oninput="this.nextElementSibling.value = this.value">
           <output>{{ v }}</output> ms
      {% elif k == 'display_commas' %}
        <input type="checkbox" name="cfg_{{ k }}" value="yes"
          {% if v|lower in ['yes', 'true', '1', 'on'] %}checked{% endif %}>
      {% else %}
        <input type="text" name="cfg_{{ k }}" value="{{ v }}">
      {% endif %}
      {% endif %}
    {% endfor %}

  <button type="submit">Save</button>
</form>
<h2>System</h2>
<form method="POST" action="/upgrade" style="display:inline;">
    <button type="submit" onclick="return confirm('Upgrade scripts from the github repo?');">Upgrade</button>
</form>
<form method="POST" action="/reboot" style="display:inline;">
    <button type="submit" class="danger" onclick="return confirm('Reboot the device?');">Reboot</button>
</form>
<form method="POST" action="/shutdown" style="display:inline;">
    <button type="submit" class="danger" onclick="return confirm('Shut down the device?');">Shutdown</button>
</form>
<form method="POST" action="/factory_reset" style="display:inline;">
    <button type="submit" class="danger" onclick="return confirm('Factory reset? This clears WiFi and restarts the hotspot.');">Factory Reset</button>
</form>

<script>
  // Stop mobile browsers from auto-focusing the first field
  window.addEventListener("load", function () {
    if (document.activeElement && document.activeElement.blur) {
      document.activeElement.blur();
    }
  });
</script>
</body>
</html>
"""

  #<form method="POST" action="/upgrade" style="display:inline;">
    #<button type="submit" onclick="return confirm('Update scripts from github repo?');">Upgrade</button>
  #</form>
        #<input type="number" name="cfg_{{ k }}" value="{{ v }}" min="100" step="100">
def get_ip():
    result = run("hostname -I")
    ips = result.stdout.strip().split()
    return ips[0] if ips else "unknown"

@app.route("/")
@requires_auth
def index():
    load_config()
    load_wifi_config()
    mode = get_mode()
    networks = []
    if mode == "Hotspot":
        networks = scan_networks()
    return render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=networks,
        config_path=str(CONFIG_PATH), error=None, success=None,
        mode=mode, ip=get_ip(), timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
    )

@app.route("/save", methods=["POST"])
@requires_auth
def save():
    global config
    global wifi_config
    load_config()
    load_wifi_config()
    error = success = None

    ssid = request.form.get("wifi_ssid", "").strip()
    password = request.form.get("wifi_password", "").strip()

    wifi_changed=False

    if ssid:

        try:
            if(ssid != wifi_config["wifi_ssid"] or password != wifi_config["wifi_password"]):
                wifi_changed = True
        except KeyError:
            #config key didn't exist for wifi
            wifi_changed = True

        wifi_config["wifi_ssid"] = ssid
        wifi_config["wifi_password"] = password

    config["display_commas"] = "yes" if "cfg_display_commas" in request.form else "no"
    for key in list(request.form.keys()):
        if key.startswith("cfg_"):
            config[key[4:]] = request.form.get(key, "").strip()

    result = run("timedatectl show --property=Timezone --value")
    current_tz = result.stdout.strip()

    timezone = request.form.get("cfg_timezone", "").strip()
    if(timezone and timezone != current_tz):
        print(f"Changing tz from {current_tz} to {timezone}")
        run(f'timedatectl set-timezone "{timezone}"')


    save_config()

    if wifi_changed:
        success = (
                "Settings saved."
                "The device will now join " + ssid + ". "
                "This hotspot will disconnect in a moment."
                "Afterward you can reach it on your normal network at "
                f"http://{HOSTNAME}.local "
                "If connection to the wifi fails you'll need to go "
                "through this hotspot setup again"
                )
    else:
        success = "Settings saved."


    ip = get_ip()
    mode = get_mode()
    networks = []
    if mode == "Hotspot":
        networks = scan_networks()
    response = render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=networks,
        config_path=str(CONFIG_PATH), error=None, success=success,
        mode=mode, ip=ip, timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
        )


    if wifi_changed:
        def do_connect():
            time.sleep(1)
            stop_hotspot()
            time.sleep(5)
            ok = try_connect_wifi()
            if not ok:
            # If we were in hotspot mode, drop it after a short delay
                del wifi_config["wifi_ssid"]
                del wifi_config["wifi_password"]
                save_config()
                start_hotspot()
            else:
                ip = get_ip()
                run(f"{SCRIPT_DIR}/restart_ticker.sh --ip {ip}")

        threading.Thread(target=do_connect, daemon=True).start()

    if mode != "Hotspot":
        run(f"{SCRIPT_DIR}/restart_ticker.sh")

    return response

def unzip_release(zip_path):
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(SCRIPT_DIR)

@app.route("/upgrade", methods=["POST"])
@requires_auth
def upgrade():
    with open(LINK_FILE) as f:
        url = f.read().strip()

    filename = url.split('/')[-1] or "config"
    dest = os.path.join(SCRIPT_DIR, filename)

    with urllib.request.urlopen(url) as resp, open(dest, 'wb') as f:
        shutil.copyfileobj(resp, f)
    unzip_release(dest)
    success = "Upgrading from github now"
    response = render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=[],
        config_path=str(CONFIG_PATH), error=None, success=success,
        mode=get_mode(), ip=get_ip(), timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
        )
    def do_upgrade():
        run(f"{SCRIPT_DIR}/stop_ticker.sh")
        time.sleep(5)
        run("systemctl restart nixie-setup.service")
    threading.Thread(target=do_upgrade, daemon=True).start()
    return response


@app.route("/reboot", methods=["POST"])
@requires_auth
def reboot():
    success = "Rebooting now, this can take a couple of minutes..."
    response = render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=[],
        config_path=str(CONFIG_PATH), error=None, success=success,
        mode=get_mode(), ip=get_ip(), timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
        )
    time.sleep(0.1) # allow time for response to be sent
    run(f"{SCRIPT_DIR}/stop_ticker.sh")
    run(f"{SCRIPT_DIR}/reboot.sh")
    return response

@app.route("/shutdown", methods=["POST"])
@requires_auth
def shutdown():
    success = "Shutting down now, wait 1 minute and you'll need to cycle power (unplug and re-plug) to use again."
    response = render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=[],
        config_path=str(CONFIG_PATH), error=None, success=success,
        mode=get_mode(), ip=get_ip(), timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
        )
    time.sleep(0.1) # allow time for response to be sent
    run(f"{SCRIPT_DIR}/stop_ticker.sh")
    run(f"{SCRIPT_DIR}/shutdown.sh")
    return response

@app.route("/factory_reset", methods=["POST"])
@requires_auth
def factory_reset():
    global wifi_config
    success = "Resetting wifi and rebooting.  You'll need to go through initial wifi setup again."
    response = render_template_string(
        HTML, config=config, wifi_config=wifi_config, networks=[],
        config_path=str(CONFIG_PATH), error=None, success=success,
        mode=get_mode(), ip=get_ip(), timezones=TIMEZONES,
        upper_functions=upper_functions, lower_functions=lower_functions, has_lower=has_lower
        )
    wifi_config={}
    save_config()
    time.sleep(0.1) # allow time for response to be sent
    run(f"{SCRIPT_DIR}/stop_ticker.sh")
    run(f"{SCRIPT_DIR}/reboot.sh")
    return 

def captive_redirect():
    return redirect("/")

@app.route("/<path:path>")
def catch_all(path):
    return redirect("/")

for p in CAPTIVE_PATHS:
    app.add_url_rule(
        p,
        endpoint=f"captive_{p.strip('/').replace('/', '_')}",
        view_func=captive_redirect,
        methods=["GET", "HEAD"]
    )
#@app.route("/<path:path>")
#def catch_all(path):
    #if f"/{path}" in CAPTIVE_PATHS or request.host.endswith(".local") or True:
        #return redirect("/")
    #return redirect("/")
#
## Explicit ones (some phones are picky)
#for p in CAPTIVE_PATHS:
    #app.add_url_rule(p, view_func=lambda: redirect("/"), methods=["GET"])


def network_monitor():
    """Background thread: ensure we're on LAN when possible."""
    while True:
        time.sleep(15)
        if has_wifi_credentials() and not is_connected():
            print("WiFi credentials exist but not connected — trying...")
            if try_connect_wifi():
                stop_hotspot()
        #elif not has_wifi_credentials() and not is_connected():
            #start_hotspot()

def button_watcher():
    GPIO.setmode(GPIO.BCM)
    GPIO.setup(RESET_BUTTON_OUT, GPIO.OUT)
    GPIO.setup(RESET_BUTTON_IN, GPIO.IN, pull_up_down=GPIO.PUD_DOWN)
    GPIO.output(RESET_BUTTON_OUT, GPIO.HIGH)   # idle high; button pulls IN high when pressed

    press_start = None
    while True:
        if GPIO.input(RESET_BUTTON_IN) == GPIO.HIGH:   # button closed
            if press_start is None:
                press_start = time.time()
            elif time.time() - press_start >= LONG_PRESS_SEC:
                print("Long press — factory reset")
                load_wifi_config()
                wifi_config.pop("wifi_ssid", None)
                wifi_config.pop("wifi_password", None)
                save_config()
                run("systemctl restart nixie-setup.service")
                time.sleep(2)
                press_start = None
        else:
            press_start = None
        time.sleep(0.05)


def main():
    # Set hostname for mDNS
    #run(f"hostnamectl set-hostname {HOSTNAME}")

    # Start network monitor in background
    #threading.Thread(target=network_monitor, daemon=True).start()

    # Initial state
    if not has_wifi_credentials():# or not is_connected():
        start_hotspot()
    else:
        print(f"calling {SCRIPT_DIR}/start_ticker.sh...")
        run(f"{SCRIPT_DIR}/start_ticker.sh")
        print(f"done calling start script")

    print(f"Config portal available on http://{HOSTNAME}.local:{PORT} and http://{get_ip()}:{PORT}")
    log = logging.getLogger('werkzeug')
    log.setLevel(logging.ERROR)

    threading.Thread(target=button_watcher, daemon=True).start()

    app.run(host="0.0.0.0", port=PORT, debug=False)
    GPIO.cleanup()

if __name__ == "__main__":
    main()

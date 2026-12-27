#!/usr/bin/python3
"""
Nixie ticker - modular version.

Feeds live in separate modules (bitstamp.py, finnhub.py, mempool.py).
Shared state lives in state.py.
"""

LIVE = True
DEBUG = False

import argparse
import datetime
import math
import signal
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import schedule

if LIVE:
    import RPi.GPIO as GPIO
    import smbus2
    from gpiozero import RotaryEncoder, Button

# Local modules
script_dir = Path(__file__).resolve().parent
sys.path.insert(0, str(script_dir))

from state import AppState, log
from bitstamp import BitstampThread
from finnhub import FinnhubThread
from mempool import MempoolThread

from lower_tubes import lower_tubes
from upper_tubes import upper_tubes
from pin_maps import pin_maps, nixiePower_pin, function_buttons, other_pins

# ---------------------------------------------------------------------------
# Paths & config
# ---------------------------------------------------------------------------
BASE_PATH = "/home/nixie/"
CONFIG_PATH = Path(BASE_PATH + "config.txt")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SATS_PER_BTC = 100_000_000
DEBOUNCE_TIME_MS = 1
CATHODE_PROTECT_MINUTES = 3
CATHODE_PROTECT_DURATION = 1

HAS_UPPER = upper_tubes is not None and upper_tubes.get("digits", 0) > 0

# Global state instance
state = AppState()

# ---------------------------------------------------------------------------
# Tube helpers (digit usage, bus write)
# ---------------------------------------------------------------------------
def _time_float():
    return time.time_ns() / 1e9

def init_tube_history():
    now = _time_float()
    for tubes in (upper_tubes, lower_tubes):
        if not tubes or not tubes.get("configs"):
            continue
        tubes["previousValues"] = []
        tubes["digit_usage"] = []
        for tube in tubes["configs"]:
            prev = 0xF if tube.get("isNumber") else 0
            tubes["previousValues"].append({"value": prev, "time": now})
        for _ in range(tubes["digits"]):
            tubes["digit_usage"].append([0.0] * 10)

def update_digit_usage():
    """Accumulate time spent on each digit. Fixed previousValue bug."""
    now = _time_float()
    for tubes in (upper_tubes, lower_tubes):
        if not tubes or not tubes.get("previousValues"):
            continue
        for i, prev in enumerate(tubes["previousValues"]):
            if (i < len(tubes["configs"]) and
                tubes["configs"][i].get("isNumber") and
                prev["value"] != 0xF):
                elapsed = now - prev["time"]
                tubes["digit_usage"][i][prev["value"]] += elapsed
                prev["time"] = now

def reset_digit_usage():
    for tubes in (upper_tubes, lower_tubes):
        if not tubes or not tubes.get("digit_usage"):
            continue
        for usage in tubes["digit_usage"]:
            for j in range(10):
                usage[j] = 0.0

def sendbus(outputs, tubes, refresh=False):
    """Write a set of digit values to the I2C expanders."""
    if not tubes or not tubes.get("previousValues"):
        return False

    changed = False
    now = _time_float()
    for i, out in enumerate(outputs):
        if i >= len(tubes["previousValues"]):
            break
        prev = tubes["previousValues"][i]
        if out["value"] != prev["value"]:
            if (out.get("isNumber") and prev["value"] != 0xF):
                elapsed = now - prev["time"]
                tubes["digit_usage"][i][prev["value"]] += elapsed
            prev["value"] = out["value"]
            prev["time"] = now
            changed = True
        if out["value"] != 0xF and i < len(tubes["configs"]):
            tubes["configs"][i]["usedToday"] = True
            tubes["configs"][i]["usedSinceProtect"] = True

    if not changed and not refresh:
        return False

    groups = defaultdict(list)
    for item in outputs:
        groups[(item["device"], item["address"])].append(item)

    for (device, address), items in groups.items():
        combined = 0
        for item in items:
            combined |= item["value"] << item["shift"]
        if LIVE:
            try:
                bus.write_byte_data(device, address, combined)
                time.sleep(0.01)
            except OSError:
                log("OSError writing to bus")
            except Exception:
                log("Other error writing to bus")
        else:
            print(f"Would write {hex(device)} {hex(address)} {hex(combined)}")

    if not LIVE:
        chars = []
        for out in outputs[: tubes["digits"]]:
            chars.append(" " if out["value"] == 0xF else chr(out["value"] + ord("0")))
        which = "upper" if tubes is upper_tubes else "lower"
        print(f"Just printed [{''.join(chars)}] to {which}")

    return True

# ---------------------------------------------------------------------------
# Volume / power helpers
# ---------------------------------------------------------------------------
def volume_bits():
    vol = state.volume
    return {"volume0": 0, "volume1": 0x2, "volume2": 0x1, "volume3": 0x3}.get(vol, 0)

def reset_volume_pins():
    if not LIVE or not other_pins.get("volume_output"):
        return
    sel = other_pins["volume_output"].get("volume0")
    for pin in sel.get("off", []) + sel.get("on", []):
        GPIO.output(pin, GPIO.LOW)

def setup_volume_pins():
    if not LIVE or not other_pins.get("volume_output"):
        return
    sel = other_pins["volume_output"].get("volume0")
    if not sel:
        return
    for pin in sel.get("off", []) + sel.get("on", []):
        GPIO.setup(pin, GPIO.OUT)
        GPIO.output(pin, GPIO.LOW)

def output_volume_pins():
    if not LIVE or not other_pins.get("volume_output"):
        return
    vol = state.volume
    sel = other_pins["volume_output"].get(vol)
    if not sel:
        log(f"ERROR: bad volume {vol}")
        return
    for pin in sel.get("off", []):
        GPIO.output(pin, GPIO.LOW)
    for pin in sel.get("on", []):
        GPIO.output(pin, GPIO.HIGH)

def output_on_pins():
    if LIVE:
        GPIO.output(nixiePower_pin, GPIO.HIGH)
    output_volume_pins()

def initial_nixie_setup():
    if LIVE:
        GPIO.output(nixiePower_pin, GPIO.LOW)
        # blank all expanders
        for _ in range(20):
            try:
                for tubes in (upper_tubes, lower_tubes):
                    if not tubes or not tubes.get("left_device"):
                        continue
                    for dev in (tubes["left_device"], tubes["right_device"]):
                        bus.write_byte_data(dev, 0x00, 0x00)
                        bus.write_byte_data(dev, 0x01, 0x00)
                break
            except Exception:
                log("Error during initial nixie setup, retrying...")
                time.sleep(5)
        else:
            raise RuntimeError("Unable to initialize I2C devices")
    # blank via software path too
    for tubes in (upper_tubes, lower_tubes):
        if not tubes or not tubes.get("configs"):
            continue
        outs = [dict(c) for c in tubes["configs"]]
        for o in outs:
            o["value"] = 0xF if o.get("isNumber") else 0x0
        sendbus(outs, tubes, refresh=True)

    reset_volume_pins()

# ---------------------------------------------------------------------------
# Printing helpers
# ---------------------------------------------------------------------------
def print_blank(tubes, refresh=False):
    if not tubes or not tubes.get("configs"):
        return False
    outs = [dict(c) for c in tubes["configs"]]
    for o in outs:
        o["value"] = 0xF if o.get("isNumber") else 0x0
    return sendbus(outs, tubes, refresh)

def print_number(tubes, toprint, desired_decimals, refresh=False):
    if not tubes or not tubes.get("configs"):
        return False
    outs = [dict(c) for c in tubes["configs"]]
    abs_num = abs(toprint)
    int_digits = 1 if abs_num < 1 else math.floor(math.log10(abs_num)) + 1

    int_num = abs_num
    min_print = 0
    dot_bitmap = 0
    dots = tubes.get("dots")
    if dots:
        for dc in dots:
            loc = dc["location"]
            if loc <= desired_decimals and int_digits + loc <= tubes["digits"]:
                mult = 10 ** int(loc)
                int_num = int(round(abs_num * mult))
                min_print = loc + 1
                dot_bitmap = 1 << dc["shift"]
                break
    else:
        mult = 10 ** int(desired_decimals)
        min_print = desired_decimals + 1
        int_num = int(round(abs_num * mult))

    # commas
    if abs_num > 0 and desired_decimals == 0 and tubes.get("commas") and display_commas:
        for cc in tubes["commas"]:
            if math.floor(math.log10(abs_num)) >= cc["location"]:
                dot_bitmap |= 1 << cc["shift"]

    i = tubes["digits"]
    printed = 0
    while int_num > 0 and i > 0:
        outs[i - 1]["value"] = int(int_num % 10)
        int_num //= 10
        i -= 1
        printed += 1
    while i > 0:
        val = 0xF
        if desired_decimals > 0 and i > tubes["digits"] - min_print:
            val = 0
            printed += 1
        outs[i - 1]["value"] = val
        i -= 1

    if tubes.get("volume_index") is not None:
        outs[tubes["volume_index"]]["value"] = volume_bits()
    if tubes.get("dot_index") is not None:
        outs[tubes["dot_index"]]["value"] = dot_bitmap

    return sendbus(outs, tubes, refresh)

def print_date(tubes, dt, refresh=False):
    if not tubes or not tubes.get("configs"):
        return False
    outs = [dict(c) for c in tubes["configs"]]
    dt = dt.replace(microsecond=0)
    dot_bitmap = 0

    if tubes.get("dots") is None and tubes["digits"] == 8:  # IN-18 special
        outs[0]["value"] = dt.month // 10
        outs[1]["value"] = dt.month % 10
        outs[2]["value"] = 0xF
        outs[3]["value"] = dt.day // 10
        outs[4]["value"] = dt.day % 10
        outs[5]["value"] = 0xF
        outs[6]["value"] = (dt.year % 100) // 10
        outs[7]["value"] = dt.year % 10
    else:
        start = tubes["digits"] - 6
        for j in range(start):
            outs[j]["value"] = 0xF
        outs[start + 0]["value"] = dt.month // 10
        outs[start + 1]["value"] = dt.month % 10
        outs[start + 2]["value"] = dt.day // 10
        outs[start + 3]["value"] = dt.day % 10
        outs[start + 4]["value"] = (dt.year % 100) // 10
        outs[start + 5]["value"] = dt.year % 10
        # dots
        for key in ("upper_dots", "dots"):
            dots = tubes.get(key)
            if dots:
                for dc in dots:
                    if dc["location"] in (2, 4):
                        dot_bitmap |= 1 << dc["shift"]

    if tubes.get("volume_index") is not None:
        outs[tubes["volume_index"]]["value"] = volume_bits()
    if tubes.get("dot_index") is not None:
        outs[tubes["dot_index"]]["value"] = dot_bitmap
    return sendbus(outs, tubes, refresh)

def print_time(tubes, refresh=False):
    if not tubes or not tubes.get("configs"):
        return False
    now = datetime.datetime.now()
    outs = [dict(c) for c in tubes["configs"]]
    tone = state.tone
    dot_bitmap = 0

    if tubes.get("dots") is None and tubes["digits"] == 8:
        outs[0]["value"] = now.hour // 10
        outs[1]["value"] = now.hour % 10
        outs[2]["value"] = 0xF
        outs[3]["value"] = now.minute // 10
        outs[4]["value"] = now.minute % 10
        outs[5]["value"] = 0xF
        outs[6]["value"] = now.second // 10
        outs[7]["value"] = now.second % 10
    else:
        start = tubes["digits"] - 6
        for j in range(start):
            outs[j]["value"] = 0xF
        if tone == "precision0":
            outs[start + 0]["value"] = now.hour // 10
            outs[start + 1]["value"] = now.hour % 10
            outs[start + 2]["value"] = now.minute // 10
            outs[start + 3]["value"] = now.minute % 10
            outs[start + 4]["value"] = now.second // 10
            outs[start + 5]["value"] = now.second % 10
            if start + 6 < len(outs):
                outs[start + 6]["value"] = 0xF
            for key in ("upper_dots", "dots"):
                dots = tubes.get(key)
                if dots:
                    for dc in dots:
                        if dc["location"] in (2, 4):
                            dot_bitmap |= 1 << dc["shift"]
        else:
            outs[start + 0]["value"] = 0xF
            outs[start + 1]["value"] = 0xF
            outs[start + 2]["value"] = now.hour // 10
            outs[start + 3]["value"] = now.hour % 10
            outs[start + 4]["value"] = now.minute // 10
            outs[start + 5]["value"] = now.minute % 10
            for key in ("upper_dots", "dots"):
                dots = tubes.get(key)
                if dots:
                    for dc in dots:
                        if dc["location"] == 2:
                            dot_bitmap |= 1 << dc["shift"]

    if tubes.get("dot_index") is not None:
        outs[tubes["dot_index"]]["value"] = dot_bitmap
    if tubes.get("volume_index") is not None:
        outs[tubes["volume_index"]]["value"] = volume_bits()
    return sendbus(outs, tubes, refresh)

def print_timer(tubes, refresh=False):
    """Display the timer as MM:SS, or HH:MM:SS when minutes >= 60."""
    if not tubes or not tubes.get("configs"):
        return False
    outs = [dict(c) for c in tubes["configs"]]
    total_min = _timer["minutes"]
    seconds = _timer["seconds"]
    # show hours only when minutes exceed 60; blank them again below 60
    show_hours = total_min >= 60
    hours = total_min // 60 if show_hours else 0
    minutes = total_min % 60 if show_hours else total_min
    mode = _timer["mode"]
    # suppress blink while the user is actively turning the encoder
    recently_rotated = (time.time() - _timer.get("last_adjust", 0)) < 1.0
    blink_on = _timer["blink_on"] or recently_rotated

    for o in outs:
        o["value"] = 0xF if o.get("isNumber") else 0x0

    flash_min = mode == "edit_min" and not blink_on
    flash_sec = mode == "edit_sec" and not blink_on
    flash_all = mode == "flash" and not blink_on

    dot_bitmap = 0

    if tubes.get("dots") is None and tubes["digits"] == 8:
        # 8-digit no-dots
        if not flash_all:
            if show_hours:
                # HH blank MM blank SS
                outs[0]["value"] = hours // 10
                outs[1]["value"] = hours % 10
                if not flash_min:
                    outs[3]["value"] = minutes // 10
                    outs[4]["value"] = minutes % 10
                if not flash_sec:
                    outs[6]["value"] = seconds // 10
                    outs[7]["value"] = seconds % 10
            else:
                # MM blank SS
                if not flash_min:
                    outs[0]["value"] = minutes // 10
                    outs[1]["value"] = minutes % 10
                if not flash_sec:
                    outs[3]["value"] = seconds // 10
                    outs[4]["value"] = seconds % 10
    else:
        # Match print_time non-precision0: 6-digit group, content right-aligned
        start = tubes["digits"] - 6 if tubes["digits"] >= 6 else 0
        for j in range(start):
            outs[j]["value"] = 0xF
        # positions: HH/blank MM SS
        if not flash_all:
            if show_hours:
                # hours never flash
                outs[start + 0]["value"] = hours // 10
                outs[start + 1]["value"] = hours % 10
            else:
                outs[start + 0]["value"] = 0xF
                outs[start + 1]["value"] = 0xF
            if not flash_min:
                outs[start + 2]["value"] = minutes // 10
                outs[start + 3]["value"] = minutes % 10
            if not flash_sec:
                outs[start + 4]["value"] = seconds // 10
                outs[start + 5]["value"] = seconds % 10
        # separator dots: location 2 is between the first pair and minutes
        # location 4 is between minutes and seconds (only when hours are shown)
        if not flash_all and not flash_sec:
            for key in ("upper_dots", "dots"):
                dots = tubes.get(key)
                if dots:
                    for dc in dots:
                        if dc["location"] == 2 or (show_hours and dc["location"] == 4):
                            dot_bitmap |= 1 << dc["shift"]

    if tubes.get("dot_index") is not None:
        outs[tubes["dot_index"]]["value"] = dot_bitmap
    if tubes.get("volume_index") is not None:
        outs[tubes["volume_index"]]["value"] = volume_bits()
    sendbus(outs, tubes, refresh)
    return False  # never throttle the main loop so fast rotations stay responsive

# High-level display functions (called by function_configs)
def print_upper_btc(tubes, refresh=False):
    snap = state.snapshot()
    price = float(snap["btc"])
    tone = state.tone
    if price and math.floor(math.log10(price)) >= tubes["digits"] and tone == "precision0":
        tone = "precision1"
    if tone == "precision0":
        return print_number(tubes, price, 0, refresh)
    if tone == "precision1":
        return print_number(tubes, price / 1000.0, 2, refresh)
    if tone == "precision2":
        return print_number(tubes, price / 1_000_000.0, 4, refresh)
    if tone == "precision3":
        sats = int(SATS_PER_BTC / price) if price else 0
        return print_number(tubes, float(sats), 0, refresh)
    return False

def print_lower_btc(tubes, refresh=False):
    snap = state.snapshot()
    price = float(snap["btc"])
    if HAS_UPPER:
        return print_number(tubes, price, 0, refresh)
    tone = state.tone
    if tone == "precision0":
        return print_number(tubes, price, 0, refresh)
    if tone == "precision1":
        return print_number(tubes, price / 1000.0, 2, refresh)
    if tone == "precision2":
        return print_number(tubes, price / 1_000_000.0, 4, refresh)
    if tone == "precision3":
        sats = int(SATS_PER_BTC / price) if price else 0
        return print_number(tubes, float(sats), 0, refresh)
    return False

def print_lower_ethbtc(tubes, refresh=False):
    snap = state.snapshot()
    btc = float(snap["btc"])
    eth = float(snap["eth"])
    price = eth / btc if btc > 0 else 0.0
    if price == 0:
        return print_blank(tubes, refresh)
    decimals = 5 if tubes.get("dots") is None else 4
    return print_number(tubes, price, decimals, refresh)

def print_stock_price(tubes, refresh=False):
    price = state.get("stock_price", 0)
    if price == 0:
        return print_blank(tubes, refresh)
    return print_number(tubes, float(price), 2, refresh)

def print_current_date(tubes, refresh=False):
    return print_date(tubes, datetime.datetime.now(), refresh)

def print_blockheight(tubes, refresh=False):
    height = state.get("blockheight", 0)
    if height and math.floor(math.log10(height)) >= tubes["digits"]:
        return print_number(tubes, height / 1000.0, 2, refresh)
    return print_number(tubes, height, 0, refresh)

def print_halving_percent(tubes, refresh=False):
    height = state.get("blockheight", 0)
    if not height:
        return print_blank(tubes, refresh)
    remaining = 210_000 - (height % 210_000)
    percent = (float(210_000 - remaining) / 210_000.0) * 100.0
    return print_number(tubes, percent, 2, refresh)

def print_halving_date(tubes, refresh=False):
    height = state.get("blockheight", 0)
    if not height:
        return print_blank(tubes, refresh)
    remaining = 210_000 - (height % 210_000)
    halving = datetime.datetime.now() + datetime.timedelta(days=remaining / 144)
    return print_date(tubes, halving, refresh)

def print_mempool(tubes, refresh=False):
    """Display pending blocks (left) and sat/vB (right), with original-style width logic."""
    snap = state.snapshot()
    pending = snap["pending"]
    satvb = snap["satvb"]
    # Start with a full copy and give every position a default value so sendbus never sees a missing key
    outs = [dict(c) for c in tubes["configs"]]
    for o in outs:
        o["value"] = 0xF if o.get("isNumber") else 0x0

    tone = state.tone
    upper_dots = tubes.get("upper_dots")
    dots = tubes.get("dots")

    if upper_dots is not None and len(upper_dots) > 0:
        max_left = tubes["digits"] - upper_dots[-1]["location"]
        max_right = upper_dots[0]["location"]
    else:
        max_left = tubes["digits"] // 2 - 1
        max_right = tubes["digits"] - max_left

    if tone == "precision0" and pending < 10 ** (tubes["digits"] - max_right) and satvb < 10 ** max_right:
        left_width = tubes["digits"] - max_right
        right_width = max_right
        dot_bitmap = 0
        if tubes.get("dot_index") is not None and upper_dots is not None and dots is not None:
            if len(upper_dots) > 0 and len(dots) > 0:
                dot_bitmap |= 1 << upper_dots[0]["shift"]
                dot_bitmap |= 1 << dots[0]["shift"]
            outs[tubes["dot_index"]]["value"] = dot_bitmap
    elif tone == "precision0" and pending < 10 ** max_left and satvb < 10 ** (tubes["digits"] - max_left):
        left_width = max_left
        right_width = tubes["digits"] - max_left
        dot_bitmap = 0
        if tubes.get("dot_index") is not None and upper_dots is not None and dots is not None:
            if len(upper_dots) > 0 and len(dots) > 0:
                dot_bitmap |= 1 << upper_dots[-1]["shift"]
                dot_bitmap |= 1 << dots[-1]["shift"]
            outs[tubes["dot_index"]]["value"] = dot_bitmap
    else:
        left_width = 0
        right_width = tubes["digits"]

    i = tubes["digits"]

    def put(num, width):
        nonlocal i
        start = i
        num = int(num)
        while i > 0 and i > start - width:
            if num > 0:
                outs[i - 1]["value"] = num % 10
                num //= 10
            else:
                outs[i - 1]["value"] = 0xF
            i -= 1

    put(satvb, right_width)
    put(pending, left_width)

    if tubes.get("volume_index") is not None:
        outs[tubes["volume_index"]]["value"] = volume_bits()
    return sendbus(outs, tubes, refresh)

# ---------------------------------------------------------------------------
# Function configuration (modes)
# ---------------------------------------------------------------------------
function_configs = {
    "function1": {"upper": print_upper_btc, "lower": print_lower_ethbtc},
    "function2": {"upper": print_mempool, "lower": print_blockheight},
    "function3": {"upper": print_halving_percent, "lower": print_halving_date},
    "function4": {"upper": print_time, "lower": print_current_date},
    "timer": {"upper": print_timer if HAS_UPPER else print_blank,
              "lower": print_blank if HAS_UPPER else print_timer},
    "sleep": {"upper": print_blank, "lower": print_blank},
}

function_lookups = {
    "lower": {
        "btc": print_lower_btc,
        "ethbtc": print_lower_ethbtc,
        "blockheight": print_blockheight,
        "halving_date": print_halving_date,
        "time": print_time,
        "date": print_current_date,
        "stock_price": print_stock_price,
        "timer": print_timer,
        "blank": print_blank,
        "sleep": print_blank,
    },
    "upper": {
        "btc": print_upper_btc,
        "blockheight": print_blockheight,
        "mempool_info": print_mempool,
        "halving_pct": print_halving_percent,
        "halving_date": print_halving_date,
        "time": print_time,
        "date": print_current_date,
        "stock_price": print_stock_price,
        "timer": print_timer,
        "blank": print_blank,
        "sleep": print_blank,
    },
}

# ---------------------------------------------------------------------------
# Rotary encoder + button (optional, via other_pins["function_rotary"])
# ---------------------------------------------------------------------------
# other_pins["function_rotary"] = {"a": <pin>, "b": <pin>, "button": <pin>}
# Short press: off -> on+function1; on -> next function (1-4 wrap)
# Long press (>=2s): off
# Rotate: cycle volume0-3 (wrap)
VOLUMES = ["volume0", "volume1", "volume2", "volume3"]
FUNCTIONS = ["function1", "function2", "function3", "function4"]
LONG_PRESS_SEC = 2.0

_rotary = {
    "a": None,
    "b": None,
    "button": None,
    "press_time": None,
    "last_volume_change": 0.0,
    "encoder": None,
    "btn": None,
    "was_held": False,
}

def _cycle_volume(delta):
    now = time.time()
    if now - _rotary["last_volume_change"] < 0.05:
        return
    _rotary["last_volume_change"] = now
    cur = state.volume
    try:
        idx = VOLUMES.index(cur)
    except ValueError:
        idx = 0
    new = VOLUMES[(idx + delta) % len(VOLUMES)]
    state.set_volume(new)
    log(f"rotary volume -> {new}")

def _cycle_function():
    cur = state.function
    if cur not in FUNCTIONS:
        new = "function1"
    else:
        idx = FUNCTIONS.index(cur)
        new = FUNCTIONS[(idx + 1) % len(FUNCTIONS)]
    state.set_function(new)
    log(f"rotary function -> {new}")

def _rotary_cw():
    _cycle_volume(1)

def _rotary_ccw():
    _cycle_volume(-1)

def _rotary_pressed():
    _rotary["was_held"] = False

def _rotary_held():
    _rotary["was_held"] = True
    state.set_on(False)
    log("long press -> off")

def _rotary_released():
    if _rotary["was_held"]:
        return
    if not state.is_on:
        state.set_on(True)
        state.set_function("function1")
        log("short press -> on function1")
    else:
        _cycle_function()

def setup_rotary():
    """Wire up function_rotary encoder+button if present in other_pins."""
    if not LIVE:
        return
    rot = other_pins.get("function_rotary")
    if not rot:
        return
    a = rot.get("a")
    b = rot.get("b")
    btn = rot.get("button")
    if a is None or b is None or btn is None:
        log("function_rotary missing a/b/button pins")
        return
    _rotary["a"] = a
    _rotary["b"] = b
    _rotary["button"] = btn
    enc = RotaryEncoder(a, b, max_steps=0, wrap=True, bounce_time=0.001)
    enc.when_rotated_clockwise = _rotary_cw
    enc.when_rotated_counter_clockwise = _rotary_ccw
    _rotary["encoder"] = enc
    button = Button(btn, pull_up=True, bounce_time=0.05, hold_time=LONG_PRESS_SEC)
    button.when_pressed = _rotary_pressed
    button.when_held = _rotary_held
    button.when_released = _rotary_released
    _rotary["btn"] = button
    log("function_rotary encoder+button enabled (gpiozero)")

# ---------------------------------------------------------------------------
# Timer rotary (optional, via other_pins["timer_rotary"])
# ---------------------------------------------------------------------------
# other_pins["timer_rotary"] = {"a": <pin>, "b": <pin>, "button": <pin>}
# Short press: enter timer (edit minutes) / switch to seconds / start
# Long press (>=2s): cancel and return to function1
# Rotate: adjust the flashing field (CW +1, after 20 CW ticks +5; CCW always -1)
_timer = {
    "mode": None,           # None, "edit_min", "edit_sec", "running", "flash"
    "minutes": 0,
    "seconds": 0,
    "cw_ticks": 0,
    "last_tick": 0.0,
    "blink_on": True,
    "last_blink": 0.0,
    "flash_until": 0.0,
    "press_time": None,
    "a": None,
    "b": None,
    "button": None,
    "last_enc": 0.0,
    "last_adjust": 0.0,
    "encoder": None,
    "btn": None,
    "was_held": False,
    "buzzer_until": 0.0,
    "edit_started": 0.0,
}
TIMER_ACCEL_TICKS = 20
TIMER_BLINK_SEC = 0.5
TIMER_FLASH_SEC = 3.0
BUZZER_PULSE_SEC = 0.1
TIMER_EDIT_TIMEOUT = 180.0  # exit to function1 if left in edit mode this long

def _buzzer(on):
    """Drive other_pins['buzzer'] if present. No-op otherwise."""
    if not LIVE:
        return
    pin = other_pins.get("buzzer")
    if pin is None:
        return
    GPIO.output(pin, GPIO.HIGH if on else GPIO.LOW)

def _buzzer_setup():
    if not LIVE:
        return
    pin = other_pins.get("buzzer")
    if pin is None:
        return
    GPIO.setup(pin, GPIO.OUT)
    GPIO.output(pin, GPIO.LOW)

def _timer_adjust(delta, field):
    """Adjust minutes or seconds. delta is +1/-1 from encoder; apply accel for CW."""
    _timer["last_adjust"] = time.time()
    if delta > 0:
        _timer["cw_ticks"] += 1
        step = 5 if _timer["cw_ticks"] > TIMER_ACCEL_TICKS else 1
    else:
        _timer["cw_ticks"] = 0
        step = 1
    if field == "minutes":
        # allow past 99 minutes; hours are derived in print_timer when >= 60
        _timer["minutes"] = max(0, min(99 * 60 + 59, _timer["minutes"] + delta * step))
    else:
        _timer["seconds"] = max(0, min(59, _timer["seconds"] + delta * step))
    total = _timer["minutes"]
    if total >= 60:
        log(f"timer {field} -> {total // 60:02d}:{total % 60:02d}:{_timer['seconds']:02d}")
    else:
        log(f"timer {field} -> {total:02d}:{_timer['seconds']:02d}")

def _timer_enter():
    _timer["mode"] = "edit_min"
    _timer["minutes"] = 0
    _timer["seconds"] = 0
    _timer["cw_ticks"] = 0
    _timer["blink_on"] = True
    _timer["last_blink"] = time.time()
    _timer["edit_started"] = time.time()
    if not state.is_on:
        state.set_on(True)
    state.set_function("timer")
    log("timer enter (edit minutes)")

def _timer_exit():
    _timer["mode"] = None
    _timer["cw_ticks"] = 0
    _timer["buzzer_until"] = 0.0
    _buzzer(False)
    state.set_function("function1")
    log("timer exit -> function1")

def _timer_rotated(delta):
    if _timer["mode"] not in ("edit_min", "edit_sec"):
        return
    field = "minutes" if _timer["mode"] == "edit_min" else "seconds"
    _timer_adjust(delta, field)

def _timer_cw():
    _timer_rotated(1)

def _timer_ccw():
    _timer_rotated(-1)

def _timer_pressed():
    _timer["was_held"] = False

def _timer_held():
    _timer["was_held"] = True
    _timer_exit()

def _timer_released():
    if _timer["was_held"]:
        return
    mode = _timer["mode"]
    if mode is None or state.function != "timer":
        _timer_enter()
    elif mode == "edit_min":
        _timer["mode"] = "edit_sec"
        _timer["cw_ticks"] = 0
        _timer["blink_on"] = True
        log("timer edit seconds")
    elif mode == "edit_sec":
        if _timer["minutes"] == 0 and _timer["seconds"] == 0:
            return
        _timer["mode"] = "running"
        _timer["last_tick"] = time.time()
        log(f"timer start {_timer['minutes']:02d}:{_timer['seconds']:02d}")
    elif mode in ("running", "flash"):
        _timer_exit()

def setup_timer_rotary():
    """Wire up timer_rotary encoder+button if present in other_pins."""
    if not LIVE:
        return
    rot = other_pins.get("timer_rotary")
    if not rot:
        return
    a = rot.get("a")
    b = rot.get("b")
    btn = rot.get("button")
    if a is None or b is None or btn is None:
        log("timer_rotary missing a/b/button pins")
        return
    _timer["a"] = a
    _timer["b"] = b
    _timer["button"] = btn
    enc = RotaryEncoder(a, b, max_steps=0, wrap=True, bounce_time=0.001)
    enc.when_rotated_clockwise = _timer_cw
    enc.when_rotated_counter_clockwise = _timer_ccw
    _timer["encoder"] = enc
    button = Button(btn, pull_up=True, bounce_time=0.05, hold_time=LONG_PRESS_SEC)
    button.when_pressed = _timer_pressed
    button.when_held = _timer_held
    button.when_released = _timer_released
    _timer["btn"] = button
    log("timer_rotary encoder+button enabled (gpiozero)")

def timer_tick():
    """Advance running timer / handle end flash. Returns True if display should refresh."""
    mode = _timer["mode"]
    if mode is None:
        return False
    # if user switched away, cancel
    if state.function != "timer":
        _timer["mode"] = None
        _buzzer(False)
        return False
    now = time.time()
    # abandon edit if left idle for too long
    if mode in ("edit_min", "edit_sec") and now - _timer["edit_started"] >= TIMER_EDIT_TIMEOUT:
        log("timer edit timeout -> function1")
        _timer_exit()
        return True
    need_refresh = False
    # blink
    if now - _timer["last_blink"] >= TIMER_BLINK_SEC:
        _timer["last_blink"] = now
        _timer["blink_on"] = not _timer["blink_on"]
        if mode in ("edit_min", "edit_sec", "flash"):
            need_refresh = True
        # pulse the buzzer for 0.1s on each flash-on
        if mode == "flash" and _timer["blink_on"]:
            _buzzer(True)
            _timer["buzzer_until"] = now + BUZZER_PULSE_SEC
    # turn the buzzer off once the pulse is done
    if _timer["buzzer_until"] and now >= _timer["buzzer_until"]:
        _buzzer(False)
        _timer["buzzer_until"] = 0.0
    if mode == "running":
        if now - _timer["last_tick"] >= 1.0:
            _timer["last_tick"] += 1.0
            if _timer["seconds"] > 0:
                _timer["seconds"] -= 1
            elif _timer["minutes"] > 0:
                _timer["minutes"] -= 1
                _timer["seconds"] = 59
            if _timer["minutes"] == 0 and _timer["seconds"] == 0:
                _timer["mode"] = "flash"
                _timer["flash_until"] = now + TIMER_FLASH_SEC
                _timer["blink_on"] = True
                _timer["last_blink"] = now
                _buzzer(True)
                _timer["buzzer_until"] = now + BUZZER_PULSE_SEC
                log("timer done, flashing")
            need_refresh = True
    elif mode == "flash":
        if now >= _timer["flash_until"]:
            _timer_exit()
            need_refresh = True
    return need_refresh

def volume_callback(channel):
    log("volume_callback")
    state.volume_changed = True

def tone_callback(channel):
    log("tone_callback")
    state.tone_changed = True

def onoff_callback(channel):
    log("onoff_callback")
    state.onoff_changed = True

def function_callback(channel):
    log("function_callback")
    state.function_changed = True

def function_button_callback(channel):
    pinmap = pin_maps["function"]
    if GPIO.input(channel) == GPIO.LOW:
        new_fn = pinmap[channel]
        state.set_function(new_fn)

callbacks = {
    "volume": volume_callback,
    "tone": tone_callback,
    "function": function_callback if not function_buttons else function_button_callback,
    "onoff": onoff_callback,
}

def get_initial_switch(name):
    pinmap = pin_maps.get(name) or {}
    if not isinstance(pinmap, dict):
        return
    for pin, label in pinmap.items():
        if GPIO.input(pin) == 0:
            if name == "function":
                state.set_function(label)
            elif name == "volume":
                state.set_volume(label)
            elif name == "tone":
                state.set_tone(label)
            log(f"{label} is now selected")
            return

def setup_pins():
    if not LIVE:
        return
    for pinmap in pin_maps.values():
        if not pinmap:
            continue
        for pin in pinmap:
            GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    GPIO.setup(nixiePower_pin, GPIO.OUT)
    GPIO.output(nixiePower_pin, GPIO.LOW)
    setup_volume_pins()

    switch_names = ["volume", "tone", "onoff"]
    if not function_buttons:
        switch_names.append("function")
    for name in switch_names:
        get_initial_switch(name)

    for name, pinmap in pin_maps.items():
        cb = callbacks.get(name)
        if not cb or not pinmap:
            continue
        for pin in pinmap:
            GPIO.add_event_detect(pin, GPIO.BOTH, callback=cb, bouncetime=DEBOUNCE_TIME_MS)

    setup_rotary()
    setup_timer_rotary()
    _buzzer_setup()

# ---------------------------------------------------------------------------
# Cathode protection (simplified & fixed)
# ---------------------------------------------------------------------------
def _protection_interrupted():
    """Return True if the user changed on/off or function while protection is running."""
    return state.onoff_changed or state.function_changed

def cathode_loop(duration, used_key):
    """Cycle used tubes through digits 9..0. Returns True if interrupted."""
    log("cathode_loop")
    interrupted = False
    for n in range(9, -1, -1):
        if _protection_interrupted():
            interrupted = True
            break
        for tubes in (upper_tubes, lower_tubes):
            if not tubes or not tubes.get("configs"):
                continue
            outs = [dict(c) for c in tubes["configs"]]
            for i, c in enumerate(outs):
                if c.get("isNumber") and c.get(used_key):
                    c["value"] = n
                else:
                    c["value"] = 0xF if c.get("isNumber") else 0x0
            if tubes.get("volume_index") is not None:
                outs[tubes["volume_index"]]["value"] = volume_bits()
            sendbus(outs, tubes, refresh=False)
        # Sleep in short chunks so on/off or function can interrupt
        slept = 0.0
        while slept < duration:
            if _protection_interrupted():
                interrupted = True
                break
            chunk = min(0.1, duration - slept)
            time.sleep(chunk)
            slept += chunk
        if interrupted:
            break
    if interrupted:
        log("cathode_loop interrupted by user")
        return True
    # Only clear the used flags on a normal completion
    for tubes in (upper_tubes, lower_tubes):
        if tubes and tubes.get("configs"):
            for c in tubes["configs"]:
                c[used_key] = False
    return False

def cathode_protection():
    log("cathode_protection")
    # Skip if the timer is being set or is about to finish
    if state.function == "timer":
        mode = _timer["mode"]
        remaining = _timer["minutes"] * 60 + _timer["seconds"]
        if mode in ("edit_min", "edit_sec") or (mode == "running" and remaining < 75):
            log(f"cathode_protection skipped (timer mode={mode}, remaining={remaining}s)")
            return
    if state.is_on and state.function != "sleep":
        interrupted = cathode_loop(CATHODE_PROTECT_DURATION, "usedSinceProtect")
        if not interrupted:
            refresh_all()

def nightly_protection():
    log("nightly_protection")
    was_on = state.is_on and state.function != "sleep"
    if not was_on:
        initial_nixie_setup()
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.HIGH)
    interrupted = cathode_loop(300, "usedToday")
    if interrupted:
        log("nightly_protection interrupted — returning to main loop")
        return
    if not was_on:
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.LOW)
        initial_nixie_setup()
    else:
        refresh_all()

def nightly_protection_balanced(percent=1.0, min_seconds=60.0):
    """
    Smarter nightly cathode protection using per-tube digit usage.

    For each numeric tube independently:
      - Find that tube's most-used digit (max usage).
      - If a tube was never used at all (max usage = 0), it is skipped.
      - Otherwise every digit on that tube is exercised for at least
        `percent`% of the tube's max, with a floor of `min_seconds`.

    Digits are exercised simultaneously across all tubes that need them,
    so total wall-clock time is roughly 10 × the longest any tube needs
    for any single digit (instead of the sum of every tube).

    Drop-in replacement for nightly_protection() — swap the schedule line
    to use this instead.
    """
    log(f"nightly_protection_balanced (percent={percent}, min_seconds={min_seconds})")
    update_digit_usage()  # capture time up to now

    # Build a plan per tube: (tubes_obj, tube_idx, needed_seconds[10])
    plans = []
    for tubes in (upper_tubes, lower_tubes):
        if not tubes or not tubes.get("digit_usage") or not tubes.get("configs"):
            continue
        for tube_idx, usage in enumerate(tubes["digit_usage"]):
            if tube_idx >= len(tubes["configs"]) or not tubes["configs"][tube_idx].get("isNumber"):
                continue
            max_used = max(usage) if usage else 0.0
            target = max_used * (percent / 100.0)
            # Tubes that were never used need no protection at all.
            # Used tubes get the percentage target with a min_seconds floor on every digit.
            if max_used <= 0:
                needed = [0.0] * 10
            else:
                needed = [max(target - usage[d], min_seconds) for d in range(10)]
            plans.append((tubes, tube_idx, needed))
            bank = "upper" if tubes is upper_tubes else "lower"
            log(f"  {bank} tube {tube_idx}: max={max_used:.0f}s, needed={[round(n,1) for n in needed]}")

    was_on = state.is_on and state.function != "sleep"
    if not was_on:
        initial_nixie_setup()
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.HIGH)

    # Exercise digits simultaneously, but only as long as each tube needs it.
    # Sleep 1s at a time and blank a tube once its remaining time hits zero.
    # Exit early if the user changes on/off or function.
    interrupted = False
    for digit in range(10):
        if _protection_interrupted():
            interrupted = True
            break
        # remaining[i] = seconds still needed for plans[i] on this digit
        remaining = [needed[digit] for _, _, needed in plans]
        if max(remaining) <= 0:
            continue

        log(f"Exercising digit {digit} (max {max(remaining):.0f}s across tubes)")
        while max(remaining) > 0:
            if _protection_interrupted():
                interrupted = True
                break
            for bank in (upper_tubes, lower_tubes):
                if not bank or not bank.get("configs"):
                    continue
                outs = [dict(c) for c in bank["configs"]]
                for i, c in enumerate(outs):
                    # Find if this tube still needs the digit
                    still_needs = False
                    for p_idx, (t, t_idx, _) in enumerate(plans):
                        if t is bank and t_idx == i and remaining[p_idx] > 0:
                            still_needs = True
                            break
                    if still_needs and c.get("isNumber"):
                        c["value"] = digit
                    else:
                        c["value"] = 0xF if c.get("isNumber") else 0x0
                if bank.get("volume_index") is not None:
                    outs[bank["volume_index"]]["value"] = volume_bits()
                sendbus(outs, bank, refresh=False)

            time.sleep(1.0)
            for p_idx in range(len(remaining)):
                if remaining[p_idx] > 0:
                    remaining[p_idx] -= 1.0
        if interrupted:
            break

    if interrupted:
        log("nightly_protection_balanced interrupted — returning to main loop")
        # Leave digit_usage intact so the next run still sees today's usage
        return

    reset_digit_usage()

    if not was_on:
        if LIVE:
            GPIO.output(nixiePower_pin, GPIO.LOW)
        initial_nixie_setup()
    else:
        refresh_all()
    log("nightly_protection_balanced finished")

# ---------------------------------------------------------------------------
# Display refresh
# ---------------------------------------------------------------------------
def update_tubes(refresh=False):
    if refresh:
        output_volume_pins()
    fn = state.function
    cfg = function_configs.get(fn, function_configs["function1"])
    printed = False
    if cfg.get("upper") and upper_tubes and upper_tubes.get("configs"):
        printed |= bool(cfg["upper"](upper_tubes, refresh))
    if cfg.get("lower") and lower_tubes and lower_tubes.get("configs"):
        printed |= bool(cfg["lower"](lower_tubes, refresh))
    return printed

def refresh_all():
    log("refresh_all")
    snap = state.snapshot()
    is_on = snap["on"]
    if not is_on:
        log("Switched off")
        initial_nixie_setup()
        return
    # Power must be explicitly turned on when coming from off (or after sleep)
    output_on_pins()
    update_tubes(refresh=True)

# ---------------------------------------------------------------------------
# Switch polling (called from main loop when flags are set)
# ---------------------------------------------------------------------------
def check_new_volume():
    pinmap = pin_maps.get("volume") or {}
    if not pinmap:
        return False
    which = [p for p in pinmap if GPIO.input(p) == GPIO.LOW]
    if len(which) == 1:
        vol = pinmap[which[0]]
        if state.volume != vol:
            state.set_volume(vol)
            log(f"{vol} selected")
            refresh_all()
            return True
    return False

def check_new_tone():
    pinmap = pin_maps.get("tone") or {}
    if not pinmap:
        return False
    which = [p for p in pinmap if GPIO.input(p) == GPIO.LOW]
    if len(which) == 1:
        tone = pinmap[which[0]]
        if state.tone != tone:
            state.set_tone(tone)
            log(f"{tone} selected")
            refresh_all()
            return True
    return False

def check_new_function():
    if function_buttons:
        # Function already updated by the button callback; just refresh the display
        refresh_all()
        return True
    pinmap = pin_maps.get("function") or {}
    if not pinmap:
        return False
    which = [p for p in pinmap if GPIO.input(p) == GPIO.LOW]
    if len(which) == 1:
        fn = pinmap[which[0]]
        if state.function != fn:
            state.set_function(fn)
            log(f"{fn} selected")
            refresh_all()
            return True
    return False

def check_new_onoff():
    pinmap = pin_maps.get("onoff") or {}
    if not pinmap:
        return False
    pin = next(iter(pinmap))
    is_on = GPIO.input(pin) == GPIO.LOW if LIVE and not DEBUG else True
    if state.is_on != is_on:
        state.set_on(is_on)
        if is_on and function_buttons:
            state.set_function("function1")
        refresh_all()
        return True
    return False

# ---------------------------------------------------------------------------
# Auto on/off
# ---------------------------------------------------------------------------
def auto_on():
    log("auto_on")
    # No onoff pin (function_rotary version): always wake, even if not in sleep.
    # With an onoff pin, only wake if the switch is on and we're in sleep.
    has_onoff = bool(pin_maps.get("onoff"))
    if DEBUG or not has_onoff or (state.is_on and state.function == "sleep"):
        if not has_onoff:
            # Match function_rotary short press: turn on and select function1
            state.set_on(True)
            state.set_function("function1")
        else:
            state.function_changed = True
            if function_buttons:
                state.set_function("function1")
        output_on_pins()

def auto_off():
    log("auto_off")
    state.trigger_autooff()

# ---------------------------------------------------------------------------
# IP display at startup
# ---------------------------------------------------------------------------
def display_initial_ip(ip: str):
    octets = ip.split(".")
    if len(octets) != 4 or not all(o.isdigit() and 0 <= int(o) <= 255 for o in octets):
        return False
    def put_part(outs, loc, val):
        val = int(val)
        while val > 0 and loc > 0:
            outs[loc - 1]["value"] = val % 10
            val //= 10
            loc -= 1
        if val == 0 and loc > 0:
            outs[loc - 1]["value"] = 0

    if upper_tubes and upper_tubes.get("digits", 0) >= 6:
        outs = [dict(c) for c in upper_tubes["configs"]]
        for o in outs:
            o["value"] = 0xF if o.get("isNumber") else 0
        start = 0 if lower_tubes and lower_tubes.get("digits", 0) >= 6 else 2
        put_part(outs, 3, octets[start])
        put_part(outs, upper_tubes["digits"], octets[start + 1])
        sendbus(outs, upper_tubes, refresh=True)
    if lower_tubes and lower_tubes.get("digits", 0) >= 6:
        outs = [dict(c) for c in lower_tubes["configs"]]
        for o in outs:
            o["value"] = 0xF if o.get("isNumber") else 0
        put_part(outs, 3, octets[2])
        put_part(outs, lower_tubes["digits"], octets[3])
        sendbus(outs, lower_tubes, refresh=True)
    output_on_pins()
    time.sleep(10)
    initial_nixie_setup()
    return True

# ---------------------------------------------------------------------------
# Config loading & function override
# ---------------------------------------------------------------------------
def load_config():
    cfg = {}
    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg

config = load_config()
display_commas = str(config.get("display_commas", "1")).lower() in ("yes", "true", "1", "on")

# Apply user overrides for which function appears on which bank
for fn_name, funcs in list(function_configs.items()):
    if fn_name == "sleep":
        continue
    for bank in ("upper", "lower"):
        key = f"{fn_name}_{bank}"
        desired = config.get(key)
        if desired and desired in function_lookups[bank]:
            function_configs[fn_name][bank] = function_lookups[bank][desired]
            log(f"Config: {key} = {desired}")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def wait_time_sync(timeout=60):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            r = subprocess.run(
                ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                capture_output=True, text=True, timeout=5,
            )
            if r.stdout.strip() == "yes":
                log("Time synced")
                return
        except Exception:
            pass
        log("Waiting for time sync...")
        time.sleep(1)

def clean_shutdown(threads):
    log("Shutting down")
    state.exiting = True
    for t in threads:
        if hasattr(t, "shutdown"):
            try:
                t.shutdown()
            except Exception:
                pass
    time.sleep(1)
    initial_nixie_setup()
    if LIVE:
        GPIO.cleanup()
    log("Quit")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", help="display IP on tubes at startup")
    args = parser.parse_args()

    # signal handling
    def on_exit(signum, frame):
        log(f"Got signal {signum}")
        state.exiting = True
    signal.signal(signal.SIGINT, on_exit)
    signal.signal(signal.SIGTERM, on_exit)

    init_tube_history()
    if LIVE:
        GPIO.setmode(GPIO.BCM)
        setup_pins()
        global bus
        bus = smbus2.SMBus(1)

    if args.ip:
        initial_nixie_setup()
        display_initial_ip(args.ip)

    # threads
    threads = []
    stock = config.get("stock_ticker")
    key = config.get("finnhub_key", "")
    if stock:
        t = FinnhubThread(state, stock, key)
        t.start()
        threads.append(t)
    t = BitstampThread(state)
    t.start()
    threads.append(t)
    t = MempoolThread(state)
    t.start()
    threads.append(t)

    wait_time_sync()

    on_time = config.get("on_time")
    off_time = config.get("off_time")
    if on_time:
        schedule.every().day.at(on_time).do(auto_on)
    if off_time:
        schedule.every().day.at(off_time).do(auto_off)
    schedule.every(CATHODE_PROTECT_MINUTES).minutes.do(cathode_protection)
    # Swap nightly_protection / nightly_protection_balanced here
    schedule.every().day.at("02:00").do(nightly_protection_balanced)

    initial_nixie_setup()
    state.set_on(False)
    state.onoff_changed = True

    next_debug = datetime.datetime.now()
    debug_interval = datetime.timedelta(seconds=10)
    update_interval = datetime.timedelta(milliseconds=int(config.get("update_frequency_milliseconds", 400)))
    next_update = datetime.datetime.now()

    try:
        while not state.exiting:
            # auto-off handling
            if state.get("autooff_triggered"):
                state.set_function("sleep")
                state.clear_autooff()
                log("Auto-off -> sleep")
                initial_nixie_setup()

            if not state.is_on:
                if state.onoff_changed:
                    if pin_maps.get("onoff"):
                        check_new_onoff()
                    else:
                        # rotary button already updated state
                        refresh_all()
                    state.clear_flag("onoff_changed")
                time.sleep(0.001)
            elif state.function_changed:
                if pin_maps.get("function"):
                    check_new_function()
                else:
                    refresh_all()
                state.clear_flag("function_changed")
            elif state.volume_changed:
                if pin_maps.get("volume"):
                    check_new_volume()
                else:
                    refresh_all()
                state.clear_flag("volume_changed")
            elif state.tone_changed:
                check_new_tone()
                state.clear_flag("tone_changed")
            elif state.onoff_changed:
                if pin_maps.get("onoff"):
                    check_new_onoff()
                else:
                    refresh_all()
                state.clear_flag("onoff_changed")
            else:
                # timer tick may need a refresh even if values haven't changed (blink)
                if timer_tick():
                    update_tubes(refresh=True)
                    time.sleep(0.01)
                    continue
                printed = update_tubes(refresh=False)
                if printed:
                    next_update = datetime.datetime.now() + update_interval
                    while datetime.datetime.now() < next_update and not state.exiting:
                        time.sleep(0.01)
                else:
                    time.sleep(0.001)

            if datetime.datetime.now() >= next_debug:
                snap = state.snapshot()
                log(f"debug on={snap['on']} fn={snap['function']} btc={snap['btc']} updates={snap['btc_updates']}")
                update_digit_usage()
                next_debug = datetime.datetime.now() + debug_interval

            schedule.run_pending()

    except KeyboardInterrupt:
        log("KeyboardInterrupt")
    finally:
        clean_shutdown(threads)

if __name__ == "__main__":
    main()

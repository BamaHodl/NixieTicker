"""Shared application state for the Nixie ticker."""

import threading
import datetime
import sys


def log(msg):
    ts = datetime.datetime.now().strftime("%Y%m%d %H:%M:%S")
    print(ts, msg)
    sys.stdout.flush()


class AppState:
    """Thread-safe container for live data + UI control flags."""

    def __init__(self):
        self._lock = threading.Lock()
        self._data = {
            "btc": 0,
            "btc_updates": 0,
            "eth": 0,
            "blockheight": 0,
            "stock_price": 0.0,
            "satvb": 0,
            "pending": 0,
            "percent": 0,
            "tone": "precision0",
            "volume": "volume0",
            "on": False,
            "function": "function1",
            "autooff_triggered": False,
        }
        # Change flags consumed by the main loop
        self.volume_changed = False
        self.tone_changed = False
        self.onoff_changed = False
        self.function_changed = False
        self.exiting = False

    def snapshot(self):
        with self._lock:
            return self._data.copy()

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, default)

    @property
    def tone(self):
        return self.get("tone")

    @property
    def volume(self):
        return self.get("volume")

    @property
    def is_on(self):
        return self.get("on")

    @property
    def function(self):
        return self.get("function")

    def update_btc(self, price: int):
        with self._lock:
            self._data["btc"] = price
            self._data["btc_updates"] += 1

    def update_eth(self, price: int):
        with self._lock:
            self._data["eth"] = price

    def update_blockheight(self, height: int):
        with self._lock:
            self._data["blockheight"] = height

    def update_mempool(self, pending: int = None, satvb: int = None):
        with self._lock:
            if pending is not None:
                self._data["pending"] = pending
            if satvb is not None:
                self._data["satvb"] = satvb

    def update_stock(self, price: float):
        with self._lock:
            self._data["stock_price"] = price

    def set_function(self, func: str):
        with self._lock:
            if self._data["function"] != func:
                self._data["function"] = func
                if func != "sleep":
                    self.function_changed = True

    def set_volume(self, vol: str):
        with self._lock:
            if self._data["volume"] != vol:
                self._data["volume"] = vol
                self.volume_changed = True

    def set_tone(self, tone: str):
        with self._lock:
            if self._data["tone"] != tone:
                self._data["tone"] = tone
                self.tone_changed = True

    def set_on(self, on: bool):
        with self._lock:
            if self._data["on"] != on:
                self._data["on"] = on
                self.onoff_changed = True

    def trigger_autooff(self):
        with self._lock:
            self._data["autooff_triggered"] = True

    def clear_autooff(self):
        with self._lock:
            self._data["autooff_triggered"] = False

    def clear_flag(self, name: str):
        setattr(self, name, False)

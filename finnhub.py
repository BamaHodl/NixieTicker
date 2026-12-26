"""Finnhub websocket feed for stock prices."""

import json
import time
import threading
import requests
import websocket

from state import log, AppState


class FinnhubThread(threading.Thread):
    def __init__(self, app_state: AppState, symbol: str, key: str):
        super().__init__(daemon=True)
        self.state = app_state
        self.symbol = symbol
        self.key = key
        self.ws = None

    def run(self):
        if not self.key or not self.symbol:
            return
        # seed last price
        try:
            r = requests.get(
                "https://finnhub.io/api/v1/quote",
                params={"symbol": self.symbol.upper(), "token": self.key},
                timeout=10,
            )
            r.raise_for_status()
            self.state.update_stock(float(r.json().get("c", 0)))
        except Exception:
            log("Could not seed stock price")

        self.ws = websocket.WebSocketApp(
            f"wss://ws.finnhub.io?token={self.key}",
            on_open=self.on_open,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
            on_ping=self.on_ping,
        )
        while not self.state.exiting:
            try:
                log("Finnhub run_forever")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except Exception:
                log("Finnhub exception, retrying")
                time.sleep(10)
        log("Finnhub thread exit")

    def on_open(self, ws):
        ws.send(json.dumps({"type": "subscribe", "symbol": self.symbol}))

    def on_message(self, ws, message):
        try:
            msg = json.loads(message)
        except Exception:
            return
        if msg.get("type") == "trade":
            for trade in msg.get("data", []):
                if trade.get("s") == self.symbol:
                    self.state.update_stock(float(trade.get("p", 0)))

    def on_error(self, ws, err):
        if not self.state.exiting:
            log(f"Finnhub error: {err}")
            try:
                self.ws.close()
            except Exception:
                pass
            time.sleep(10)

    def on_close(self, ws, code, msg):
        log(f"Finnhub closed {code} {msg}")

    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        if self.ws:
            self.ws.close()

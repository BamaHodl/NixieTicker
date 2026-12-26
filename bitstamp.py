"""Bitstamp websocket feed for BTC/ETH prices."""

import json
import time
import threading
import websocket

from state import log, AppState


class BitstampThread(threading.Thread):
    def __init__(self, app_state: AppState):
        super().__init__(daemon=True)
        self.state = app_state
        self.ws = None

    def run(self):
        self.ws = websocket.WebSocketApp(
            "wss://ws.bitstamp.net",
            on_open=self.on_open,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
            on_ping=self.on_ping,
        )
        while not self.state.exiting:
            try:
                log("Bitstamp run_forever")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except Exception:
                log("Bitstamp exception, retrying")
                time.sleep(10)
        log("Bitstamp thread exit")

    def on_open(self, ws):
        for ch in ("live_trades_btcusd", "order_book_btcusd", "live_trades_ethusd"):
            ws.send(json.dumps({"event": "bts:subscribe", "data": {"channel": ch}}))

    def on_message(self, ws, message):
        try:
            msg = json.loads(message)
        except Exception:
            return
        ch = msg.get("channel")
        ev = msg.get("event")
        if ch == "live_trades_btcusd" and ev == "trade":
            self.state.update_btc(int(float(msg["data"]["price"])))
        elif ch == "live_trades_ethusd" and ev == "trade":
            self.state.update_eth(int(float(msg["data"]["price"])))
        elif ch == "order_book_btcusd":
            self._book_update(msg.get("data", {}))

    def _book_update(self, book):
        best_bid = 0
        best_ask = 99_999_999_999
        if book.get("bids"):
            best_bid = int(float(book["bids"][0][0]))
        if book.get("asks"):
            best_ask = int(float(book["asks"][0][0]))
        last = self.state.get("btc", 0)
        if best_bid > last:
            self.state.update_btc(best_bid)
        elif best_ask < last and best_ask > 0:
            self.state.update_btc(best_ask)

    def on_error(self, ws, err):
        if not self.state.exiting:
            log(f"Bitstamp error: {err}")
            try:
                self.ws.close()
            except Exception:
                pass
            time.sleep(10)

    def on_close(self, ws, code, msg):
        log(f"Bitstamp closed {code} {msg}")

    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        if self.ws:
            self.ws.close()

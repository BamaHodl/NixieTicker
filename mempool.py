"""Mempool.space websocket feed for block height, mempool, and fees."""

import json
import math
import time
import threading
import websocket

from state import log, AppState

MILLION = 1_000_000
TYPICAL_CBREWARD_VSIZE = 369


class MempoolThread(threading.Thread):
    def __init__(self, app_state: AppState):
        super().__init__(daemon=True)
        self.state = app_state
        self.ws = None

    def run(self):
        self.ws = websocket.WebSocketApp(
            "wss://mempool.space/api/v1/ws",
            on_open=self.on_open,
            on_message=self.on_message,
            on_error=self.on_error,
            on_close=self.on_close,
            on_ping=self.on_ping,
        )
        while not self.state.exiting:
            try:
                log("Mempool run_forever")
                self.ws.run_forever(ping_interval=10, ping_timeout=6)
            except Exception:
                log("Mempool exception, retrying")
                time.sleep(10)
        log("Mempool thread exit")

    def on_open(self, ws):
        ws.send(json.dumps({"action": "want", "data": ["blocks", "mempool-blocks", "stats"]}))

    def on_message(self, ws, message):
        try:
            data = json.loads(message)
        except Exception:
            return
        if "blocks" in data and data["blocks"]:
            height = data["blocks"][-1]["height"]
            self.state.update_blockheight(height)
        if "mempool-blocks" in data:
            blocks = data["mempool-blocks"]
            n = len(blocks)
            if blocks:
                last_vsize = blocks[-1].get("blockVSize", 0)
                if last_vsize > MILLION:
                    n = n - 1 + math.ceil(last_vsize / (MILLION - TYPICAL_CBREWARD_VSIZE))
            self.state.update_mempool(pending=n)
        if "fees" in data:
            self.state.update_mempool(satvb=data["fees"].get("fastestFee", 0))

    def on_error(self, ws, err):
        if not self.state.exiting:
            log(f"Mempool error: {err}")
            try:
                self.ws.close()
            except Exception:
                pass
            time.sleep(10)

    def on_close(self, ws, code, msg):
        log(f"Mempool closed {code} {msg}")

    def on_ping(self, ws, message):
        ws.send(message, websocket.ABNF.OPCODE_PONG)

    def shutdown(self):
        if self.ws:
            self.ws.close()

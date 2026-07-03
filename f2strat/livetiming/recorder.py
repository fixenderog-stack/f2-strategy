"""Recorder for the public F2/F3 live-timing feed.

The feed is classic ASP.NET SignalR 2.x (protocol 1.5) at:
    F2: https://ltss.fiaformula2.com/streaming
    F3: https://ltss.fiaformula3.com/streaming

Protocol (mirrors the official client, resources/f2_timing.js):
  1. GET  {base}/negotiate?clientProtocol=1.5&connectionData=[{"name":"Streaming"},...]
  2. WS   {base}/connect?transport=webSockets&... -> init frame {"C":..,"S":1,"M":[]}
  3. GET  {base}/start?...                        -> {"Response":"started"}
  4. send {"H":"Streaming","M":"JoinFeeds","A":[series, FEEDS],"I":1}
     send {"H":"Streaming","M":"GetData2","A":[series, SNAPSHOT_FEEDS],"I":2}
  5. record every received frame verbatim (JSONL), reconnect forever.

Every raw frame is preserved so the payload schema can be studied offline and
recordings can replay through the (future) normalizer as test fixtures.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import requests
import websockets

HOSTS = {
    "F2": "ltss.fiaformula2.com",
    "F3": "ltss.fiaformula3.com",
}

# Server push subscription + initial snapshot, as sent by the official client.
JOIN_FEEDS = ["data", "weather", "status", "time", "commentary", "racedetails"]
SNAPSHOT_FEEDS = [
    "data", "statsfeed", "weatherfeed", "sessionfeed",
    "trackfeed", "commentaryfeed", "timefeed", "racedetailsfeed",
]
# NOTE: this host registers ONLY the 'Streaming' hub (see /streaming/hubs);
# naming any other hub in connectionData makes /negotiate return HTTP 500.
CONNECTION_DATA = json.dumps([{"name": "Streaming"}], separators=(",", ":"))
CLIENT_PROTOCOL = "1.5"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) f2strat-recorder/0.1"


def _qs(params: dict) -> str:
    return urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


class Recorder:
    def __init__(self, series: str, out_dir: Path, probe: bool = False,
                 probe_seconds: float = 25.0):
        series = series.upper()
        if series not in HOSTS:
            raise ValueError(f"series must be one of {list(HOSTS)}")
        self.series = series
        self.base = f"https://{HOSTS[series]}/streaming"
        self.ws_base = f"wss://{HOSTS[series]}/streaming"
        self.out_dir = out_dir
        self.probe = probe
        self.probe_seconds = probe_seconds
        self.frames = 0
        self._fh = None
        self._path = None

    # ---------- output ----------

    def _open_log(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        self._path = self.out_dir / f"{self.series}_{stamp}.jsonl"
        self._fh = open(self._path, "a", encoding="utf-8")
        print(f"[recorder] writing {self._path}")

    def _log(self, kind: str, payload) -> None:
        line = json.dumps(
            {"ts": time.time(), "kind": kind, "payload": payload},
            ensure_ascii=False, separators=(",", ":"),
        )
        self._fh.write(line + "\n")
        self._fh.flush()

    # ---------- protocol ----------

    def _negotiate(self) -> dict:
        r = requests.get(
            f"{self.base}/negotiate",
            params={"clientProtocol": CLIENT_PROTOCOL, "connectionData": CONNECTION_DATA},
            headers={"User-Agent": UA},
            timeout=15,
        )
        r.raise_for_status()
        neg = r.json()
        if not neg.get("TryWebSockets", False):
            raise RuntimeError(f"server refuses WebSockets: {neg}")
        return neg

    def _start(self, token: str) -> dict:
        r = requests.get(
            f"{self.base}/start",
            params={
                "transport": "webSockets",
                "clientProtocol": CLIENT_PROTOCOL,
                "connectionToken": token,
                "connectionData": CONNECTION_DATA,
            },
            headers={"User-Agent": UA},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()

    async def _session(self) -> None:
        neg = self._negotiate()
        self._log("negotiate", neg)
        token = neg["ConnectionToken"]

        url = f"{self.ws_base}/connect?" + _qs({
            "transport": "webSockets",
            "clientProtocol": CLIENT_PROTOCOL,
            "connectionToken": token,
            "connectionData": CONNECTION_DATA,
        })
        # Server keepalive is neg["KeepAliveTimeout"] (s); treat 1.5x silence as dead.
        keepalive = float(neg.get("KeepAliveTimeout") or 20.0)
        silence_limit = max(30.0, keepalive * 1.5)

        async with websockets.connect(
            url, additional_headers={"User-Agent": UA}, max_size=2**24
        ) as ws:
            self._log("connected", {"url": url})
            print(f"[recorder] {self.series} websocket connected")

            # wait for init frame ({"S":1}) before /start, per protocol
            init_deadline = time.monotonic() + 15
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=15)
                self._on_frame(raw)
                try:
                    if json.loads(raw).get("S") == 1:
                        break
                except (json.JSONDecodeError, AttributeError):
                    pass
                if time.monotonic() > init_deadline:
                    raise RuntimeError("no init frame within 15s")

            started = self._start(token)
            self._log("start", started)

            await ws.send(json.dumps(
                {"H": "Streaming", "M": "JoinFeeds",
                 "A": [self.series, JOIN_FEEDS], "I": 1}))
            await ws.send(json.dumps(
                {"H": "Streaming", "M": "GetData2",
                 "A": [self.series, SNAPSHOT_FEEDS], "I": 2}))
            self._log("subscribed", {"join": JOIN_FEEDS, "snapshot": SNAPSHOT_FEEDS})

            probe_deadline = time.monotonic() + self.probe_seconds
            last_data = time.monotonic()
            last_hub = time.monotonic()
            # long-lived connections can silently lose their feed subscription
            # while keepalives keep flowing (observed: 14h F2 connection, zero
            # hub messages through a live F2 practice) -> force a clean
            # reconnect (fresh JoinFeeds + snapshot) if no hub traffic for
            # RESUB_AFTER. Reconnects are ~free; 45min keeps any subscription
            # young going into a session
            RESUB_AFTER = 45 * 60.0
            while True:
                if self.probe and time.monotonic() > probe_deadline:
                    print(f"[recorder] probe window over ({self.frames} frames)")
                    return
                timeout = 5.0 if self.probe else silence_limit
                if time.monotonic() - last_hub > RESUB_AFTER:
                    raise RuntimeError("no hub traffic for 45min - resubscribing")
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
                    last_data = time.monotonic()
                    if '"M":[{' in str(raw) or '"R":' in str(raw):
                        last_hub = time.monotonic()
                    self._on_frame(raw)
                except asyncio.TimeoutError:
                    if self.probe:
                        continue
                    if time.monotonic() - last_data > silence_limit:
                        raise RuntimeError(
                            f"no frames for {silence_limit:.0f}s, reconnecting")

    def _on_frame(self, raw) -> None:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        self.frames += 1
        self._log("frame", raw)
        if self.frames <= 5 or self.frames % 500 == 0:
            head = raw if len(raw) <= 220 else raw[:220] + "…"
            print(f"[recorder] frame {self.frames}: {head}")

    # ---------- run loop ----------

    async def run(self) -> None:
        self._open_log()
        backoff = 2.0
        try:
            while True:
                try:
                    await self._session()
                    if self.probe:
                        return
                    backoff = 2.0
                except (KeyboardInterrupt, asyncio.CancelledError):
                    raise
                except Exception as exc:  # noqa: BLE001 - recorder must survive anything
                    self._log("error", repr(exc))
                    print(f"[recorder] {exc!r} — reconnect in {backoff:.0f}s")
                    if self.probe:
                        raise
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 60.0)
        finally:
            self._log("closed", {"frames": self.frames})
            self._fh.close()
            print(f"[recorder] closed {self._path} ({self.frames} frames)")


def main(argv=None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="f2strat record",
                                description="Record the F2/F3 live-timing feed")
    p.add_argument("--series", default="F2", choices=["F2", "F3", "f2", "f3"])
    p.add_argument("--out", default="data/recordings", type=Path)
    p.add_argument("--probe", action="store_true",
                   help="connect, take the snapshot, listen ~25s, exit")
    args = p.parse_args(argv)

    rec = Recorder(args.series.upper(), args.out, probe=args.probe)
    try:
        asyncio.run(rec.run())
    except KeyboardInterrupt:
        print("[recorder] stopped by user")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

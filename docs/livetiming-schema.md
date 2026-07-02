# F2/F3 live-timing feed — payload schema (as observed)

Captured 2026-07-02 via `python -m f2strat record --probe` against `ltss.fiaformula2.com/streaming`.
The `GetData2` snapshot returned the FINAL state of the previous session (Spielberg Feature Race,
2026-06-28) — i.e. the snapshot persists between sessions, so schema work needs no live session.

## Transport
- Classic ASP.NET SignalR 2.3.0 (protocol 1.5), WebSockets offered, **no auth**.
- Hub: `Streaming` ONLY — putting any other hub name in `connectionData` → HTTP 500 on `/negotiate`.
- Subscribe: `JoinFeeds(series, ['data','weather','status','time','commentary','racedetails'])`
- Snapshot: `GetData2(series, ['data','statsfeed','weatherfeed','sessionfeed','trackfeed','commentaryfeed','timefeed','racedetailsfeed'])` → `{"R": {...}}`
- Series keys: `"F2"`, `"F3"` (F3 host: `ltss.fiaformula3.com`).
- Live pushes arrive as `{"M":[{"H":"Streaming","M":"<feedname>","A":[...]}]}` frames; keepalive = `{}`.
- Client events (from official JS): `datafeed(sentTime, lineNo, feed)`, `statsfeed`, `sessionfeed`,
  `trackfeed`, `weatherfeed(sentTime, key, value)`, `comment`, `timefeed(t0,freerun,value)`, `racedetailsfeed`.
  Delta shape of live `datafeed` pushes still to confirm at the next live session (recorder captures raw).

## Snapshot payloads (`R`)

- `data`: `[sentTime, {Series:"F2", Session:"Race", DataWithheld:0}, {lines}]`
  - `lines` = dict keyed by timing-screen line/racing number; each line:
    ```json
    {"Number":"8",
     "position":{"Show":1,"Value":"8"},
     "status":{"Retired":0,"InPit":0,"PitOut":0,"Stopped":0,"ts":"28/06/2026 08:24:08.418"},
     "driver":{"RacingNumber":"5","FullName":"Noel LEON","BroadcastName":"N LEON","TLA":"LEO"},
     "gap":{"Value":"+21.3"}, "interval":{"Value":"+0.6"},
     "laps":{"Value":"40"}, "pits":{"Value":"1"},
     "sectors":[{"OverallFastest":0,"PersonalFastest":0,"Stopped":0,"Id":"1","Value":"19.6"}, ...],
     "last":{"OverallFastest":0,"PersonalFastest":0,"Value":"1:21.472"},
     "best":{"Lap":"12","Value":"1:18.960"}}
    ```
  - NOTE: **no tyre-compound channel** (unlike F1). Compound must be inferred (start tyre rule,
    Pirelli nominations, stint pace signature) or entered manually race-day.
- `statsfeed`: `[sentTime, {num: {PersonalBestLapTime{Lap,Position,Value}, BestSectors[3]{Position,Id,Value}, BestSpeeds{FL,I1,I2,ST}{Position,Id,Value}}}]` — speed-trap ids: FL=finish line, I1/I2=intermediates, ST=speed trap.
- `racedetailsfeed`: `[sentTime, {Season:"Formula 2 2026", Round:"Round 6", Race:"Spielberg", Circuit:"Red Bull Ring", Country, CountryCode, Date, Session:"Feature Race"}]`
- `sessionfeed`: `[sentTime, {Value:"Finalised"}]` (session state; live values e.g. Started/Aborted/Finished/Finalised — enumerate at next live session)
- `trackfeed`: `[sentTime, {Value:"1", Message:"AllClear"}]` — track status; numeric codes to enumerate (expect F1-style: 1=AllClear, 2=Yellow, 4=SC, 5=Red, 6=VSC, 7=VSCEnding)
- `weatherfeed`: `[sentTime, {airtemp,humidity,pressure,rainfall,tracktemp,windspeed,winddir}]` (strings)
- `timefeed`: `[sentTime, freerun(bool), value]` — session clock
- `commentaryfeed`: list of commentary strings (rich: pole, compounds nominated, mandatory-stop mentions — parsable for compound intel, e.g. "Soft and Supersoft Pirelli tyres in action today with one mandatory stop")

## Strategy-relevant derivations
- Lap detection per driver: `laps.Value` increments; laptime = `last.Value` at increment.
- Pit events: `status.InPit`/`PitOut` transitions + `pits.Value` increment.
- Gap board: `gap` (to leader) + `interval` (to car ahead) directly; also derivable cumulative.
- SC/VSC: `trackfeed` transitions drive the pit-now advisor.
- Compound nominations: parse `commentaryfeed` ("Soft and Supersoft ... in action today").

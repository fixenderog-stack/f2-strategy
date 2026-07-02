# F2 Live Race Strategy Tool — Investigation & Build Plan

*Investigated 2026-07-02. Every regulation/data claim below was verified against a fetched primary source this day (FIA regs PDFs, live endpoint probes, GitHub). Confidence tags: [V]=verified, [L]=likely, [U]=unverified.*

## 1. What the tool does

A pit-wall app for FIA Formula 2: live gap board, tyre-degradation tracking, pit-window computation, undercut/overcut alerts, safety-car "pit now?" advisor, and competitor stint/pace analysis — running on a laptop during the session, fed by the official public live-timing feed.

## 2. The regulatory facts that shape the tool (2026 regs = 2025 on everything strategic) [V]

Sources: `resources/f2_2026_sporting.pdf` (V1 10-12-2025), `resources/f2_2025_sporting.pdf` (diffed — no strategy-relevant changes).

| Fact | Value | Strategy consequence |
|---|---|---|
| Weekend | FP 45' + Quali 30' (Fri), Sprint (Sat), Feature (Sun) | FP is the only deg-fitting session before the races |
| Sprint | ~120 km / 45' cap, NO mandatory stop, grid = reversed quali top-10, points 10-8-6-5-4-3-2-1 | Usually a no-stop race → tool focuses on tyre management + SC opportunism |
| Feature | ~170 km / 60' cap, points 25-18-…, +2 pole, +1 FL (top-10 only) | The strategy race |
| Mandatory stop (Feature, Art. 38.9) | ≥2 wheels changed; NOT before 6 laps completed; NOT under VSC (doesn't count); not last lap; +30 s if never served | Pit window opens lap 7; **a VSC stop does not clear the obligation** — encode this trap |
| Compounds (Art. 24.15) | Both dry specs mandatory unless wets used; DSQ otherwise | Two-compound stint planning like F1 |
| Allocation (Art. 24.1) | 5 dry sets (3 prime + 2 option; 3rd prime = quali-only unless a used prime returned) + 3 wet | Set-state tracking per competitor = real intel (who has a new set left) |
| Tyre warmers | PROHIBITED (Art. 24.2) | Cold out-laps: big out-lap penalty → undercut math differs from F1; model warm-up laps explicitly |
| Refuelling | None in races (Art. 30.2) | Fuel = pace curve term (~burn × sens), not a strategy lever |
| Pit lane | 60 km/h (Art. 22.9); crew ≤6+1, manual jacks (38.8) | Pit loss = track-specific; stationary time NOT in regs — derive from FIA pitstopsummary PDFs |
| SC (Art. 40.11) | Pits OPEN for tyre changes under SC; mandatory stop CAN be served under SC | **SC = the dominant cheap-stop lever**; the “pit now?” advisor is the tool's killer feature |
| VSC (Art. 41.4) | Pits open, but stop doesn't count as mandatory (38.9b); ECU delta per marshalling sector | VSC advisor must distinguish “cheap stop” from “mandatory cleared” |
| DRS (Art. 21.4) | F1-style, <1 s at detection, enabled lap 2 / post-SC | Overtaking/train model needs DRS windows |
| Penalties (39.4) | Not serviceable under SC/VSC; ≤2 line crossings | Affects rejoin predictions |
| Pirelli pool | Hard/Medium/Soft/Supersoft, 2 nominated per round + wet [V pirelli.com] | Per-round nominations from Pirelli press releases |

## 3. Data sources (the keystone finding)

1. **Live: `https://ltss.fiaformula2.com/streaming`** — classic ASP.NET SignalR 2.x hub, **public, no auth** (negotiate probed 200 today) [V]. Hub `Streaming`; subscribe `JoinFeeds('F2', ['data','weather','status','time','commentary','racedetails'])`; snapshot `GetData2('F2', [...feeds])`. F3 mirror: `ltss.fiaformula3.com`, `series='F3'` — same client covers both [V]. Client JS preserved at `resources/f2_timing.js`. Feed = timing-screen data (positions, laps, sectors, gaps, pit in/out, weather, track status); no car GPS/telemetry [L]. Payload field-schema unknown until we record a live session [U → Phase 0].
   - Working reference consumers (BORROW patterns, don't copy — unlicensed): `zabrodsk/pitlane-live` (`f2live.ts`), `Traxx186/race-control` (C#), `iebb/PixooLiveTiming` (`f2.py`).
   - Team-grade credentialed feed exists (HH Timing docs, `infopages.fomsystem.com`) — not accessible; ours is the public screen feed.
2. **Historical: FIA event timing PDF packs** — per session: history chart (lap-by-lap), sector analysis, **pitstopsummary** (per-stop durations → empirical pit loss), max speeds, classifications. Verified complete for Yas Marina 2025; publication historically patchy per event → per-event existence check. Parser prior art: `harningle/fia-doc` (F1, adaptable, PyMuPDF).
3. **Historical API: `motorsportstats.com/api/result-statistics`** — undocumented; returns F2 lap-chart JSON (needs browser UA; 403 otherwise) [V probed].
4. **Compounds/deg context: Pirelli press releases** per round (nominations + tyre analysis).
5. **Weather**: Open-Meteo — already integrated in kart-sim `weather.py` (reuse as-is).
6. FastF1 = F1-only (maintainer declined F2, issue #522); f1-dash, undercut-f1, MultiViewer = F1-only. Timing71's F2/F3 adapters live in a private npm package. → **the F2 ingest layer is ours to build** (it's small: one SignalR 1.5-protocol client).

**Legal**: fiaformula2.com ToS = personal, non-commercial use; no extraction/commercial exploitation. A private pit-wall tool sits in the same tolerated zone as FastF1/Timing71 do for F1. Anything commercial/redistributed → FIA data licence. Keep it personal.

## 4. Models & methods (all published — no invention needed)

Canonical stack = **Heilmeier et al. (TU Munich)** ×3 papers + `TUMFTM/race-simulation` (Python, LGPL-3.0, dormant since 2023 but complete) [V]:
- **Lap-wise race sim**: lap time = base + fuel-mass term + tyre-deg term + interactions. F1 reference values: sens ≈ 0.034 s/kg, burn ≈ 2 kg/lap (recalibrate for F2 from timing data).
- **Tyre deg**: linear/quad/cubic/log lap-time-vs-age per compound (`calc_tire_degradation.py`) + cold-tyre first-lap penalty (`t_add_coldtires`) — extra important in F2 (no warmers).
- **Live deg upgrade**: Bayesian state-space model (J. Sports Analytics 2026) — lap time = fuel + latent tyre pace, pit = state reset, skewed-t noise; beats AR(1); designed for real-time. This is the live-refit method.
- **Pit loss** = in-lap Δ + stationary + out-lap Δ, with separate reduced values under SC/VSC — derive per-track from history-chart + pitstopsummary PDFs.
- **SC/VSC modeling**: “ghost car” speed profile + per-track SC probability priors; Monte Carlo replays; pick strategies for **robustness of finish position**, not expected time (Heilmeier MDPI 2020).
- **Overtaking/traffic**: pace-delta threshold (`t_gap_overtake`), train spacing ~0.5 s, duel penalties, DRS window 1.0 s. Slipstream figures from Racelogic ebook (~0.2–0.25 s/straight at 7–10 lengths) as sanity anchors.
- **Undercut/overcut**: simulate both cars lap-wise around candidate stop laps; driver-specific in/out-lap execution deltas (Bentley guide) as inputs.
- **Free-track optimum**: quadratic program over stint lengths (`racesim_basic`) → seeds the candidate strategy set.
- RL strategy agents: REFERENCE only (≈5 s suboptimality vs MINLP over 1.5 h; needs per-race retraining — not worth it for a solo tool).
- Endurance-course method (spreadsheet, reverse-engineered): pit-window earliest/latest points, FCY break-even, linear-deg stint tables — the Excel-level sanity layer to keep alongside the sim (`resources/pre-event-strategy-spreadsheet.xlsx`, structure documented in `research/motorsportengineer-courses.md`).

Feature checklist to mimic (pro tools: Catapult RaceWatch, PACETEQ ONE TIMING, AWS F1 Insights): live gap board, pit-window bar per car, undercut-threat indicator, battle forecast (laps to striking distance), alternative-strategy what-ifs, SC-response advisor.

## 5. What we reuse from this machine

- **kart-sim** (`C:\Users\gaspa\kart-sim`): FastAPI+web dashboard shell, `weather.py` (Open-Meteo), `session.py` (deg-curve + ideal-lap logic — generalizes), `.xrk` ingest (for validating deg-fitting code on real data from `D:\RaceData`), Pacejka/tyre-preset patterns.
- **ChassisSim GP2 2011 model** (`D:\ChassisSimTechnologies`): closest local vehicle model if we ever need physical grounding; not required for the lap-wise tool.
- PDFs digested → heuristics encoded in `research/pdf-digests.md`.

## 6. Architecture

```
[SignalR client (F2/F3)] ──► [Recorder: raw frame log (replay = test fixture)]
        │                                 │
        ▼                                 ▼
[Normalizer → race state store]   [FIA PDF / motorsportstats loaders (historical)]
        │                                 │
        ▼                                 ▼
[Model layer]  deg fit (state-space live refit) · pit-loss table · SC priors
        │
        ▼
[Strategy engine]  lap-wise race sim (TUMFTM-style) · MC scenarios ·
   pit-window calc · undercut/overcut alerts · SC/VSC "pit now?" advisor
        │
        ▼
[FastAPI + web dashboard]  gap board · stint chart · deg curves ·
   competitor set-state · what-if buttons          (kart-sim shell pattern)
```

Python throughout; SignalR classic protocol 1.5 = one small websocket client (`signalrcore` won't do classic; hand-roll or use `signalr-client-py` pattern — the negotiate/connect handshake is documented in `resources/f2_timing.js`).

## 7. Build phases

- **Phase 0 — Record a live session (blocking, ~1 evening).** Minimal SignalR client → dump every raw frame of the next F2/F3 session (calendar: fiaformula2.com/Calendar; F3 sessions work for protocol testing too). Deliverable: frame log + payload schema doc. *Everything else designs against this.*
- **Phase 1 — Offline foundation (no live pressure).** FIA PDF parsers (history chart, sector analysis, pitstopsummary) → SQLite of 2025 season laps; fit per-track deg curves + pit-loss values + SC priors; port/adopt TUMFTM lap-wise sim with F2 params; validate by replaying 2025 Feature races (predicted vs actual strategy outcomes).
- **Phase 2 — Live pipeline.** Normalizer + state store off the recorded frames (replay-driven development); live gap board + stint tracker + competitor tyre-set ledger; dashboards on the kart-sim FastAPI/web pattern.
- **Phase 3 — Strategy engine live.** Pre-race: candidate strategies via `racesim_basic`-style optimum + MC robustness. In-race: rolling deg re-fit, pit-window bars, undercut/overcut alerts vs traffic, SC/VSC advisor (encodes: SC = cheap mandatory stop; VSC ≠ mandatory; 6-lap floor; rejoin-into-traffic prediction).
- **Phase 4 — Polish/extend.** Battle forecast, what-if buttons, wet-transition heuristics (crossover estimation), F3 mode (same feed shape), post-race strategy report.

Phase 1 needs no live sessions at all; Phases 2–3 develop against the Phase-0 recording, so between-round weeks are fully productive.

## 8. Watch list (course videos worth the time — account has them)

1. Race Strategy for Endurance Racing: 2.4.1–2.4.5 (spreadsheet build), 3.4–3.5 (free pit stop point, break-even), 7.2 + 7.7 (FCY/SC windows, in-race rules)
2. Tyre Performance Engineering: 6.1–6.3 (quali/race strategy, competitor analysis), 5.2 (thermal model)
3. Al Kamel Systems webinar (how pro timing feeds/screens are used on race day)
4. Performance Engineering in F1: "Race weekend work and analysis" module (live analysis/decisions/predictions workflow)

## 9. Open items / risks

- [U] Public `datafeed` payload schema — resolved by Phase 0 recording.
- [U] Typical F2 stationary time — derive from pitstopsummary PDFs (regs are silent).
- FIA PDF publication is patchy for some past events → per-event existence check, motorsportstats API as fallback.
- TUMFTM repo is Python-3.8-era: prefer importing concepts/re-implementing the lap-wise core (small) if deps rot; LGPL obligations only trigger on distribution.
- ToS: keep the tool personal/non-commercial unless a data licence is obtained.
- The academy account used for course extraction displays the name "Divya D" — flag in case that's not the expected account.

## 10. Research file map

- `research/motorsportengineer-courses.md` — course curricula + spreadsheet method
- `research/local-resources-inventory.md` — machine/D:\ assets
- `research/pdf-digests.md` — the two provided PDFs, distilled
- `resources/` — F2 2025+2026 sporting regs PDFs, livetiming client JS+HTML, strategy spreadsheet template

# Local resource inventory — F2 strategy tool (scanned 2026-07-02)

Nothing on disk is F2-specific; the value is a reusable sim/telemetry codebase, real deg-capable telemetry, and grounding literature.

## Top assets

1. **`C:\Users\gaspa\kart-sim`** — existing Python/FastAPI lap-time sim. Directly reusable modules:
   - `telemetry.py` (telemetry container + track reconstruction + validation), `tools/decode_xrk.py` + `characterize.py` (AiM `.xrk` decode via libxrk)
   - `session.py` — per-lap time, grip warm-up/**degradation curve over a run**, consistency, ideal lap from best sectors ← seed of the deg model
   - `tire.py` (Pacejka, load-sensitive μ), `tyres.py` (compound presets with grip factor + wear notes)
   - `weather.py` (Open-Meteo live weather, no key), `conditions.py`, `qss.py`, `sim.py`, `timeloss.py`, `optimize.py`
   - `server.py` + `web/` — FastAPI + single-page web UI shell to fork into the strategy dashboard
2. **`D:\RaceData`** — real AiM `.xrk` telemetry, 5 dated sessions 2023–2024 (KZ karts, multiple drivers; also TCR car data at Imola under `Datos Curso online MarlonKart 13F`). Cold (Dec) + warm (Jun) days → real deg/temperature-sensitivity data to exercise the deg-fitting pipeline.
3. **`D:\Chassis Sim bootcamp` + `D:\ChassisSimTechnologies\ChassisSim_v3_45`** — GT3/LMP2 race-engineering bootcamp material, `Simulation_Bootcamp_2022_rc.pdf`, real F3 MoTeC `.ld` data, and ready car models incl. **`Car_GP2 2011.ini`** (GP2 = F2 predecessor — closest local vehicle model), Excel setup calculators, MoTeC_Convert.exe.
4. **Tyre & data literature**: `D:\Libros\Race Car - Books\` Pacejka *Tyre and Vehicle Dynamics*, Milliken RCVD; `D:\Libros\Racing\Analysis_Techniques_for_Racecar_Data_Acquisition.pdf`, `Competition Car Data Logging`; `Downloads\05_Motorsport\Using Race Tyres 2024.pdf`, `Tyre notes 2016.pdf`, `Math_Channels_101_eng.pdf` (AiM math channels).
5. **`Downloads\05_Motorsport\AiM Sharing Demo\...FF1600 Silverstone RACE .xrk`** — a real car RACE stint for validating deg extraction; `GDP_Baseline_*.ld` MoTeC samples.

Also: iRacing install (`OneDrive - Brunel\Documents\iRacing`) with Formula A season JSONs — synthetic multi-car race data source for prototyping; `D:\All Chassis Newsletters.zip` (32 ChassisSim newsletters 2000-03); LMH/LMDH 2025 regs PDFs (endurance pit/stint rules, not F2).

## Gaps (must be net-new)
- No F2 Pirelli deg data → fit from timing data per event (FP sessions) + priors from published race analyses.
- No live-timing feed client anywhere on disk.
- No multi-car race simulation / pit-strategy logic (kart-sim is single-car).

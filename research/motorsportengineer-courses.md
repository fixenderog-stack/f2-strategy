# motorsportengineer.net — course material relevant to the F2 strategy tool

Extracted 2026-07-02 from the academy.motorsportengineer.net account (Thinkific; account display name "Divya D", login dd1866.dd@gmail.com). Lessons are Wistia videos WITHOUT captions — no text/transcripts extractable without downloading video + ASR. What was extracted: full curricula (below) + the course's calculation spreadsheet template (`../resources/pre-event-strategy-spreadsheet.xlsx`).

## Priority ranking for this project

1. **Race Strategy for Endurance Racing** (Davide De Russis) — the only dedicated strategy course. Watch order for the tool: Module 2 (2.4.1–2.4.5 spreadsheet build: input parameters → green-flag calcs → FCY/SC calcs → pit-window estimation), Module 3 (3.4 free pit stop point, 3.5 fuel break-even point), Module 7 (7.2 FCY/SC windows, 7.7 in-race "strategy rules").
2. **Introduction to Tyre Performance Engineering** — Module 6 "Tyre Strategy" (6.1 qualifying strategy, 6.2 race strategy, **6.3 competitor analysis**) + Module 5 (5.2 thermal tyre model). Direct input for the deg model + competitor pace estimation.
3. **Data Engineering in Formula 3** (Ralph Dale) — F3 = same Dallara/marshalling ecosystem as F2. Modules: sensors, logging rates, viewing data, systems pages. Background for the telemetry/timing ingestion side.
4. **Performance Engineering in F1** (Marc Ollé) — "Race weekend work and analysis" module: *in-session duties: install/safety checks, live analysis, decisions, predictions* — the workflow the tool must support. Final assignment ships MoTeC data + workbook downloads.
5. **Trackside Engineering in Formula E** — "Free Practice → Timing Feed" lesson + race energy management (lap-count management logic ≈ tyre-life management analogue).
6. **Race Engineering in LMP** — 6.1.2 Working with the driver: Race Strategy.
7. Webinars: **Race Day Success with Al Kamel Systems** (Al Kamel = pro timing provider — how pro timing feeds look), Tyre Performance Engineering webinar, LMP Race Engineering webinar.

## The strategy method encoded in the course spreadsheet (structure recovered from the blank template)

Sheet **Pre-event strategy**: inputs = green laptime, finish-line speed, FCY speed, pit lane speed, fuel consumption, BOP fuel tank, rig flow rate, circuit length, lap-by-the-pits, lap length delta, pit lane length, race duration → green-flag calcs = total race laps, race fuel needed, stint number, number of pit stops, last-stint length/time/fuel → **earliest point for penultimate/last pit stop at pit entry & pit exit** (= the pit window boundaries).

Sheet **Fuel break-even**: table Fuel(L) × [green fill time, FCY pit time] → FCY break-even point in litres, laps, and race time — i.e., "how much cheaper is a stop under FCY vs green" as a function of fuel taken.

Sheet **Tyre plan**: allocation-constrained set planning per session (ELMS example), with tyre degradation as a scalar s/lap input.

Sheet **Driving time strategy**: linear deg model — lap N+1 time = lap N time + deg_per_lap; stint tables built off it (green laptime + cumulative deg), stint length stretched against constraints.

**F2 translation**: no refuelling and no driver-time rules in F2, so the fuel sheets translate to: pit loss under green vs SC/VSC (the F2 "break-even" is track-position, not litres), and the deg-driven stint model + pit-window logic carry over directly.

## Full curricula (for reference)

### Race Strategy for Endurance Racing
- M1: what is race strategy / endurance vs sprint / nomenclature / sporting regs with real examples
- M2: pre-event strategy incl. BOP, track characterisation, spreadsheet build (inputs, estimating non-available parameters, green-flag calcs, FCY/SC calcs, pit-window estimation) + Download: spreadsheet
- M3: fuel-based strategy — types of strategies, fuel required for a weekend, free pit stop point, fuel break-even point
- M4: driver categorisation + tyre compounds — deg evaluation, inters/wets, pre-event tyre plan
- M5: driving-time-based strategy + stint planning
- M6: developing strategy in practice sessions
- M7: putting together — fuel vs driving time, FCY/SC windows, quali importance, tyre selection, extra variables, final plan, in-race strategy rules

### Introduction to Tyre Performance Engineering
- M1-M3: tyre anatomy, composition, temperature/pressure/grip/stiffness, contact patch, track surface characterisation, force-moment, slip/cornering stiffness
- M4: tyre testing (indoor/outdoor) + data acquisition
- M5: Magic Formula, thermal tyre model, modelling software
- **M6: Tyre Strategy — qualifying strategy, race strategy, competitor analysis (+ tyre data analysis assignment)**
- M7: pressures/camber/toe optimisation; M8: F1/MotoGP/FE tyres; M9-M10: industry/career

### Data Engineering in Formula 3
- Intro/tools (software, hardware) → How to generate data (F3 overview, sensors, calibration, logging rates & filtering) → How to view data (recommended pages, driver page & analysis, systems page, channels) → track testing → systems performance (engines, gearshift, control & radio)

### Performance Engineering in F1 (Marc Ollé)
- Sensors and vehicle model (telemetry, data reconstruction) → pre-event setup & simulation (car setup, maps, brakes, **fuel load**, LTS & DIL) → **race weekend work: in-session duties — live analysis, decisions, predictions** → post-event (predictions vs measurements, driver analysis) → balance/aero/ride analysis → MoTeC assignment (data + workbook downloads available in-course)

### Trackside Engineering in Formula E
- Pre-event: power & energy laps, energy management, lap zero → FP: **timing feed**, driver information, lap distribution → race: total laps management, energy management, attack mode → post: race pace analysis

### Race Engineering in LMP
- Race engineer role/tools/car basics → M5 event prep/daily tasks → M6: working with driver (**6.1.2 race strategy**), data & performance analysis, setup, simulations

### Also enrolled (not strategy-relevant): Vehicle Dynamics in F1, VD Modelling & Simulation (MATLAB/Simulink, Pacejka, bicycle model — useful if we ever go physical-model route), Aero courses ×4, Composite Design, Intro Race Car Aero, Numerical Methods CFD, Project Management in F1, R&D in F1, Partnership Marketing, Careers guide, ChassisSim Lap-Time Simulation, Test Driving webinar, MCAP Batch 1, Recruitment webinar.

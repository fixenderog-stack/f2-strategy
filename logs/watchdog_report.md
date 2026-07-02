## 2026-07-02 23:58 (Europe/Madrid) — watchdog run

1. Recorders alive: OK — F2 pid 33336, F3 pid 41648 (both started 23:32).
2. Recordings healthy: OK — F2_20260702_213236Z.jsonl / F3_20260702_213237Z.jsonl, 159 lines each, keepalive frames current to ~now, no error loops.
3. Scheduled tasks: OK — "F2Strat Recorders" and "F2Strat AutoUpdate" both Last Result 0.
4. auto_update log: OK — last run 23:33 "no change / run complete", no FAIL/traceback.
5. Calendar artifacts: N/A — first deadline is Fri 2026-07-03 20:00 (fp-silverstone), nothing due yet.
6. Site up: OK — https://f2strat.vercel.app → 200.

FIXED (harness, not pipeline): watchdog.ps1 passed the prompt as a native arg; PS 5.1 truncated it at the first embedded double-quote ("F2Strat Recorders"), so headless runs received 700 of 3160 chars (reproduced with argv dump). Patched to a quote-free prompt telling claude to read tools\watchdog_prompt.md itself; verified arg passes intact, parse clean, committed.

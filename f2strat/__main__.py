"""CLI dispatch: python -m f2strat <command> [args]."""

import sys

COMMANDS = {
    "record": "record/probe the live-timing feed (f2strat.livetiming.recorder)",
    "fetch-pdfs": "discover + download FIA timing PDFs (f2strat.fia.download)",
    "build-db": "parse downloaded PDFs into the SQLite lap DB (f2strat.fia.build_db)",
    "fit": "fit deg curves + pit loss from the lap DB (f2strat.models.fit)",
    "sim": "run the race simulator / validation (f2strat.sim.race)",
    "replay": "lap-by-lap live-loop smoke test on a historical race (f2strat.sim.replay)",
    "viewer": "generate a self-contained HTML race-replay viewer (f2strat.viewer)",
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("usage: python -m f2strat <command> [args]\n\ncommands:")
        for name, desc in COMMANDS.items():
            print(f"  {name:<12} {desc}")
        return 0

    cmd, argv = sys.argv[1], sys.argv[2:]
    if cmd == "record":
        from f2strat.livetiming.recorder import main as run
    elif cmd == "fetch-pdfs":
        from f2strat.fia.download import main as run
    elif cmd == "build-db":
        from f2strat.fia.build_db import main as run
    elif cmd == "fit":
        from f2strat.models.fit import main as run
    elif cmd == "sim":
        from f2strat.sim.race import main as run
    elif cmd == "replay":
        from f2strat.sim.replay import main as run
    elif cmd == "viewer":
        from f2strat.viewer import main as run
    elif cmd == "rivals":
        from f2strat.rivals import main as run
    elif cmd == "sc-risk":
        from f2strat.models.scrisk import main as run
    elif cmd == "mc":
        from f2strat.sim.montecarlo import main as run
    elif cmd == "fp":
        from f2strat.fp import main as run
    elif cmd == "report":
        from f2strat.reports import main as run
    elif cmd == "live":
        from f2strat.live_advisor import main as run
    else:
        print(f"unknown command: {cmd}")
        return 2
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())

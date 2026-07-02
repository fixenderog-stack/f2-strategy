"""f2strat — live race strategy toolkit for the FIA Formula 2 championship.

Phases (see PLAN.md):
  0. Record the public live-timing SignalR feed (f2strat.livetiming)
  1. Offline foundation: FIA timing PDFs -> SQLite -> deg/pit-loss fits -> race sim
  2+. Live pipeline, strategy engine, dashboard.
"""

__version__ = "0.1.0"

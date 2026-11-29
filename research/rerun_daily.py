"""Rerun the four backtests that used Yahoo weekly bars, now on weekly bars built from daily closes
(decision 2026-11-29). Keeps each old result as <name>.weekly_old.json for comparison."""
import os, runpy, shutil, sys, traceback
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
for name in ("steven_backtest", "insider_backtest", "miners_backtest", "cot_backtest"):
    old = os.path.join(HERE, name + ".json")
    keep = os.path.join(HERE, name + ".weekly_old.json")
    if os.path.exists(old) and not os.path.exists(keep):
        shutil.copy(old, keep)
    print("=== running", name, flush=True)
    try:
        runpy.run_path(os.path.join(HERE, name + ".py"), run_name="__main__")
    except SystemExit:
        pass
    except Exception:
        traceback.print_exc()

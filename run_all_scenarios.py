#!/usr/bin/env python3

import os
import sys
import glob
import json
import time

from experiment import run_experiment

SCENARIOS_DIR = "scenarios"
RESULTS_DIR = "results"

def list_scenario_files(scenarios_dir=SCENARIOS_DIR):
    return sorted(glob.glob(os.path.join(scenarios_dir, "*.json")))

def already_done(scenario_path, results_dir=RESULTS_DIR):
    with open(scenario_path, 'r', encoding='utf-8') as f:
        scenario = json.load(f)
    metrics_path = os.path.join(results_dir, scenario["id"], "metrics.csv")
    return os.path.isfile(metrics_path) and os.path.getsize(metrics_path) > 0

def run_all(scenarios_dir=SCENARIOS_DIR, skip_existing=True, pause_between_s=5):
    scenario_files = list_scenario_files(scenarios_dir)
    if not scenario_files:
        print(f"[X] No scenario files found in {scenarios_dir}/")
        sys.exit(1)

    print(f"[*] Found {len(scenario_files)} scenario file(s).")

    for i, scenario_path in enumerate(scenario_files, 1):
        if skip_existing and already_done(scenario_path):
            print(f"[{i}/{len(scenario_files)}] SKIP (already has results): {scenario_path}")
            continue

        print(f"[{i}/{len(scenario_files)}] Running: {scenario_path}")
        try:
            run_experiment(scenario_path)
        except Exception as e:
            print(f"[X] Scenario {scenario_path} failed: {e}")

        os.system('sudo mn -c > /dev/null 2>&1')
        time.sleep(pause_between_s)

    print("[*] All scenarios processed.")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run experiment.py against every scenario in scenarios/")
    parser.add_argument("--scenarios-dir", default=SCENARIOS_DIR)
    parser.add_argument("--no-skip-existing", action="store_true",
                         help="Re-run scenarios even if results already exist")
    parser.add_argument("--pause", type=float, default=5.0,
                         help="Seconds to wait between scenarios (let OVS/Mininet settle)")
    args = parser.parse_args()

    run_all(args.scenarios_dir, skip_existing=not args.no_skip_existing, pause_between_s=args.pause)

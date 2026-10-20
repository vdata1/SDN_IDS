#!/usr/bin/env python3

import os
import sys
import csv
import glob
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

RESULTS_DIR = "results"
OUTPUT_DIR = "plots_all_scenarios"

REQUIRED_METRICS_COLUMNS = {"timestamp", "service_up", "response_time_ms",
                            "loss_pct", "throughput_Bps", "cpu_pct", "memory_kb"}

TIME_SERIES_METRICS = [
    ("response_time_ms", "Response Time (ms)"),
    ("service_up", "Service Available (1=up, 0=down)"),
    ("cpu_pct", "CPU Usage (%)"),
    ("memory_kb", "Memory (KB)"),
    ("loss_pct", "Packet Loss (%)"),
]


def load_scenario_dir(path):
    scenario_json = os.path.join(path, "scenario.json")
    metrics_csv = os.path.join(path, "metrics.csv")
    if not (os.path.isfile(scenario_json) and os.path.isfile(metrics_csv)):
        return None

    with open(scenario_json, encoding='utf-8') as f:
        scenario = json.load(f)

    with open(metrics_csv, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))

    if not rows or not REQUIRED_METRICS_COLUMNS.issubset(rows[0].keys()):
        print(f"[!] Skipping {path}: metrics.csv has an outdated/incompatible schema "
              f"(columns found: {list(rows[0].keys()) if rows else 'EMPTY'})")
        return None

    return scenario, rows


def collect_all(results_dir=RESULTS_DIR):
    entries = []
    for d in sorted(glob.glob(os.path.join(results_dir, "*"))):
        if not os.path.isdir(d):
            continue
        loaded = load_scenario_dir(d)
        if loaded is None:
            continue
        scenario, rows = loaded
        entries.append((scenario, rows))
    return entries


def plot_overlaid_timeseries(entries, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    cmap = plt.get_cmap("tab10")

    for metric_key, metric_label in TIME_SERIES_METRICS:
        fig, ax = plt.subplots(figsize=(8, 5))
        for i, (scenario, rows) in enumerate(entries):
            t = [float(r["timestamp"]) for r in rows]
            v = [float(r[metric_key]) for r in rows]
            label = f'{scenario["id"]} (c={scenario.get("num_connections", "?")}, ' \
                     f'srv={scenario.get("target_server", "?")})'
            ax.plot(t, v, marker='o', markersize=3, linewidth=1.3,
                    color=cmap(i % 10), label=label)

        ax.set_xlabel("Time since attack start (s)")
        ax.set_ylabel(metric_label)
        ax.set_title(f"All scenarios: {metric_label}")
        ax.legend(fontsize=7, frameon=False, ncol=1)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        out_path = os.path.join(output_dir, f"all_scenarios_{metric_key}.png")
        fig.savefig(out_path, dpi=160)
        plt.close(fig)
        print(f"[+] Saved {out_path}")


def plot_threshold_summary(entries, output_dir):
    os.makedirs(output_dir, exist_ok=True)

    summary = []
    for scenario, rows in entries:
        service_up_vals = [int(float(r["service_up"])) for r in rows]
        resp_vals = [float(r["response_time_ms"]) for r in rows if float(r["response_time_ms"]) > 0]
        pct_down = 100.0 * (1 - sum(service_up_vals) / len(service_up_vals)) if service_up_vals else None

        first_failure_t = None
        for r in rows:
            if int(float(r["service_up"])) == 0:
                first_failure_t = float(r["timestamp"])
                break

        summary.append({
            "id": scenario["id"],
            "num_connections": scenario.get("num_connections"),
            "target_server": scenario.get("target_server"),
            "attacker": scenario.get("attacker"),
            "pct_time_down": round(pct_down, 1) if pct_down is not None else None,
            "mean_response_ms": round(sum(resp_vals) / len(resp_vals), 1) if resp_vals else None,
            "first_failure_s": first_failure_t,
        })

    summary_csv = os.path.join(output_dir, "scenarios_summary.csv")
    with open(summary_csv, "w", newline="") as f:
        fieldnames = ["id", "num_connections", "target_server", "attacker",
                      "pct_time_down", "mean_response_ms", "first_failure_s"]
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in summary:
            w.writerow(row)
    print(f"[+] Saved {summary_csv}")

    plottable = [s for s in summary if isinstance(s["num_connections"], (int, float))]
    plottable.sort(key=lambda s: s["num_connections"])
    if not plottable:
        print("[!] No scenarios with numeric num_connections; skipping threshold chart.")
        return

    fig, ax = plt.subplots(figsize=(8, 5))
    x = [s["num_connections"] for s in plottable]
    y = [s["pct_time_down"] if s["pct_time_down"] is not None else 0 for s in plottable]
    colors = ["#C62828" if v >= 50 else "#2E7D32" for v in y]
    ax.bar(range(len(x)), y, color=colors)
    ax.set_xticks(range(len(x)))
    ax.set_xticklabels([f'{s["id"]}\n(c={s["num_connections"]})' for s in plottable],
                        rotation=45, ha="right", fontsize=8)
    ax.set_ylabel("% of samples with service DOWN")
    ax.set_title("Service downtime share per scenario (sorted by connection count)")
    ax.axhline(50, color="gray", linestyle="--", linewidth=1)
    fig.tight_layout()
    out_path = os.path.join(output_dir, "threshold_summary.png")
    fig.savefig(out_path, dpi=160)
    plt.close(fig)
    print(f"[+] Saved {out_path}")


if __name__ == "__main__":
    entries = collect_all(RESULTS_DIR)
    if not entries:
        print(f"[X] No valid scenario results found under {RESULTS_DIR}/ "
              f"(run run_all_scenarios.py first).")
        sys.exit(1)

    print(f"[*] Loaded {len(entries)} scenario result(s).")
    plot_overlaid_timeseries(entries, OUTPUT_DIR)
    plot_threshold_summary(entries, OUTPUT_DIR)
    print(f"[*] Done. Charts and summary CSV saved in ./{OUTPUT_DIR}/")

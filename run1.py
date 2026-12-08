#!/usr/bin/env python3
import argparse
from collections import Counter
import csv
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import time

SERVER_IP = "192.168.201.136"
SERVER_USER = "kali"
SERVER_CLEANUP_PATH = "/home/kali/cleanup.py"

MONITOR_IP = "192.168.201.138"
MONITOR_USER = "kali"
MONITOR_SCRIPT_PATH = "/home/kali/monitor.py"

ATTACKER_SCRIPT = "slowloris_attack.py"

RUNTIME_PORT = {
    "java": 8080,
    "python": 8080,
    "php": 8081,
    "nodejs": 8080,
    "deno": 8080,
    "bun": 8080,
}

RUNTIME_START_CMD = {
    "java": "java -jar /home/kali/vulnerable-java-server/target/vulnerable-server-1.0-SNAPSHOT.jar 8080",
    "python": "mkdir -p /tmp/py_empty_serve && cd /tmp/py_empty_serve && python3 /home/kali/httpserver.py 8080",
    "php": "php /home/kali/server.php 8081",
    "nodejs": "node /home/kali/vulnerable_server_nodejs.js",
    "deno": "deno run --allow-net /home/kali/vulnerable_server_deno.js",
    "bun": "bun run /home/kali/vulnerable_server_bun.js",
}

HEADER_INTERVAL = 8
RATE = 100
DURATION = 90
MONITOR_INTERVAL_MS = 10
MONITOR_TIMEOUT_SEC = 1.0
MONITOR_WORKERS = 300

CONNECTION_COUNTS = [4500, 4550, 4600, 4650, 4700]

RESULTS_ROOT = "results"
ROUND_CSV = os.path.join(RESULTS_ROOT, "round_metrics.csv")
SUMMARY_CSV = os.path.join(RESULTS_ROOT, "summary_stats.csv")

ROUND_HEADER = [
    "runtime", "num_connections", "round_num",
    "attempted", "connected", "closed_by_server", "send_errors",
    "connect_success_rate_pct", "total_probes", "total_failed",
    "overall_failure_pct", "timeout_count", "timeout_pct",
    "connect_error_count", "connect_error_pct", "other_fail_count", "other_fail_pct",
    "start_time", "end_time",
]

SUMMARY_HEADER = [
    "runtime", "num_connections", "rounds_count",
    "fail_pct_mean", "fail_pct_std",
    "timeout_pct_mean", "timeout_pct_std",
    "connect_error_pct_mean", "connect_error_pct_std",
    "connected_mean", "connected_std",
]


def ssh_to(user, host, remote_cmd):
    subprocess.run(["ssh", f"{user}@{host}", remote_cmd], check=True)


def scp_from(user, host, remote_path, local_path):
    subprocess.run(["scp", f"{user}@{host}:{remote_path}", local_path], check=True)


def wait_for_port(ip, port, tries=30):
    for _ in range(tries):
        try:
            with socket.create_connection((ip, port), timeout=1):
                return True
        except OSError:
            time.sleep(1)
    return False


def _mean_std(values):
    if not values:
        return 0.0, 0.0
    avg = sum(values) / len(values)
    if len(values) == 1:
        return round(avg, 2), 0.0
    var = sum((x - avg) ** 2 for x in values) / (len(values) - 1)
    return round(avg, 2), round(math.sqrt(var), 2)


def analyze_probe_csv(csv_path):
    reason_counts = Counter()
    total_probes = 0
    total_failed = 0

    if os.path.isfile(csv_path):
        with open(csv_path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                total_probes += 1
                up_val = str(row.get("up", "")).strip().lower()
                status_code = str(row.get("status_code", "")).strip()
                reason = (row.get("reason") or "").strip()

                if up_val in ("true", "1", "yes"):
                    is_up = True
                elif up_val in ("false", "0", "no"):
                    is_up = False
                else:
                    is_up = status_code.startswith("2") or status_code.startswith("3")

                if not is_up:
                    total_failed += 1
                    reason_counts[reason or "other"] += 1

    def pct(count):
        return round(100.0 * count / total_probes, 2) if total_probes else 0.0

    t_cnt = reason_counts.get("timeout", 0)
    ce_cnt = reason_counts.get("connect_error", 0)
    other_cnt = max(0, total_failed - t_cnt - ce_cnt)

    return {
        "total_probes": total_probes,
        "total_failed": total_failed,
        "overall_failure_pct": pct(total_failed),
        "timeout_count": t_cnt,
        "timeout_pct": pct(t_cnt),
        "connect_error_count": ce_cnt,
        "connect_error_pct": pct(ce_cnt),
        "other_fail_count": other_cnt,
        "other_fail_pct": pct(other_cnt),
    }


def append_round_row(runtime, n, round_num, results_dir, start_time, end_time):
    with open(os.path.join(results_dir, "attack_stats.json"), encoding="utf-8") as f:
        stats = json.load(f)

    metrics = analyze_probe_csv(os.path.join(results_dir, "monitor.csv"))

    row = [
        runtime, n, round_num,
        stats.get("attempted", 0),
        stats.get("connected", 0),
        stats.get("closed_by_server", 0),
        stats.get("send_errors", 0),
        stats.get("connect_success_rate_pct", 0.0),
        metrics["total_probes"],
        metrics["total_failed"],
        metrics["overall_failure_pct"],
        metrics["timeout_count"],
        metrics["timeout_pct"],
        metrics["connect_error_count"],
        metrics["connect_error_pct"],
        metrics["other_fail_count"],
        metrics["other_fail_pct"],
        start_time,
        end_time,
    ]

    with open(ROUND_CSV, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow(row)

    print(
        f"[DONE] runtime={runtime} conn={n} round={round_num} | "
        f"conn={stats.get('connected')}/{stats.get('attempted')} | "
        f"fail={metrics['overall_failure_pct']}% "
        f"(timeout={metrics['timeout_pct']}%, conn_err={metrics['connect_error_pct']}%, other={metrics['other_fail_pct']}%)",
        flush=True,
    )


def recompute_summary():
    if not os.path.isfile(ROUND_CSV):
        return

    grouped = {}
    with open(ROUND_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (row["runtime"], int(row["num_connections"]))
            grouped.setdefault(key, []).append(row)

    with open(SUMMARY_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(SUMMARY_HEADER)

        for (runtime, n), rows in sorted(grouped.items()):
            fail_m, fail_s = _mean_std([float(r["overall_failure_pct"]) for r in rows])
            to_m, to_s = _mean_std([float(r["timeout_pct"]) for r in rows])
            ce_m, ce_s = _mean_std([float(r["connect_error_pct"]) for r in rows])
            conn_m, conn_s = _mean_std([float(r["connected"]) for r in rows])

            writer.writerow([
                runtime, n, len(rows),
                fail_m, fail_s,
                to_m, to_s,
                ce_m, ce_s,
                conn_m, conn_s,
            ])


def print_table(csv_path):
    if not os.path.isfile(csv_path):
        return
    print(f"\n--- {csv_path} ---")
    if shutil.which("column"):
        subprocess.run(["column", "-s,", "-t", csv_path])
    else:
        with open(csv_path, encoding="utf-8") as f:
            print(f.read(), end="")


def run_single_round(runtime, n, round_num):
    target_port = RUNTIME_PORT[runtime]
    target_url = f"http://{SERVER_IP}:{target_port}/"
    server_start_cmd = (
        f"nohup bash -c '{RUNTIME_START_CMD[runtime]}' "
        f"> /home/kali/server.log 2>&1 < /dev/null &"
    )

    results_dir = os.path.join(RESULTS_ROOT, runtime, f"c{n}", f"round_{round_num}")
    os.makedirs(results_dir, exist_ok=True)

    remote_csv = f"/tmp/monitor_{runtime}_{n}_r{round_num}.csv"
    local_csv = os.path.join(results_dir, "monitor.csv")

    ssh_to(SERVER_USER, SERVER_IP, f"sudo {SERVER_CLEANUP_PATH} --wait-timewait")
    ssh_to(SERVER_USER, SERVER_IP, server_start_cmd)

    if not wait_for_port(SERVER_IP, target_port):
        print(f"{runtime} c={n} round={round_num}: server never came up, skipping.", file=sys.stderr, flush=True)
        return

    interval_sec = MONITOR_INTERVAL_MS / 1000.0
    num_checks = int(DURATION / interval_sec)

    start_time = time.strftime("%Y-%m-%d %H:%M:%S %Z")

    remote_monitor_cmd = (
        f"python3 {MONITOR_SCRIPT_PATH} "
        f"--url {target_url} "
        f"--num-checks {num_checks} "
        f"--interval {interval_sec} "
        f"--timeout {MONITOR_TIMEOUT_SEC} "
        f"--workers {MONITOR_WORKERS} "
        f"--out-csv {remote_csv}"
    )

    with open(os.path.join(results_dir, "attack_stats.json"), "w", encoding="utf-8") as attack_out:
        attack_proc = subprocess.Popen(
            [
                "python3", ATTACKER_SCRIPT,
                "--target-ip", SERVER_IP,
                "--target-port", str(target_port),
                "--num-connections", str(n),
                "--header-interval", str(HEADER_INTERVAL),
                "--rate", str(RATE),
                "--duration", str(DURATION),
                "--quiet",
            ],
            stdout=attack_out,
        )

        monitor_proc = subprocess.Popen(
            ["ssh", f"{MONITOR_USER}@{MONITOR_IP}", remote_monitor_cmd],
        )

        attack_proc.wait()
        monitor_proc.wait()

    end_time = time.strftime("%Y-%m-%d %H:%M:%S %Z")

    scp_from(MONITOR_USER, MONITOR_IP, remote_csv, local_csv)

    append_round_row(runtime, n, round_num, results_dir, start_time, end_time)
    recompute_summary()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", help="Runtime name or 'all'")
    parser.add_argument("--rounds", type=int, default=3, help="Number of rounds per (runtime, connections)")
    parser.add_argument("--connections", type=int, nargs="+", default=CONNECTION_COUNTS,
                        help="List of connection counts to test")
    args = parser.parse_args()

    if args.runtime == "all":
        runtimes = list(RUNTIME_PORT.keys())
    elif args.runtime in RUNTIME_PORT:
        runtimes = [args.runtime]
    else:
        valid = " ".join(["all"] + list(RUNTIME_PORT.keys()))
        print(f"Unknown runtime '{args.runtime}'. Valid: {valid}", file=sys.stderr)
        sys.exit(1)

    os.makedirs(RESULTS_ROOT, exist_ok=True)
    if not os.path.isfile(ROUND_CSV):
        with open(ROUND_CSV, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(ROUND_HEADER)

    for rt in runtimes:
        for n in args.connections:
            for r in range(1, args.rounds + 1):
                run_single_round(rt, n, r)

    recompute_summary()
    print_table(SUMMARY_CSV)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        print(f"Command failed: {e}", file=sys.stderr)
        sys.exit(1)

#!/usr/bin/env python3
import argparse
import csv
import json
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
MONITOR_WORKERS = 300
MONITOR_TIMEOUT_SEC = 5.0

CONNECTION_COUNTS = [4500, 4550, 4600, 4650, 4700]

SUMMARY_CSV = "results/summary.csv"
SUMMARY_HEADER = [
    "runtime", "num_connections", "attempted", "connected", "closed_by_server",
    "send_errors", "connect_success_rate_pct", "monitor_overall_failure_pct",
    "start_time", "end_time",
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


def compute_monitor_failure_pct(monitor_csv_path):
    total_probes = 0
    total_failed = 0
    with open(monitor_csv_path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            total_probes += 1
            is_up = str(row.get("up", "")).strip().lower() in ("true", "1", "yes")
            if not is_up:
                total_failed += 1
    return round(100.0 * total_failed / total_probes, 2) if total_probes else 0.0


def append_summary_row(runtime, n, results_dir, monitor_csv_path, start_time, end_time):
    with open(f"{results_dir}/attack_stats.json", encoding="utf-8") as f:
        stats = json.load(f)

    overall_failure_pct = compute_monitor_failure_pct(monitor_csv_path)

    with open(SUMMARY_CSV, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([
            runtime, n, stats["attempted"], stats["connected"], stats["closed_by_server"],
            stats["send_errors"], stats["connect_success_rate_pct"],
            overall_failure_pct, start_time, end_time,
        ])


def print_round_highlights(runtime, idx, total_rounds, n, results_dir, monitor_csv_path, start_time, end_time):
    with open(f"{results_dir}/attack_stats.json", encoding="utf-8") as f:
        stats = json.load(f)

    fail_pct = compute_monitor_failure_pct(monitor_csv_path)

    print(
        f"[DONE {idx}/{total_rounds}] runtime={runtime} | conn={n} | "
        f"connected={stats.get('connected')}/{stats.get('attempted')} "
        f"({stats.get('connect_success_rate_pct')}%) | "
        f"closed_by_srv={stats.get('closed_by_server')} | "
        f"send_err={stats.get('send_errors')} | "
        f"impact_fail={fail_pct}% | {start_time} -> {end_time}",
        flush=True,
    )


def print_summary_table():
    if shutil.which("column"):
        subprocess.run(["column", "-s,", "-t", SUMMARY_CSV])
    else:
        with open(SUMMARY_CSV, encoding="utf-8") as f:
            print(f.read(), end="")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime")
    args = parser.parse_args()

    if args.runtime not in RUNTIME_PORT:
        valid = " ".join(RUNTIME_PORT)
        print(f"Unknown runtime '{args.runtime}'. Valid: {valid}", file=sys.stderr)
        sys.exit(1)

    target_port = RUNTIME_PORT[args.runtime]
    server_start_cmd = (
        f"nohup bash -c '{RUNTIME_START_CMD[args.runtime]}' "
        f"> /home/kali/server.log 2>&1 < /dev/null &"
    )

    os.makedirs("results", exist_ok=True)
    if not os.path.isfile(SUMMARY_CSV):
        with open(SUMMARY_CSV, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(SUMMARY_HEADER)

    num_checks = max(1, int((DURATION * 1000) / MONITOR_INTERVAL_MS))
    interval_sec = MONITOR_INTERVAL_MS / 1000.0
    target_url = f"http://{SERVER_IP}:{target_port}/"

    total_rounds = len(CONNECTION_COUNTS)
    for idx, n in enumerate(CONNECTION_COUNTS, start=1):
        label = f"c{n}"
        results_dir = f"results/{args.runtime}/{label}"
        os.makedirs(results_dir, exist_ok=True)

        remote_csv = f"/tmp/monitor_{args.runtime}_{n}.csv"
        local_csv = f"{results_dir}/monitor_probes.csv"

        ssh_to(SERVER_USER, SERVER_IP, f"sudo {SERVER_CLEANUP_PATH} --wait-timewait")

        max_start_attempts = 3
        started = False
        for attempt in range(1, max_start_attempts + 1):
            ssh_to(SERVER_USER, SERVER_IP, server_start_cmd)
            if wait_for_port(SERVER_IP, target_port):
                started = True
                break
            print(f"{args.runtime} {n}: server didn't come up (attempt {attempt}/{max_start_attempts}).",
                  file=sys.stderr, flush=True)
            try:
                subprocess.run(
                    ["ssh", f"{SERVER_USER}@{SERVER_IP}", "tail -n 50 /home/kali/server.log"],
                    check=False,
                )
            except Exception as e:
                print(f"  (couldn't fetch server.log: {e})", file=sys.stderr)
            try:
                subprocess.run(
                    ["ssh", f"{SERVER_USER}@{SERVER_IP}",
                     f"sudo ss -tlnp | grep ':{target_port} '; "
                     f"sudo lsof -i :{target_port} 2>/dev/null"],
                    check=False,
                )
            except Exception as e:
                print(f"  (couldn't inspect port {target_port}: {e})", file=sys.stderr)
            if attempt < max_start_attempts:
                ssh_to(SERVER_USER, SERVER_IP, f"sudo {SERVER_CLEANUP_PATH} --wait-timewait")

        if not started:
            print(f"{args.runtime} {n}: server never came up after {max_start_attempts} attempts, skipping.",
                  file=sys.stderr, flush=True)
            continue

        start_time = time.strftime("%Y-%m-%d %H:%M:%S %Z")

        remote_monitor_cmd = (
            f"python3 {MONITOR_SCRIPT_PATH} "
            f"--url {target_url} "
            f"--num-checks {num_checks} "
            f"--interval {interval_sec} "
            f"--timeout {MONITOR_TIMEOUT_SEC} "
            f"--workers {MONITOR_WORKERS} "
            f"--quiet-every 500 "
            f"--out-csv {remote_csv}"
        )

        with open(f"{results_dir}/attack_stats.json", "w", encoding="utf-8") as attack_out:
            attack_proc = subprocess.Popen(
                ["python3", ATTACKER_SCRIPT,
                 "--target-ip", SERVER_IP, "--target-port", str(target_port),
                 "--num-connections", str(n),
                 "--header-interval", str(HEADER_INTERVAL),
                 "--rate", str(RATE), "--duration", str(DURATION), "--quiet"],
                stdout=attack_out,
            )

            monitor_proc = subprocess.Popen(
                ["ssh", f"{MONITOR_USER}@{MONITOR_IP}", remote_monitor_cmd],
            )

            attack_proc.wait()
            monitor_proc.wait()

        end_time = time.strftime("%Y-%m-%d %H:%M:%S %Z")
        print(f"{args.runtime} {n}: {start_time} -> {end_time}", flush=True)

        scp_from(MONITOR_USER, MONITOR_IP, remote_csv, local_csv)

        append_summary_row(args.runtime, n, results_dir, local_csv, start_time, end_time)
        print_round_highlights(args.runtime, idx, total_rounds, n, results_dir, local_csv, start_time, end_time)

    print_summary_table()


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        print(f"Command failed: {e}", file=sys.stderr)
        sys.exit(1)

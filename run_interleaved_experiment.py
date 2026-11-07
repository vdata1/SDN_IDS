#!/usr/bin/env python3

import os
import csv
import time
import random
import datetime
import argparse

from mininet.log import setLogLevel, info

from mininet_topology import build_topology, teardown_topology
from servers import SERVERS, SERVER_TO_HOST, start_server, stop_server
from traffic import start_slowhttptest_attack, stop_slowhttptest_attack, validate_scenario
from metrics import collect_sample

CSV_FILE = "unified_results.csv"
RANDOM_SEED = 42
NUM_RUNS_PER_CONDITION = 15

ATTACKER_HOST = "h1"
ATTACK_NUM_CONNECTIONS = 4700  # calibrated from manual threshold testing: reliably crashes Java
                                # (stable-crash zone >=4625), while Python/PHP behavior is
                                # unaffected by -c beyond their connection plateaus (~1024 / ~4000)
ATTACK_HEADER_INTERVAL = 8
ATTACK_DURATION = 120
ATTACK_SETTLE_S = 115

FIELDNAMES = ["experiment_id", "server_type", "timestamp", "attack",
              "service_up", "response_time_ms", "loss_pct",
              "throughput_Bps", "cpu_pct", "memory_kb"]


def run_single_trial(server_type, attack, experiment_id):
    net, hosts = build_topology()
    attack_pid = None
    victim_pid = None

    try:
        victim_host_name = SERVER_TO_HOST[server_type]
        victim_host = hosts[victim_host_name]
        client_host = hosts['h3']
        attacker_host = hosts[ATTACKER_HOST]

        info(f"[*] Starting {server_type} server on {victim_host_name}...\n")
        max_wait = 15 if server_type == "java" else 10
        victim_pid, port = start_server(victim_host, server_type, max_wait=max_wait)

        if attack:
            scenario = {
                "id": f"interleaved_{experiment_id:04d}",
                "num_connections": ATTACK_NUM_CONNECTIONS,
                "header_interval": ATTACK_HEADER_INTERVAL,
                "duration": ATTACK_DURATION,
                "attacker": ATTACKER_HOST,
                "target_server": server_type,
            }
            info(f"[*] Launching slowhttptest attack from {ATTACKER_HOST} "
                 f"(c={ATTACK_NUM_CONNECTIONS}) against {victim_host_name}...\n")
            attack_pid = start_slowhttptest_attack(attacker_host, victim_host.IP(), port, scenario)
            info(f"[*] Letting attack saturate for {ATTACK_SETTLE_S}s before sampling...\n")
            time.sleep(ATTACK_SETTLE_S)

        timestamp = datetime.datetime.now().isoformat()
        sample = collect_sample(client_host, victim_host, victim_host.IP(), port, victim_pid)

        return {
            "experiment_id": f"{experiment_id:04d}",
            "server_type": server_type,
            "timestamp": timestamp,
            "attack": "true" if attack else "false",
            **sample
        }
    finally:
        if attack_pid:
            stop_slowhttptest_attack(hosts[ATTACKER_HOST], attack_pid)
        if victim_pid:
            stop_server(hosts[SERVER_TO_HOST[server_type]], victim_pid, server_type=server_type)
        teardown_topology(net)


def build_trial_plan(num_runs_per_condition, seed, conditions=(False, True)):
    plan = []
    for server_type in SERVERS:
        for attack in conditions:
            for rep in range(1, num_runs_per_condition + 1):
                plan.append((server_type, attack, rep))
    random.Random(seed).shuffle(plan)
    return plan


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description="Interleaved baseline+attack data collection."
    )
    parser.add_argument("--runs", type=int, default=NUM_RUNS_PER_CONDITION,
                         help="Independent trials per (server_type, condition) pair")
    parser.add_argument("--seed", type=int, default=RANDOM_SEED)
    parser.add_argument("--csv", default=CSV_FILE)
    parser.add_argument("--attack-connections", type=int, default=ATTACK_NUM_CONNECTIONS)
    parser.add_argument("--attack-header-interval", type=int, default=ATTACK_HEADER_INTERVAL)
    parser.add_argument("--attack-duration", type=int, default=ATTACK_DURATION)
    parser.add_argument("--attack-settle", type=int, default=ATTACK_SETTLE_S,
                         help="Seconds to let the attack run before the measurement "
                              "is taken (must be < attack-duration)")
    parser.add_argument("--batch-size", type=int, default=None,
                         help="Stop cleanly after this many trials in THIS run. "
                              "Rerun the exact same command to continue -- resume "
                              "logic picks up exactly where it left off.")
    parser.add_argument("--condition", choices=["both", "baseline", "attack"], default="both",
                         help="Which condition(s) to collect. 'attack' collects attack-only "
                              "trials (useful when a separate benign/baseline dataset already "
                              "exists and you just need matching attack rows to combine with it "
                              "afterwards). 'baseline' collects baseline-only. 'both' (default) "
                              "interleaves both conditions in one run, as before.")
    args = parser.parse_args()

    condition_map = {"both": (False, True), "baseline": (False,), "attack": (True,)}
    conditions = condition_map[args.condition]

    ATTACK_NUM_CONNECTIONS = args.attack_connections
    ATTACK_HEADER_INTERVAL = args.attack_header_interval
    ATTACK_DURATION = args.attack_duration
    ATTACK_SETTLE_S = args.attack_settle

    validate_scenario({
        "num_connections": ATTACK_NUM_CONNECTIONS,
        "header_interval": ATTACK_HEADER_INTERVAL,
        "duration": ATTACK_DURATION,
    })
    assert ATTACK_SETTLE_S < ATTACK_DURATION, "--attack-settle must be less than --attack-duration"

    setLogLevel('info')
    file_exists = os.path.isfile(args.csv)

    already_done = 0
    if file_exists:
        with open(args.csv, newline='') as f:
            already_done = sum(1 for _ in csv.DictReader(f))
        if already_done > 0:
            info(f"*** Found {already_done} existing row(s) in {args.csv} -- "
                 f"resuming from trial {already_done + 1} (same --runs/--seed required) ***\n")

    plan = build_trial_plan(args.runs, args.seed, conditions=conditions)
    remaining = list(enumerate(plan, start=1))[already_done:]

    if not remaining:
        info("*** Nothing left to do: all planned trials are already in the CSV. ***\n")

    if args.batch_size is not None:
        remaining = remaining[:args.batch_size]

    cond_desc = {"both": f"{args.runs} baseline + {args.runs} attack", "baseline": f"{args.runs} baseline", "attack": f"{args.runs} attack"}[args.condition]
    info(f"*** Collection: {len(plan)} trials total ({cond_desc} per server type), seed={args.seed} ***\n")
    info(f"*** Attack config: c={ATTACK_NUM_CONNECTIONS}, "
         f"header_interval={ATTACK_HEADER_INTERVAL}s, duration={ATTACK_DURATION}s, "
         f"settle={ATTACK_SETTLE_S}s ***\n")
    info("*** Make sure 'ryu-manager ryu.app.simple_switch_13' is already running on 127.0.0.1:6653 ***\n")

    completed_this_run = 0
    interrupted = False

    with open(args.csv, mode='a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()

        try:
            for idx, (server_type, attack, rep) in remaining:
                cond = "ATTACK" if attack else "baseline"
                info(f"[*] Trial {idx}/{len(plan)}: server={server_type} cond={cond} "
                     f"(repetition {rep}/{args.runs})...\n")
                try:
                    result = run_single_trial(server_type, attack, idx)
                except Exception as e:
                    info(f"[X] Trial {idx} ({server_type}, {cond}) failed: {e}\n")
                    continue

                writer.writerow(result)
                f.flush()
                info(f"[*] Recorded -> {result}\n")
                completed_this_run += 1
                time.sleep(1)
        except KeyboardInterrupt:
            interrupted = True
            info(f"\n*** Stopped by Ctrl+C after {completed_this_run} trial(s) this run. "
                 f"Already-written rows are saved. Rerun the same command to resume. ***\n")

    if interrupted:
        raise SystemExit(0)

    now_done = already_done + completed_this_run
    if args.batch_size is not None and now_done < len(plan):
        info(f"*** Batch complete: {completed_this_run} trial(s) done this run "
             f"({now_done}/{len(plan)} total). Rerun the exact same command to continue. ***\n")
    else:
        info(f"*** Interleaved collection complete. Saved to {args.csv} ***\n")

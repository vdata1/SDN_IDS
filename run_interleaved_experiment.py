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
ATTACK_NUM_CONNECTIONS = 500
ATTACK_HEADER_INTERVAL = 8
ATTACK_DURATION = 20
ATTACK_SETTLE_S = 12

FIELDNAMES = ["experiment_id", "server_type", "timestamp", "attack",
              "service_up", "response_time_ms", "loss_pct",
              "throughput_Bps", "cpu_pct", "memory_kb"]


def run_single_trial(server_type, attack, experiment_id):
    """
    One fully independent trial: fresh Mininet topology built, one
    condition measured (baseline OR attack), topology torn down.
    attack=False  -> identical to a plain baseline trial.
    attack=True   -> starts a real slowhttptest attack against the
                     victim, lets it run for ATTACK_SETTLE_S seconds so
                     it has actually saturated the server, then takes
                     the SAME kind of single snapshot measurement as a
                     baseline trial (so the two conditions are directly
                     comparable row-by-row, not different data shapes).
    """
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


def build_trial_plan(num_runs_per_condition, seed):
    """
    Every (server_type, attack True/False, repetition) combination,
    fully shuffled together. This is the interleaving: a 'python
    baseline' trial might run right after a 'java attack' trial, which
    might be followed by a 'php baseline' trial, etc. No block of
    all-baseline-then-all-attack, and no block of all-of-one-server-
    type-then-the-next. Any environment drift over the course of the
    whole session therefore affects baseline and attack trials (and
    all three server types) roughly equally instead of systematically
    favoring/penalizing whichever condition happens to run first/last.
    """
    plan = []
    for server_type in SERVERS:
        for attack in (False, True):
            for rep in range(1, num_runs_per_condition + 1):
                plan.append((server_type, attack, rep))
    random.Random(seed).shuffle(plan)
    return plan


if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description="Interleaved baseline+attack data collection: one unified, "
                    "randomly-ordered, fully-independent-trial dataset."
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
    args = parser.parse_args()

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

    plan = build_trial_plan(args.runs, args.seed)

    info(f"*** Interleaved baseline+attack collection: {len(plan)} trials total "
         f"({args.runs} baseline + {args.runs} attack per server type), seed={args.seed} ***\n")
    info(f"*** Attack config: c={ATTACK_NUM_CONNECTIONS}, "
         f"header_interval={ATTACK_HEADER_INTERVAL}s, duration={ATTACK_DURATION}s, "
         f"settle={ATTACK_SETTLE_S}s ***\n")
    info("*** Make sure 'ryu-manager ryu.app.simple_switch_13' is already running on 127.0.0.1:6653 ***\n")

    with open(args.csv, mode='a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()

        for idx, (server_type, attack, rep) in enumerate(plan, start=1):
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
            time.sleep(1)

    info(f"*** Interleaved collection complete. Saved to {args.csv} ***\n")

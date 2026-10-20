#!/usr/bin/env python3

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel, info
import time
import csv
import os
import random
import datetime
import argparse

from servers import SERVERS, TOPOLOGY_IPS, SERVER_TO_HOST, start_server, stop_server
from metrics import collect_sample

NUM_RUNS_PER_SERVER = 5000
CSV_FILE = "baseline_results.csv"
RANDOM_SEED = 42
FIELDNAMES = ["experiment_id", "server_type", "timestamp", "attack",
              "service_up", "response_time_ms", "loss_pct",
              "throughput_Bps", "cpu_pct", "memory_kb"]


def build_topology():
    net = Mininet(switch=OVSSwitch, controller=RemoteController, autoSetMacs=True)
    net.addController('c0', controller=RemoteController, ip='127.0.0.1', port=6653)
    s1 = net.addSwitch('s1', protocols='OpenFlow13')

    hosts = {}
    for name, ip in TOPOLOGY_IPS.items():
        hosts[name] = net.addHost(name, ip=ip)
        net.addLink(hosts[name], s1)

    net.start()
    loss = net.pingAll(timeout='2')
    if loss > 0:
        info(f"[!] Warning: pingAll reported {loss}% loss before this run started\n")

    return net, hosts


def teardown_topology(net):
    try:
        net.stop()
    except Exception as e:
        info(f"[!] Warning: net.stop() raised {e}\n")
    os.system('sudo mn -c > /dev/null 2>&1')


def run_single_baseline_trial(server_type, experiment_id):
    net, hosts = build_topology()

    try:
        victim_host_name = SERVER_TO_HOST[server_type]
        victim_host = hosts[victim_host_name]
        client_host = hosts['h3']

        info(f"[*] Starting {server_type} server on {victim_host_name}...\n")
        max_wait = 15 if server_type == "java" else 10
        pid, port = start_server(victim_host, server_type, max_wait=max_wait)

        try:
            timestamp = datetime.datetime.now().isoformat()
            sample = collect_sample(client_host, victim_host, victim_host.IP(), port, pid)
        finally:
            stop_server(victim_host, pid, server_type=server_type)

        return {
            "experiment_id": f"{experiment_id:03d}",
            "server_type": server_type,
            "timestamp": timestamp,
            "attack": "false",
            **sample
        }
    finally:
        teardown_topology(net)


def build_trial_plan(num_runs_per_server, seed):
    plan = []
    for server_type in SERVERS:
        for i in range(1, num_runs_per_server + 1):
            plan.append((server_type, i))
    random.Random(seed).shuffle(plan)
    return plan


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Collect independent baseline trials (no attack)")
    parser.add_argument("--runs", type=int, default=NUM_RUNS_PER_SERVER,
                         help="Number of independent trials per server type")
    parser.add_argument("--seed", type=int, default=RANDOM_SEED,
                         help="Random seed controlling trial order (for reproducibility)")
    parser.add_argument("--csv", default=CSV_FILE, help="Output CSV path")
    args = parser.parse_args()

    setLogLevel('info')

    file_exists = os.path.isfile(args.csv)

    already_done = 0
    if file_exists:
        with open(args.csv, newline='') as f:
            already_done = sum(1 for _ in csv.DictReader(f))
        if already_done > 0:
            info(f"*** Found {already_done} existing row(s) in {args.csv} -- "
                 f"resuming from trial {already_done + 1} (same --runs/--seed required) ***\n")

    info("*** Starting Baseline Collection (no attack) across python/php/java servers ***\n")
    info("*** Make sure 'ryu-manager ryu.app.simple_switch_13' is already running on 127.0.0.1:6653 ***\n")
    info(f"*** {args.runs} independent trial(s) per server, random order, seed={args.seed} ***\n")

    plan = build_trial_plan(args.runs, args.seed)
    remaining = list(enumerate(plan, start=1))[already_done:]

    if not remaining:
        info("*** Nothing left to do: all planned trials are already in the CSV. ***\n")

    with open(args.csv, mode='a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if not file_exists:
            writer.writeheader()

        for idx, (server_type, rep) in remaining:
            info(f"[*] Trial {idx}/{len(plan)}: server={server_type} "
                 f"(repetition {rep}/{args.runs})...\n")
            try:
                result = run_single_baseline_trial(server_type, idx)
            except Exception as e:
                info(f"[X] Trial {idx} ({server_type}) failed: {e}\n")
                continue

            writer.writerow(result)
            f.flush()
            info(f"[*] Recorded -> {result}\n")
            time.sleep(1)

    info(f"*** Baseline collection complete. Saved to {args.csv} ***\n")

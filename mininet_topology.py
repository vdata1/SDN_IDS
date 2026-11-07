#!/usr/bin/env python3

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel, info
import time
import csv
import os
import random
import datetime

from servers import SERVERS, TOPOLOGY_IPS, SERVER_TO_HOST, start_server, stop_server
from metrics import collect_sample

NUM_RUNS_PER_SERVER = 1000
RANDOM_SEED = 42
CSV_FILE = "baseline_results.csv"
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
        info(f"[!] Warning: pingAll reported {loss}% loss before baseline collection started\n")

    return net, hosts


def teardown_topology(net):
    try:
        net.stop()
    except Exception as e:
        info(f"[!] Warning: net.stop() raised {e}\n")
    os.system('sudo mn -c > /dev/null 2>&1')


def run_baseline_for_server(net, hosts, server_type, experiment_id):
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
        "experiment_id": f"{experiment_id:04d}",
        "server_type": server_type,
        "timestamp": timestamp,
        "attack": "false",
        **sample
    }


def build_trial_plan(num_runs_per_server, seed):
    """
    One (server_type, repetition_index) pair per trial, shuffled into
    random order so the three server types are interleaved in time
    instead of running as three separate hour-long blocks. This spreads
    any time-based drift (VM warm-up, resource creep over a long run)
    evenly across all three server types instead of letting it fall
    entirely on whichever one happens to run last/first.
    """
    plan = []
    for server_type in SERVERS:
        for i in range(1, num_runs_per_server + 1):
            plan.append((server_type, i))
    random.Random(seed).shuffle(plan)
    return plan


if __name__ == '__main__':
    setLogLevel('info')

    file_exists = os.path.isfile(CSV_FILE)

    already_done = 0
    if file_exists:
        with open(CSV_FILE, newline='') as f:
            already_done = sum(1 for _ in csv.DictReader(f))
        if already_done > 0:
            info(f"*** Found {already_done} existing row(s) in {CSV_FILE} -- "
                 f"resuming from trial {already_done + 1} (same NUM_RUNS_PER_SERVER/RANDOM_SEED required) ***\n")

    info("*** Starting Baseline Collection (no attack) across python/php/java servers ***\n")
    info("*** Make sure 'ryu-manager ryu.app.simple_switch_13' is already running on 127.0.0.1:6653 ***\n")

    plan = build_trial_plan(NUM_RUNS_PER_SERVER, RANDOM_SEED)
    remaining = list(enumerate(plan, start=1))[already_done:]

    if not remaining:
        info("*** Nothing left to do: all planned trials are already in the CSV. ***\n")

    net, hosts = build_topology()

    try:
        with open(CSV_FILE, mode='a', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            if not file_exists:
                writer.writeheader()

            for idx, (server_type, rep) in remaining:
                info(f"[*] Trial {idx}/{len(plan)}: server={server_type} "
                     f"(repetition {rep}/{NUM_RUNS_PER_SERVER})...\n")
                try:
                    result = run_baseline_for_server(net, hosts, server_type, idx)
                except Exception as e:
                    info(f"[X] Trial {idx} ({server_type}) failed: {e}\n")
                    continue
                writer.writerow(result)
                f.flush()
                info(f"[*] Recorded -> {result}\n")
                time.sleep(0.5)
    finally:
        teardown_topology(net)

    info(f"*** Baseline collection complete. Saved to {CSV_FILE} ***\n")

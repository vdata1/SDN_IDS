import json
import os
import re
import signal
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

ATTACK_TYPES = ("slowloris", "slowread", "slowpost")

ATTACK_SCRIPTS = {
    "slowloris": os.path.join(SCRIPT_DIR, "slowloris_attacker.py"),
    "slowread": os.path.join(SCRIPT_DIR, "slowread_attacker.py"),
    "slowpost": os.path.join(SCRIPT_DIR, "slowpost_attacker.py"),
}

MAX_DURATION = 300
MIN_DURATION = 5
MAX_CONNECTIONS = 5000

MIN_CONNECTIONS = 1
MIN_RATE = 1
MAX_RATE = 200
MIN_HEADER_INTERVAL = 1
MAX_HEADER_INTERVAL = 30
MAX_SOURCES = 2

def _require(cond, message):
    if not cond:
        raise ValueError(f"[!] Safety Error: {message}")

def _validate_common(scenario):
    duration = scenario.get("duration", scenario.get("duration_s"))
    _require(duration is not None, "duration (or duration_s) is required")
    _require(MIN_DURATION <= duration <= MAX_DURATION,
              f"duration {duration}s outside [{MIN_DURATION}, {MAX_DURATION}]")

    num_connections = scenario.get("num_connections", 0)
    _require(MIN_CONNECTIONS <= num_connections <= MAX_CONNECTIONS,
              f"num_connections {num_connections} outside [{MIN_CONNECTIONS}, {MAX_CONNECTIONS}]")

    rate = scenario.get("rate", 50)
    _require(MIN_RATE <= rate <= MAX_RATE,
              f"rate {rate} outside [{MIN_RATE}, {MAX_RATE}]")

    attacker = scenario.get("attacker")
    attacker_list = attacker if isinstance(attacker, list) else [attacker]
    _require(len(attacker_list) <= MAX_SOURCES,
              f"{len(attacker_list)} simultaneous attacker(s) requested, "
              f"MAX_SOURCES={MAX_SOURCES}. See the project's multi-attacker "
              f"validity rules: >1 simultaneous Fandango-driven learner (or "
              f"learner+non-constant attacker) invalidates the hill-climbing "
              f"search during the LEARNING phase. Multiple attackers are only "
              f"valid in a separate, later VALIDATION phase after parameters "
              f"have converged.")

    attack_type = scenario.get("attack_type", "slowloris")
    _require(attack_type in ATTACK_TYPES,
              f"attack_type {attack_type!r} not in {ATTACK_TYPES}")

    return attack_type

def _validate_slowloris(scenario):
    header_interval = scenario.get("header_interval", 10)
    _require(MIN_HEADER_INTERVAL <= header_interval <= MAX_HEADER_INTERVAL,
              f"header_interval {header_interval}s outside "
              f"[{MIN_HEADER_INTERVAL}, {MAX_HEADER_INTERVAL}]")

def _validate_slowread(scenario):
    window_size = scenario.get("window_size", 32)
    _require(window_size >= 1, "window_size must be >= 1")
    read_interval = scenario.get("read_interval", 5)
    _require(MIN_HEADER_INTERVAL <= read_interval <= MAX_HEADER_INTERVAL,
              f"read_interval {read_interval}s outside "
              f"[{MIN_HEADER_INTERVAL}, {MAX_HEADER_INTERVAL}]")

def _validate_slowpost(scenario):
    content_length = scenario.get("content_length", 1_000_000)
    _require(content_length >= 1000, "content_length should be large (>= 1000 bytes)")
    chunk_interval = scenario.get("chunk_interval", 10)
    _require(MIN_HEADER_INTERVAL <= chunk_interval <= MAX_HEADER_INTERVAL,
              f"chunk_interval {chunk_interval}s outside "
              f"[{MIN_HEADER_INTERVAL}, {MAX_HEADER_INTERVAL}]")

_PER_TYPE_VALIDATORS = {
    "slowloris": _validate_slowloris,
    "slowread": _validate_slowread,
    "slowpost": _validate_slowpost,
}

def validate_scenario(scenario):
    attack_type = _validate_common(scenario)
    _PER_TYPE_VALIDATORS[attack_type](scenario)
    print(f"[*] Scenario passed safety limits verification (attack_type={attack_type}).")
    return attack_type

def _build_cli_args(attack_type, victim_ip, target_port, scenario, duration):
    headers = scenario.get("headers")
    args = [
        "python3", ATTACK_SCRIPTS[attack_type],
        "--target-ip", victim_ip,
        "--target-port", str(target_port),
        "--num-connections", str(scenario.get("num_connections", 150)),
        "--rate", str(scenario.get("rate", 50)),
        "--duration", str(duration),
        "--quiet",
    ]
    if headers:
        args += ["--headers-json", json.dumps(headers)]

    if attack_type == "slowloris":
        args += ["--header-interval", str(scenario.get("header_interval", 10))]
    elif attack_type == "slowread":
        args += ["--window-size", str(scenario.get("window_size", 32)),
                  "--read-interval", str(scenario.get("read_interval", 5)),
                  "--read-chunk-size", str(scenario.get("read_chunk_size", 1)),
                  "--path", scenario.get("path", "/")]
    elif attack_type == "slowpost":
        args += ["--content-length", str(scenario.get("content_length", 1_000_000)),
                  "--chunk-interval", str(scenario.get("chunk_interval", 10)),
                  "--chunk-size", str(scenario.get("chunk_size", 1)),
                  "--path", scenario.get("path", "/")]
    return args

def start_attack(attacker_host, victim_ip, target_port, scenario,
                  log_prefix="/tmp/attack"):
    attack_type = validate_scenario(scenario)
    duration = scenario.get("duration", scenario.get("duration_s"))

    args = _build_cli_args(attack_type, victim_ip, target_port, scenario, duration)
    cmd_str = " ".join(args)

    print(f"[*] Starting {attack_type} attack -> {victim_ip}:{target_port} "
          f"(c={scenario.get('num_connections')}, duration={duration}s)")

    attacker_host.cmd(f'{cmd_str} > {log_prefix}.log 2>&1 &')
    time.sleep(1)
    pid = attacker_host.cmd(
        f"pgrep -o -f '{os.path.basename(ATTACK_SCRIPTS[attack_type])}'"
    ).strip().split('\n')[0]

    if not pid:
        log = attacker_host.cmd(f'tail -n 20 {log_prefix}.log')
        raise RuntimeError(
            f"[!] Failed to start {attack_type} attack (no PID found). "
            f"Last log lines:\n{log}"
        )

    print(f"[*] {attack_type} attack running with PID {pid}")
    return pid

def stop_attack(attacker_host, pid, attack_type="slowloris"):
    if not pid:
        return
    attacker_host.cmd(f'kill -INT {pid} 2>/dev/null')
    time.sleep(2)
    attacker_host.cmd(f'kill -9 {pid} 2>/dev/null')
    script_name = os.path.basename(ATTACK_SCRIPTS.get(attack_type, ""))
    if script_name:
        attacker_host.cmd(f"pkill -9 -f '{script_name}' 2>/dev/null")
    print(f"[*] {attack_type} attack (PID {pid}) stopped.")

start_slowhttptest_attack = start_attack
stop_slowhttptest_attack = stop_attack

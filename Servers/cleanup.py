#!/usr/bin/env python3
import argparse
import os
import shutil
import signal
import subprocess
import sys
import time

import psutil

TIMEWAIT_MAX_WAIT_S = 70

SERVER_TARGETS = [
    ("vulnerable-server-1.0-SNAPSHOT.jar", ("java",)),
    ("httpserver.py", ("python", "python3")),
    ("server.php", ("php",)),
    ("vulnerable_server_nodejs.js", ("node",)),
    ("vulnerable_server_deno.js", ("deno",)),
    ("vulnerable_server_bun.js", ("bun",)),
]
ATTACK_FILENAMES = (
    "slowloris_attacker.py",
    "slowloris_attack.py",
    "slowread_attacker.py",
    "slowpost_attacker.py",
)
ATTACK_INTERPRETERS = ("python", "python3")

IGNORED_SUBSTRINGS = (
    "check_cpu_process.py",
    "check_memory_process.py",
    "/usr/local/nagios/",
)

SELF_PID = os.getpid()


def section(title):
    print()
    print("=" * 67)
    print(f"  {title}")
    print("=" * 67)


def run(description, action):
    print(f"+ {description}")
    action()


def require_root():
    if os.geteuid() != 0:
        print("ERROR: this script must be run as root (sudo).", file=sys.stderr)
        sys.exit(1)


def find_matches(filenames, interpreters):
    target_names = set(filenames if isinstance(filenames, (tuple, list, set)) else [filenames])
    matches = []
    for proc in psutil.process_iter(attrs=["pid", "cmdline"]):
        pid = proc.info.get("pid")
        if not pid or pid == SELF_PID:
            continue
        try:
            cmdline = proc.info.get("cmdline") or []
        except (TypeError, KeyError, psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if not cmdline:
            continue

        joined = " ".join(cmdline)
        if any(ignored in joined for ignored in IGNORED_SUBSTRINGS):
            continue

        exe = os.path.basename(cmdline[0])
        if not any(exe == interp or exe.startswith(interp) for interp in interpreters):
            continue

        basenames = {os.path.basename(arg) for arg in cmdline[1:]}
        if basenames & target_names:
            matches.append((pid, joined))
    return matches


def kill_pids(pids):
    if not pids:
        return

    def do_kill():
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        time.sleep(0.3)
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

        deadline = time.time() + 5.0
        remaining = set(pids)
        while remaining and time.time() < deadline:
            remaining = {p for p in remaining if psutil.pid_exists(p)}
            if remaining:
                time.sleep(0.2)
        if remaining:
            print(f"  WARNING: PIDs still present after SIGKILL: {sorted(remaining)}")
        time.sleep(1.0)
    run(f"kill -9 {' '.join(map(str, pids))}", do_kill)


def step_kill_servers():
    section("1) Killing leftover server processes (all ports)")
    killed_pids = set()
    found = False
    for filename, interpreters in SERVER_TARGETS:
        matches = find_matches(filename, interpreters)
        new_matches = [(pid, cmd) for pid, cmd in matches if pid not in killed_pids]
        if new_matches:
            found = True
            for pid, full_cmdline in new_matches:
                print(f"  matched '{filename}' -> PID {pid}: {full_cmdline}")
                killed_pids.add(pid)
            kill_pids([pid for pid, _ in new_matches])
    if not found:
        print("  no leftover server processes found.")

    attack_matches = find_matches(ATTACK_FILENAMES, ATTACK_INTERPRETERS)
    new_attack_matches = [(pid, cmd) for pid, cmd in attack_matches if pid not in killed_pids]
    if new_attack_matches:
        for pid, full_cmdline in new_attack_matches:
            print(f"  found leftover attack-script PID {pid}: {full_cmdline}")
            killed_pids.add(pid)
        kill_pids([pid for pid, _ in new_attack_matches])


def step_drop_caches():
    section("2) Dropping page cache / dentries / inodes")
    run("sync()", os.sync)

    def write_drop_caches():
        with open("/proc/sys/vm/drop_caches", "w") as f:
            f.write("3")

    run("echo 3 > /proc/sys/vm/drop_caches", write_drop_caches)

    print("  memory state after dropping caches:")
    subprocess.run(["free", "-h"], check=False)


def step_clear_swap(clear_swap):
    if not clear_swap:
        return
    section("2b) Clearing swap space")
    vm = psutil.virtual_memory()
    sm = psutil.swap_memory()
    if sm.used == 0:
        print("  swap is already 0B.")
        return

    needed_with_margin = sm.used + (128 * 1024 * 1024)
    if vm.available <= needed_with_margin:
        print(
            f"  skipping swapoff: available RAM ({vm.available // (1024**2)}Mi) "
            f"is too low to safely absorb used swap ({sm.used // (1024**2)}Mi)."
        )
        return

    def do_swap_reset():
        subprocess.run(["swapoff", "-a"], check=False)
        subprocess.run(["swapon", "-a"], check=False)

    run("swapoff -a && swapon -a", do_swap_reset)
    print("  memory state after resetting swap:")
    subprocess.run(["free", "-h"], check=False)


def count_timewait():
    conns = psutil.net_connections(kind="tcp")
    return sum(1 for c in conns if c.status == psutil.CONN_TIME_WAIT)


def step_timewait(wait_timewait):
    section("3) Checking TCP TIME_WAIT connections")
    count = count_timewait()
    print(f"  TIME_WAIT sockets currently: {count}")

    if count == 0:
        return

    if wait_timewait:
        print(f"  --wait-timewait set: waiting up to {TIMEWAIT_MAX_WAIT_S}s for them to drain...")
        waited = 0
        while waited < TIMEWAIT_MAX_WAIT_S:
            count = count_timewait()
            if count == 0:
                print(f"  drained after {waited}s.")
                return
            time.sleep(5)
            waited += 5
            print(f"  ...still {count} TIME_WAIT after {waited}s")
        print(f"  WARNING: still {count} TIME_WAIT sockets after {TIMEWAIT_MAX_WAIT_S}s -- continuing anyway.")
    else:
        print("  not waiting (pass --wait-timewait to block until these drain).")
        print("  these will not affect a DIFFERENT port/runtime, only a retry on the")
        print("  exact same (ip, port) tuple within the wait window -- usually safe")
        print("  to proceed if each runtime listens on its own port.")


def step_clear_ovs(ovs_bridge):
    if not ovs_bridge:
        return
    section(f"4) Clearing Open vSwitch flow tables on bridge '{ovs_bridge}'")
    if shutil.which("ovs-ofctl") is None:
        print("  ovs-ofctl not found -- skipping (not an SDN run?).")
        return

    def dump():
        subprocess.run(["ovs-ofctl", "dump-flows", ovs_bridge], check=False)

    def delete():
        subprocess.run(["ovs-ofctl", "del-flows", ovs_bridge], check=False)

    print("  flows before clearing:")
    run(f"ovs-ofctl dump-flows {ovs_bridge}", dump)
    run(f"ovs-ofctl del-flows {ovs_bridge}", delete)
    print("  flows after clearing:")
    run(f"ovs-ofctl dump-flows {ovs_bridge}", dump)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ovs-bridge", default="", metavar="BRIDGE")
    parser.add_argument("--wait-timewait", action="store_true")
    parser.add_argument("--no-clear-swap", action="store_true")
    args = parser.parse_args()

    require_root()
    print("cleanup.py starting")
    step_kill_servers()
    step_drop_caches()
    step_clear_swap(not args.no_clear_swap)
    step_timewait(args.wait_timewait)
    step_clear_ovs(args.ovs_bridge)
    print()
    print("cleanup.py done. Safe to start the next trial.")


if __name__ == "__main__":
    main()

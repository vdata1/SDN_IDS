#!/usr/bin/env bash

set -uo pipefail

DRY_RUN=0
OVS_BRIDGE=""
WAIT_TIMEWAIT=0
TIMEWAIT_MAX_WAIT_S=70

usage() {
    echo "Usage: sudo ./cleanup.sh [--ovs-bridge <name>] [--wait-timewait] [--dry-run]"
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ovs-bridge)
            OVS_BRIDGE="$2"
            shift 2
            ;;
        --wait-timewait)
            WAIT_TIMEWAIT=1
            shift
            ;;
        --dry-run)
            DRY_RUN=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

run() {
    echo "+ $*"
    if [[ "$DRY_RUN" -eq 0 ]]; then
        eval "$@"
    fi
}

require_root() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        return
    fi
    if [[ "$EUID" -ne 0 ]]; then
        echo "ERROR: this script must be run as root (sudo)." >&2
        exit 1
    fi
}

section() {
    echo
    echo "==================================================================="
    echo "  $1"
    echo "==================================================================="
}

step_kill_servers() {
    section "1) Killing leftover server processes"
    local patterns=("java" "python3? .*server" "php" "node" "deno" "bun")
    local found=0
    for pat in "${patterns[@]}"; do
        local pids
        pids=$(pgrep -f "$pat" 2>/dev/null || true)
        if [[ -n "$pids" ]]; then
            found=1
            echo "  matched pattern '$pat' -> PIDs: $pids"
            run "kill -9 $pids 2>/dev/null || true"
        fi
    done
    if [[ "$found" -eq 0 ]]; then
        echo "  no leftover server processes found."
    fi

    local attack_pids
    attack_pids=$(pgrep -f "slow(loris|read|post)_attacker\.py" 2>/dev/null || true)
    if [[ -n "$attack_pids" ]]; then
        echo "  found leftover attack-script PIDs: $attack_pids"
        run "kill -9 $attack_pids 2>/dev/null || true"
    fi
}

step_drop_caches() {
    section "2) Dropping page cache / dentries / inodes"
    run "sync"
    run "echo 3 > /proc/sys/vm/drop_caches"
    echo "  memory state after dropping caches:"
    free -h
}

step_timewait() {
    section "3) Checking TCP TIME_WAIT connections"
    local count
    count=$(ss -tan state time-wait 2>/dev/null | tail -n +2 | wc -l)
    echo "  TIME_WAIT sockets currently: $count"

    if [[ "$count" -eq 0 ]]; then
        return
    fi

    if [[ "$WAIT_TIMEWAIT" -eq 1 ]]; then
        echo "  --wait-timewait set: waiting up to ${TIMEWAIT_MAX_WAIT_S}s for them to drain..."
        local waited=0
        while [[ "$waited" -lt "$TIMEWAIT_MAX_WAIT_S" ]]; do
            count=$(ss -tan state time-wait 2>/dev/null | tail -n +2 | wc -l)
            if [[ "$count" -eq 0 ]]; then
                echo "  drained after ${waited}s."
                return
            fi
            sleep 5
            waited=$((waited + 5))
            echo "  ...still $count TIME_WAIT after ${waited}s"
        done
        echo "  WARNING: still $count TIME_WAIT sockets after ${TIMEWAIT_MAX_WAIT_S}s -- continuing anyway."
    else
        echo "  not waiting (pass --wait-timewait to block until these drain)."
        echo "  these will not affect a DIFFERENT port/runtime, only a retry on the"
        echo "  exact same (ip, port) tuple within the wait window -- usually safe"
        echo "  to proceed if each runtime listens on its own port."
    fi
}

step_clear_ovs() {
    if [[ -z "$OVS_BRIDGE" ]]; then
        return
    fi
    section "4) Clearing Open vSwitch flow tables on bridge '$OVS_BRIDGE'"
    if ! command -v ovs-ofctl >/dev/null 2>&1; then
        echo "  ovs-ofctl not found -- skipping (not an SDN run?)."
        return
    fi
    echo "  flows before clearing:"
    run "ovs-ofctl dump-flows $OVS_BRIDGE"
    run "ovs-ofctl del-flows $OVS_BRIDGE"
    echo "  flows after clearing:"
    run "ovs-ofctl dump-flows $OVS_BRIDGE"
}

main() {
    require_root
    echo "cleanup.sh starting$( [[ $DRY_RUN -eq 1 ]] && echo ' (DRY RUN)' )"
    step_kill_servers
    step_drop_caches
    step_timewait
    step_clear_ovs
    echo
    echo "cleanup.sh done. Safe to start the next trial."
}

main

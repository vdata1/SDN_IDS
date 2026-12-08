#!/usr/bin/env python3
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import datetime
import errno
import http.client
import time
from urllib.parse import urlsplit


def _classify_socket_error(exc):
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, OSError):
        if exc.errno in (errno.ETIMEDOUT,):
            return "timeout"
        if exc.errno in (
            errno.ECONNREFUSED,
            errno.EHOSTUNREACH,
            errno.ENETUNREACH,
            errno.ECONNRESET,
            errno.ECONNABORTED,
            errno.EPIPE,
            errno.ENOTCONN,
        ):
            return "connect_error"
    return "other"


def check_once(parsed_url, timeout=1.0):
    t0 = time.monotonic()
    conn = None
    phase = "connect"
    try:
        host = parsed_url.hostname
        port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
        path = parsed_url.path or "/"
        if parsed_url.query:
            path = f"{path}?{parsed_url.query}"

        if parsed_url.scheme == "https":
            conn = http.client.HTTPSConnection(host, port=port, timeout=timeout)
        else:
            conn = http.client.HTTPConnection(host, port=port, timeout=timeout)

        conn.connect()
        phase = "request_response"
        conn.request("GET", path, headers={"Host": parsed_url.netloc, "Connection": "close"})
        resp = conn.getresponse()
        resp.read()
        status = resp.status
        latency_ms = round((time.monotonic() - t0) * 1000, 2)

        if 200 <= status < 400:
            return True, str(status), "ok", latency_ms
        if 500 <= status < 600:
            return False, str(status), "5xx", latency_ms
        if 400 <= status < 500:
            return False, str(status), "4xx", latency_ms
        return False, str(status), "other", latency_ms

    except TimeoutError:
        latency_ms = round((time.monotonic() - t0) * 1000, 2)
        return False, "000", "timeout", latency_ms
    except OSError as exc:
        latency_ms = round((time.monotonic() - t0) * 1000, 2)
        reason = _classify_socket_error(exc)
        if reason == "other" and phase == "request_response":
            reason = "connect_error"
        return False, "000", reason, latency_ms
    except http.client.HTTPException:
        latency_ms = round((time.monotonic() - t0) * 1000, 2)
        return False, "000", "other", latency_ms
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def _write_csv(path, rows):
    if not path:
        return
    fieldnames = ["check_idx", "timestamp", "rel_s", "up", "status_code", "reason", "latency_ms"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def monitor_attack(url, num_checks, interval=0.01, timeout=1.0, workers=128,
                   quiet_every=1000, out_csv=None):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Invalid URL: {url}")

    n_up = 0
    n_down = 0
    fail_reasons = Counter()
    rows = []
    futures = []

    print(f"[*] Monitoring {url}: {num_checks} checks, target interval={interval * 1000:.1f}ms, "
          f"timeout={timeout}s, workers={workers}\n")

    overall_start = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for i in range(1, num_checks + 1):
            launch_t = time.monotonic()
            fut = executor.submit(check_once, parsed, timeout)
            futures.append((i, launch_t, fut))

            if i < num_checks:
                remaining = interval - (time.monotonic() - launch_t)
                if remaining > 0:
                    time.sleep(remaining)

        for i, launch_t, fut in futures:
            up, code, reason, rt_ms = fut.result()
            rel_s = round(launch_t - overall_start, 4)
            ts = datetime.datetime.now().isoformat(timespec="milliseconds")

            if up:
                n_up += 1
            else:
                n_down += 1
                fail_reasons[reason] += 1

            if out_csv:
                rows.append({
                    "check_idx": i,
                    "timestamp": ts,
                    "rel_s": rel_s,
                    "up": up,
                    "status_code": code,
                    "reason": reason,
                    "latency_ms": rt_ms,
                })

            if i % quiet_every == 0 or i == num_checks:
                now = datetime.datetime.now().strftime("%H:%M:%S")
                print(
                    f"[{now}] check #{i}/{num_checks}: last={'UP' if up else 'DOWN'} "
                    f"(code={code}, reason={reason}, rt={rt_ms}ms)  "
                    f"running_down={n_down}  "
                    f"[timeout={fail_reasons['timeout']}, conn={fail_reasons['connect_error']}, "
                    f"5xx={fail_reasons['5xx']}, 4xx={fail_reasons['4xx']}, other={fail_reasons['other']}]"
                )

    actual_duration = round(time.monotonic() - overall_start, 2)
    attack_success_rate = round((n_down / num_checks) * 100, 1) if num_checks else 0.0
    actual_avg_interval_ms = round((actual_duration / num_checks) * 1000, 3) if num_checks else 0.0

    if out_csv:
        _write_csv(out_csv, rows)

    print("\n=== Summary ===")
    print(f"Total checks:          {num_checks}")
    print(f"Server UP:             {n_up}")
    print(f"Server DOWN:           {n_down}")
    print(f"Failure breakdown:     timeout={fail_reasons['timeout']}, "
          f"connect_error={fail_reasons['connect_error']}, "
          f"5xx={fail_reasons['5xx']}, 4xx={fail_reasons['4xx']}, other={fail_reasons['other']}")
    print(f"Target interval:       {interval * 1000:.1f}ms")
    print(f"Actual avg interval:   {actual_avg_interval_ms}ms")
    print(f"Actual duration:       {actual_duration}s")
    print(f"Attack success rate:   {attack_success_rate}%")
    if out_csv:
        print(f"Saved CSV:             {out_csv}")

    return {
        "n_checks": num_checks,
        "n_up": n_up,
        "n_down": n_down,
        "fail_reasons": dict(fail_reasons),
        "target_interval_ms": interval * 1000,
        "actual_avg_interval_ms": actual_avg_interval_ms,
        "actual_duration_s": actual_duration,
        "attack_success_rate": attack_success_rate,
        "out_csv": out_csv,
    }


def main():
    parser = argparse.ArgumentParser(description="HTTP attack monitor using http.client + ThreadPoolExecutor.")
    parser.add_argument("--url", required=True, help="e.g. http://192.168.201.136:8080/")
    parser.add_argument("--num-checks", type=int, default=30000,
                        help="Fixed number of checks across trials (default: 30000)")
    parser.add_argument("--interval", type=float, default=0.01,
                        help="Target seconds between launches (default: 0.01 = 10ms)")
    parser.add_argument("--timeout", type=float, default=1.0,
                        help="Per-request timeout in seconds (default: 1.0)")
    parser.add_argument("--workers", type=int, default=128,
                        help="ThreadPoolExecutor worker count (default: 128)")
    parser.add_argument("--quiet-every", type=int, default=1000,
                        help="Print progress every N checks (default: 1000)")
    parser.add_argument("--out-csv", type=str, default=None,
                        help="Optional path to save per-check CSV log")
    args = parser.parse_args()

    monitor_attack(
        url=args.url,
        num_checks=args.num_checks,
        interval=args.interval,
        timeout=args.timeout,
        workers=args.workers,
        quiet_every=args.quiet_every,
        out_csv=args.out_csv,
    )


if __name__ == "__main__":
    main()

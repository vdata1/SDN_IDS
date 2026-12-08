import os
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")

def check_service(client_host, victim_ip, port, path="/", timeout=5, debug=False):
    curl_out = client_host.cmd(
        f'curl -o /dev/null -s -w "%{{http_code}},%{{time_total}}" '
        f'--max-time {timeout} http://{victim_ip}:{port}{path}'
    )
    if debug:
        print(f"[DEBUG check_service] raw curl output: {curl_out!r}")
    try:
        code, t_total = curl_out.strip().split(',')
        if code.startswith('2') or code.startswith('3'):
            return True, round(float(t_total) * 1000.0, 2)
        elif debug:
            print(f"[DEBUG check_service] non-2xx/3xx http_code: {code!r}")
    except (ValueError, IndexError) as e:
        if debug:
            print(f"[DEBUG check_service] failed to parse curl output: {e}")
    return False, 0.0

def measure_loss(client_host, victim_ip, count=3):
    ping_out = client_host.cmd(f'ping -c {count} -W 1 {victim_ip}')
    loss = 100.0
    for line in ping_out.split('\n'):
        if 'packet loss' in line:
            for part in line.split(','):
                if 'packet loss' in part:
                    try:
                        loss = float(part.strip().split('%')[0].strip())
                    except ValueError:
                        pass
    return loss

def measure_throughput(client_host, victim_ip, port, path="/", samples=3, timeout=5):
    speeds = []
    for _ in range(max(1, samples)):
        curl_out = client_host.cmd(
            f'curl -o /dev/null -s -w "%{{size_download}},%{{time_total}}" '
            f'--max-time {timeout} http://{victim_ip}:{port}{path}'
        )
        try:
            size_str, time_str = curl_out.strip().split(',')
            size = float(size_str)
            t = float(time_str)
            if t > 0:
                speeds.append(size / t)
        except (ValueError, IndexError):
            continue

    if not speeds:
        return 0.0

    speeds.sort()
    n = len(speeds)
    mid = n // 2
    median = speeds[mid] if n % 2 == 1 else (speeds[mid - 1] + speeds[mid]) / 2.0
    return median

def _read_proc_cpu_ticks(victim_host, pid):
    out = victim_host.cmd(f"cat /proc/{pid}/stat 2>/dev/null").strip()
    if not out:
        return None
    try:
        after_comm = out.rsplit(')', 1)[1].split()
        utime = int(after_comm[11])
        stime = int(after_comm[12])
    except (IndexError, ValueError):
        return None
    return utime + stime

def measure_resource_usage(victim_host, pid, interval=1.0):
    if not pid:
        return 0.0, 0.0

    ticks_before = _read_proc_cpu_ticks(victim_host, pid)
    t0 = time.time()
    time.sleep(max(0.1, interval))
    ticks_after = _read_proc_cpu_ticks(victim_host, pid)
    elapsed = time.time() - t0

    cpu_pct = 0.0
    if ticks_before is not None and ticks_after is not None and elapsed > 0:
        delta_ticks = max(0, ticks_after - ticks_before)
        cpu_pct = round((delta_ticks / CLK_TCK) / elapsed * 100.0, 2)

    mem_kb = 0.0
    status_out = victim_host.cmd(f'grep VmRSS /proc/{pid}/status 2>/dev/null').strip()
    if status_out:
        try:
            mem_kb = float(status_out.split()[1])
        except (IndexError, ValueError):
            mem_kb = 0.0

    return cpu_pct, mem_kb

def collect_sample(client_host, victim_host, victim_ip, port, victim_pid,
                    path="/", cpu_window_s=1.0, throughput_samples=3, debug=False):
    service_up, response_time_ms = check_service(client_host, victim_ip, port, path, debug=debug)
    throughput_Bps = measure_throughput(client_host, victim_ip, port, path, samples=throughput_samples)
    loss_pct = measure_loss(client_host, victim_ip)
    cpu_pct, memory_kb = measure_resource_usage(victim_host, victim_pid, interval=cpu_window_s)

    return {
        "service_up": int(service_up),
        "response_time_ms": response_time_ms,
        "loss_pct": loss_pct,
        "throughput_Bps": round(throughput_Bps, 2),
        "cpu_pct": cpu_pct,
        "memory_kb": memory_kb,
    }

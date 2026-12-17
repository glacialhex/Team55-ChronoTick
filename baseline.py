"""Run the four-client local baseline and save packet logs and timing measurements."""

import argparse
import csv
from contextlib import ExitStack
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

from protocol import MAX_LEAD_US, MIN_LEAD_US


ROOT = Path(__file__).resolve().parent
CLIENT_COUNT = 4
SPREAD_LIMIT_US = 5000
TARGET_LIMIT_US = 15000


def read_log(path):
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def wait_for_listener(path, server):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        with path.open(encoding="utf-8") as stream:
            first_line = stream.readline()
        if first_line.endswith("\n"):
            event = json.loads(first_line)
            if event["event"] == "listening":
                return event["port"]
            raise RuntimeError(event.get("message", "server did not start"))
        if server.poll() is not None:
            break
        time.sleep(0.02)
    raise RuntimeError("server did not start; see server.jsonl")


def run_processes(folder, commands, lead_ms, port):
    processes = []
    with ExitStack() as stack:
        def start(script, log_name, *args):
            log = stack.enter_context((folder / log_name).open("w", encoding="utf-8"))
            process = subprocess.Popen(
                [sys.executable, str(ROOT / script), *map(str, args)],
                stdout=log, stderr=subprocess.STDOUT,
            )
            processes.append(process)
            return process

        try:
            server = start("server.py", "server.jsonl", "--clients", CLIENT_COUNT,
                           "--commands", commands, "--lead-ms", lead_ms, "--port", port)
            server_port = wait_for_listener(folder / "server.jsonl", server)
            for client_id in range(1, CLIENT_COUNT + 1):
                start("client.py", f"client-{client_id}.jsonl", "--id", client_id,
                      "--port", server_port, "--commands", commands)
            max_seconds = 40 + commands * (lead_ms / 1000 + 1)
            if server.wait(timeout=max_seconds):
                raise RuntimeError("server failed; see server.jsonl and client logs")
            for client in processes[1:]:
                if client.wait(timeout=5):
                    raise RuntimeError("client failed; see its JSONL log")
            return server_port
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def measure(folder, run_number, commands, lead_ms, port):
    folder.mkdir()
    actual_port = run_processes(folder, commands, lead_ms, port)
    log = read_log(folder / "server.jsonl")
    results = [event for event in log if event["event"] == "result"]
    confirmations = [event for event in log if event["event"] == "confirmation"]
    if ([row["seq"] for row in results] != list(range(1, commands + 1))
            or any(row["clients"] != CLIENT_COUNT for row in results)
            or len(confirmations) != commands * CLIENT_COUNT):
        raise RuntimeError("incomplete baseline measurements")

    sync_rows = []
    misses = 0
    for client_id in range(1, CLIENT_COUNT + 1):
        client_log = read_log(folder / f"client-{client_id}.jsonl")
        syncs = [event for event in client_log if event["event"] == "sync"]
        markers = [event["seq"] for event in client_log if event["event"] == "marker"]
        if len(syncs) != 1 or markers != list(range(1, commands + 1)):
            raise RuntimeError(f"incomplete sync or marker log for client {client_id}")
        sync_rows.extend({"client_id": client_id, "rtt_us": sync["rtt_us"],
                          "clock_offset_us": sync["offset_us"]} for sync in syncs)
        misses += sum(event["event"] == "deadline_miss" for event in client_log)

    write_csv(folder / "sync.csv", sync_rows)
    write_csv(folder / "executions.csv",
              [{key: value for key, value in row.items() if key not in ("event", "at_us")}
               for row in sorted(confirmations, key=lambda event: (event["seq"], event["client_id"]))])
    write_csv(folder / "commands.csv", [
        {"seq": row["seq"], "target_us": row["target_us"], "clients": row["clients"],
         "execution_divergence_ms": row["divergence_us"] / 1000,
         "max_abs_target_error_ms": row["max_abs_error_us"] / 1000}
        for row in results
    ])
    spread = [row["divergence_us"] / 1000 for row in results]
    worst_error = max(row["max_abs_error_us"] for row in results)
    passed = not misses and max(spread) <= SPREAD_LIMIT_US / 1000 and worst_error <= TARGET_LIMIT_US
    summary = {
        "run": run_number,
        "udp_port": actual_port,
        "clients": CLIENT_COUNT,
        "commands": commands,
        "lead_ms": lead_ms,
        "deadline_miss_count": misses,
        "min_divergence_ms": min(spread),
        "median_divergence_ms": statistics.median(spread),
        "max_divergence_ms": max(spread),
        "max_abs_target_error_ms": worst_error / 1000,
        "passed": passed,
    }
    print(f"Run {run_number}: {'PASS' if passed else 'FAIL'} | {commands} commands x "
          f"{CLIENT_COUNT} confirmed clients | divergence min/median/max "
          f"{min(spread):.3f}/{statistics.median(spread):.3f}/{max(spread):.3f} ms | "
          f"max target error {worst_error / 1000:.3f} ms | {misses} deadline misses",
          flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("baseline-local"))
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--commands", type=int, default=50)
    parser.add_argument("--lead-ms", type=int, default=350)
    parser.add_argument("--port", type=int, default=0, help="0 selects a free UDP port")
    args = parser.parse_args()
    if not (args.runs >= 1 and 1 <= args.commands <= 0xFFFFFFFF and 0 <= args.port <= 65535
            and MIN_LEAD_US <= args.lead_ms * 1000 <= MAX_LEAD_US):
        parser.error("check run count, command count, port and 300-1000 ms lead")
    try:
        args.out.mkdir(parents=True)
        environment = {
            "os": platform.system(), "release": platform.release(), "architecture": platform.machine(),
            "python": platform.python_version(), "transport": "IPv4 UDP loopback",
        }
        (args.out / "environment.json").write_text(json.dumps(environment, indent=4) + "\n",
                                                   encoding="utf-8")
        summaries = [measure(args.out / f"run-{run:02d}", run, args.commands, args.lead_ms, args.port)
                     for run in range(1, args.runs + 1)]
        write_csv(args.out / "summary.csv", summaries)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"Baseline error: {exc}", file=sys.stderr)
        return 1
    print(f"Logs and CSVs recorded in {args.out}")
    return 0 if all(row["passed"] for row in summaries) else 1


if __name__ == "__main__":
    sys.exit(main())

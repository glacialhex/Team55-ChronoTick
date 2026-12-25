"""Run one ChronoTick scenario (server + 4 skewed clients) several times and write CSV evidence.

Replaces the Phase 1 runner baseline.py (now in phase1/). The network impairment (netem) is NOT applied here;
run netem/apply.sh <scenario> first (run_experiments.sh does this for you).

Per run folder  <out>/run-NN/ :
    server.jsonl, client-N.jsonl   raw logs
    executions.csv  one row per marker (client execution), with the offsets known at that moment
    commands.csv    one row per command
    sync.csv        every accepted clock-sync sample
    misses.csv      every deadline miss
    run.json        the summary row of this run
Per scenario    <out>/summary.csv : one row per run (rebuilt from the run.json files)
"""

import argparse
import csv
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time

from protocol import MAX_LEAD_US, MIN_LEAD_US


ROOT = Path(__file__).resolve().parent
CLIENT_COUNT = 4
SKEWS_MS = {1: 40, 2: -25, 3: 10, 4: -60}
DRIFTS_PPM = {1: 100, 2: -100, 3: 50, 4: -50}
# Largest allowed divergence between clients (ms). The loss scenarios have a different rule.
DIVERGENCE_LIMIT_MS = {"baseline": 5.0, "delay": 15.0, "jitter": 25.0, "drift": 5.0}
TARGET_LIMIT_MS = {"asymmetric": 15.0}
EXECUTION_FIELDS = ["seq", "client_id", "target_us", "local_execution_us", "skew_us",
                    "true_server_us", "true_error_ms", "lead_at_receive_us", "arrival_us",
                    "expected_offset_us", "offset_used_us", "raw_offset_us", "startup_offset_us"]


def read_log(path):
    events = []
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # a process killed mid-write can leave a partial last line
    return events


def wait_for_listener(path, server):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        if path.exists():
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


def clock_args(client_id, scenario, phase1):
    if phase1:
        return []
    drift_ppm = DRIFTS_PPM[client_id] if scenario == "drift" else 0
    return ["--skew-ms", SKEWS_MS[client_id], "--drift-ppm", drift_ppm]


def run_processes(folder, scenario, commands, lead_ms, port, phase1, last_chance):
    """Start the server and the four clients. Never raises on a failing client: under loss a
    client may time out, and that is a result, not a bug. Returns (port, notes)."""
    notes = []
    processes = []
    code = ROOT / "phase1" if phase1 else ROOT
    with ExitStack() as stack:
        def start(script, log_name, *args):
            log = stack.enter_context((folder / log_name).open("w", encoding="utf-8"))
            process = subprocess.Popen(
                [sys.executable, str(code / script), *map(str, args)],
                stdout=log, stderr=subprocess.STDOUT,
            )
            processes.append(process)
            return process

        try:
            server = start("server.py", "server.jsonl", "--clients", CLIENT_COUNT,
                           "--commands", commands, "--lead-ms", lead_ms, "--port", port,
                           *([] if last_chance else ["--no-last-chance"]))
            server_port = wait_for_listener(folder / "server.jsonl", server)
            clients = []
            for client_id in range(1, CLIENT_COUNT + 1):
                clients.append(start("client.py", f"client-{client_id}.jsonl",
                                     "--id", client_id, "--port", server_port,
                                     "--commands", commands,
                                     *clock_args(client_id, scenario, phase1)))
            # warm-up 1.5 s + per command (lead + 0.3 s confirm wait + 0.2 s gap) + linger,
            # plus slack for netem delay and INIT retries.
            max_seconds = 60 + commands * (lead_ms / 1000 + 1.0)
            try:
                if server.wait(timeout=max_seconds):
                    notes.append("server exited with an error")
            except subprocess.TimeoutExpired:
                notes.append("server timed out")
            for number, client in enumerate(clients, 1):
                try:
                    if client.wait(timeout=1 if phase1 else 15):  # idle timeout of a client is 10 s
                        notes.append(f"client {number} exited with an error")
                except subprocess.TimeoutExpired:
                    notes.append(f"client {number} did not exit")
            return server_port, notes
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


def write_csv(path, rows, fields):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def variance(values):
    return statistics.pvariance(values) if len(values) > 1 else 0.0


def measure(scenario, folder, run_number, commands, lead_ms, port, phase1=False,
            last_chance=True):
    folder.mkdir(parents=True, exist_ok=True)
    actual_port, notes = run_processes(folder, scenario, commands, lead_ms, port, phase1,
                                        last_chance)
    server_log = read_log(folder / "server.jsonl")
    results = {e["seq"]: e for e in server_log if e["event"] == "result"}
    server_summary = next((e for e in server_log if e["event"] == "summary"), None)
    resends_by_seq = {seq: e.get("resends", 0) for seq, e in results.items()}
    if server_summary is None and not phase1:
        notes.append("no server summary")

    # --- client logs -------------------------------------------------------------------
    execution_rows, sync_rows, miss_rows = [], [], []
    duplicates = 0
    for client_id in range(1, CLIENT_COUNT + 1):
        skew_us = 0 if phase1 else SKEWS_MS[client_id] * 1000
        log_path = folder / f"client-{client_id}.jsonl"
        client_log = read_log(log_path) if log_path.exists() else []
        startup_offset = raw_offset = None
        arrivals = {}
        for event in client_log:
            kind = event["event"]
            if kind == "recv" and event["kind"] == "DATA":
                arrivals.setdefault(event["seq"], (event["at_us"], raw_offset))
            elif kind == "marker":
                seq = event["seq"]
                target = results[seq]["target_us"] if seq in results else None
                true_server_us = event.get("true_us", event["at_us"] - skew_us)
                arrival_us, raw_at_arrival = arrivals.get(seq, ("", ""))
                execution_rows.append({
                    "seq": seq, "client_id": client_id, "target_us": target,
                    "local_execution_us": event["at_us"], "skew_us": event.get("skew_us", skew_us),
                    "true_server_us": true_server_us,
                    "true_error_ms": (true_server_us - target) / 1000 if target else "",
                    "lead_at_receive_us": event["lead_at_receive_us"],
                    "arrival_us": arrival_us,
                    "expected_offset_us": true_server_us - event["at_us"],
                    "offset_used_us": target - event["local_due_us"] if target else "",
                    "raw_offset_us": raw_at_arrival, "startup_offset_us": startup_offset})
            elif kind == "sync":
                expected = event.get("expected_offset_us", -skew_us)
                raw_offset = event.get("raw_offset_us", event["offset_us"])
                if startup_offset is None:
                    startup_offset = raw_offset
                sync_rows.append({
                    "client_id": client_id, "at_us": event["at_us"], "rtt_us": event["rtt_us"],
                    "raw_offset_us": raw_offset, "offset_us": event["offset_us"],
                    "expected_offset_us": expected,
                    "offset_error_ms": (event["offset_us"] - expected) / 1000})
            elif kind == "deadline_miss":
                miss_rows.append({"seq": event["seq"], "client_id": client_id,
                                  "attempt": event["attempt"],
                                  "lead_at_receive_us": event["lead_at_receive_us"]})
            elif kind == "duplicate_data":
                duplicates += 1
    execution_rows.sort(key=lambda r: (r["seq"], r["client_id"]))
    sync_rows.sort(key=lambda r: (r["client_id"], r["at_us"]))
    miss_rows.sort(key=lambda r: (r["seq"], r["client_id"], r["attempt"]))

    # --- per command ----------------------------------------------------------------------
    by_seq = {}
    for row in execution_rows:
        by_seq.setdefault(row["seq"], []).append(row)
    command_rows = []
    for seq in range(1, commands + 1):
        rows = by_seq.get(seq, [])
        result = results.get(seq)
        times = [r["true_server_us"] for r in rows]
        errors = [abs(r["true_error_ms"]) for r in rows if r["true_error_ms"] != ""]
        command_rows.append({
            "seq": seq,
            "clients_confirmed": result["clients"] if result else 0,
            "clients_executed": len(rows),
            "execution_divergence_ms": (max(times) - min(times)) / 1000 if len(times) >= 2 else "",
            "max_abs_target_error_ms": max(errors) if errors else "",
            "resends": resends_by_seq.get(seq, 0)})

    # --- pass / fail --------------------------------------------------------------------------
    divergences = [r["execution_divergence_ms"] for r in command_rows
                   if r["execution_divergence_ms"] != ""]
    marker_keys = {(r["seq"], r["client_id"]) for r in execution_rows}
    # A late DATA must never be executed: no marker for a (seq, client) that has a deadline miss.
    executed_late = sorted(marker_keys & {(r["seq"], r["client_id"]) for r in miss_rows})
    completed = sum(r["clients_executed"] == CLIENT_COUNT for r in command_rows)
    target_errors = [r["max_abs_target_error_ms"] for r in command_rows
                     if r["max_abs_target_error_ms"] != ""]
    limit = DIVERGENCE_LIMIT_MS.get(scenario)
    if not divergences:
        passed = False
        notes.append("no command was executed by two or more clients")
    elif limit is not None:
        passed = max(divergences) <= limit and not executed_late
    elif scenario in TARGET_LIMIT_MS:
        passed = max(target_errors) <= TARGET_LIMIT_MS[scenario] and not executed_late
    else:
        passed = not executed_late
    if phase1 and completed < commands:
        passed = False
        notes.append(f"stopped after {completed} complete commands")
    if executed_late:
        notes.append(f"late command executed: {executed_late[:5]}")
    offset_errors = [abs(r["offset_error_ms"]) for r in sync_rows]
    resends = server_summary["total_resends"] if server_summary else sum(resends_by_seq.values())
    missing = sum(max(0, CLIENT_COUNT - r["clients_confirmed"]) for r in command_rows)
    summary = {
        "scenario": scenario, "run": run_number, "udp_port": actual_port, "clients": CLIENT_COUNT,
        "commands": commands, "completed_commands": completed, "lead_ms": lead_ms,
        "deadline_miss_count": len(miss_rows), "duplicate_count": duplicates,
        "resends": resends, "missing_confirmations": missing,
        "min_divergence_ms": min(divergences) if divergences else "",
        "median_divergence_ms": statistics.median(divergences) if divergences else "",
        "max_divergence_ms": max(divergences) if divergences else "",
        "max_abs_target_error_ms": max(target_errors, default=""),
        "mean_abs_offset_error_ms": statistics.mean(offset_errors) if offset_errors else "",
        "rtt_variance_ms2": variance([r["rtt_us"] / 1000 for r in sync_rows]),
        "passed": passed, "notes": "; ".join(notes)}

    write_csv(folder / "executions.csv", execution_rows, EXECUTION_FIELDS)
    write_csv(folder / "commands.csv", command_rows,
              ["seq", "clients_confirmed", "clients_executed", "execution_divergence_ms",
               "max_abs_target_error_ms", "resends"])
    write_csv(folder / "sync.csv", sync_rows,
              ["client_id", "at_us", "rtt_us", "raw_offset_us", "offset_us", "expected_offset_us",
               "offset_error_ms"])
    write_csv(folder / "misses.csv", miss_rows,
              ["seq", "client_id", "attempt", "lead_at_receive_us"])
    (folder / "run.json").write_text(json.dumps(summary, indent=4) + "\n", encoding="utf-8")

    divergence_text = (f"{min(divergences):.3f}/{statistics.median(divergences):.3f}/"
                       f"{max(divergences):.3f}" if divergences else "n/a")
    print(f"[{scenario}{' phase1' if phase1 else ''}] run {run_number}: "
          f"{'PASS' if passed else 'FAIL'} | complete {completed}/{commands} | "
          f"divergence min/median/max {divergence_text} ms | misses {len(miss_rows)} | "
          f"duplicates {duplicates} | resends {resends} | missing confirmations {missing}"
          + (f" | {summary['notes']}" if notes else ""), flush=True)
    return summary


def rebuild_summary(out):
    rows = [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(out.glob("run-*/run.json"))]
    if rows:
        write_csv(out / "summary.csv", rows, list(rows[0].keys()))
    return rows


def tool_version(*command):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=5)
        return done.stdout.strip() or done.stderr.strip()
    except (OSError, subprocess.TimeoutExpired):
        return "not available"


def write_environment(out, scenario, phase1):
    environment = {
        "os": platform.platform(), "kernel": platform.release(), "architecture": platform.machine(),
        "python": platform.python_version(), "tc": tool_version("tc", "-V"),
        "tcpdump": tool_version("tcpdump", "--version").splitlines()[0:1],
        "netem": tool_version("tc", "qdisc", "show", "dev", "lo").splitlines(),
        "transport": "IPv4 UDP loopback", "scenario": scenario,
        "code": "phase1" if phase1 else "current", "seed": os.environ.get("SEED", "not set"),
        "skews_ms": {} if phase1 else SKEWS_MS,
        "drifts_ppm": DRIFTS_PPM if scenario == "drift" and not phase1 else {}}
    (out / "environment.json").write_text(json.dumps(environment, indent=4) + "\n",
                                          encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", required=True,
                        help="baseline, delay, jitter, loss, burst, stress, asymmetric, drift or sweep-NN "
                             "(a label; netem is set separately)")
    parser.add_argument("--runs", type=int, default=5, help="run numbers 1..RUNS")
    parser.add_argument("--run", type=int, help="run only this run number")
    parser.add_argument("--commands", type=int, default=50)
    parser.add_argument("--lead-ms", type=int, default=350)
    parser.add_argument("--port", type=int, default=0, help="0 selects a free UDP port")
    parser.add_argument("--phase1", action="store_true",
                        help="run the Phase 1 code in phase1/ instead, without skew or drift")
    parser.add_argument("--no-last-chance", action="store_true",
                        help="switch off the last-chance resend, for comparison")
    parser.add_argument("--out", type=Path, required=True, help="scenario folder, e.g. results/jitter")
    args = parser.parse_args()
    if not (args.runs >= 1 and 1 <= args.commands <= 0xFFFFFFFF and 0 <= args.port <= 65535
            and MIN_LEAD_US <= args.lead_ms * 1000 <= MAX_LEAD_US
            and (args.run is None or args.run >= 1)):
        parser.error("check run, command count, port and 300-1000 ms lead")
    run_numbers = [args.run] if args.run else list(range(1, args.runs + 1))
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        write_environment(args.out, args.scenario, args.phase1)
        for number in run_numbers:
            measure(args.scenario, args.out / f"run-{number:02d}", number, args.commands,
                    args.lead_ms, args.port, args.phase1, not args.no_last_chance)
        rebuild_summary(args.out)
    except (RuntimeError, OSError) as exc:
        print(f"Experiment error: {exc}", file=sys.stderr)
        return 1
    print(f"Logs and CSVs recorded in {args.out}")
    # Exit code 0 even when a run fails its limit, so run_experiments.sh keeps going;
    # the failure is visible in summary.csv and in the output above.
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Compare ChronoTick with simpler ways of timing the same action.

Usage: python3 compare.py evidence/phase3

Reads the folders written by run_experiments.sh and writes, into the same root:
    strategies_table.csv/.md   four timing strategies replayed on the same recorded packets
    phase1_table.csv/.md       the Phase 1 code against the current code
    details_table.csv/.md      copies, losses, wake-up delay and offset error, for every test
    sweep_table.csv            divergence for each jitter value, measured and from the model
    plots/strategies.png, phase1_vs_current.png, jitter_sweep.png, drift.png, offset_error.png,
    plots/asymmetric.png, stress_command.png
"""

import argparse
import json
from pathlib import Path
import sys

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


SCENARIOS = ["baseline", "delay", "jitter", "loss", "burst", "stress", "asymmetric", "drift"]
STRATEGIES = {
    "arrival": ("Act on arrival", "#666666", ":"),
    "startup": ("One sample at startup", "#f47230", "--"),
    "latest": ("Latest raw sample", "#00b894", "-."),
    "filtered": ("Best 4 of 8 (ChronoTick)", "#257de0", "-"),
}
CLIENTS = 4
plt.switch_backend("Agg")
plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.25,
                     "axes.spines.top": False, "axes.spines.right": False})


def read_runs(folder, name):
    frames = [pd.read_csv(path).assign(run=int(path.parent.name[-2:]))
              for path in sorted(folder.glob(f"run-*/{name}"))]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def replay(executions):
    """True execution error (ms) of each strategy, for the same packets and the same wake-up delay."""
    late = executions["local_execution_us"] - (executions["target_us"] - executions["offset_used_us"])
    frame = executions[["run", "seq", "client_id"]].copy()
    for key, column in (("startup", "startup_offset_us"), ("latest", "raw_offset_us"),
                        ("filtered", "offset_used_us")):
        frame[key] = (executions["expected_offset_us"] - executions[column] + late) / 1000
    frame["arrival"] = (executions["arrival_us"] - executions["target_us"]) / 1000
    return frame


def divergence(errors):
    groups = errors.groupby(["run", "seq"])
    complete = groups["client_id"].transform("count") == CLIENTS
    groups = errors[complete].groupby(["run", "seq"])[list(STRATEGIES)]
    return groups.max() - groups.min()


def model(jitter_ms, commands=20000):
    """Divergence of the filter if both one-way delays are uniform within +/- jitter_ms."""
    delays = np.random.default_rng(361).uniform(-jitter_ms, jitter_ms, (2, commands, CLIENTS, 8))
    best = np.argsort(delays.sum(axis=0), axis=2)[:, :, :4]
    errors = np.take_along_axis((delays[0] - delays[1]) / 2, best, axis=2).mean(axis=2)
    return errors.max(axis=1) - errors.min(axis=1)


def strategies_table(root):
    rows, spreads = [], {}
    for scenario in SCENARIOS:
        executions = read_runs(root / scenario, "executions.csv")
        if executions.empty:
            continue
        errors = replay(executions)
        spreads[scenario] = spread = divergence(errors)
        for key, (label, _, _) in STRATEGIES.items():
            rows.append({"scenario": scenario, "strategy": label,
                         "median_divergence_ms": spread[key].median(),
                         "p95_divergence_ms": spread[key].quantile(0.95),
                         "max_divergence_ms": spread[key].max(),
                         "max_abs_target_error_ms":
                             errors[key].abs().max() if key != "arrival" else float("nan")})
    return pd.DataFrame(rows), spreads


def phase1_table(root):
    rows = []
    for scenario in SCENARIOS:
        for code, folder in (("Phase 1", root / "phase1" / scenario), ("Final", root / scenario)):
            path = folder / "summary.csv"
            if not path.is_file() or not (root / "phase1" / scenario).is_dir():
                continue
            runs = pd.read_csv(path)
            commands = read_runs(folder, "commands.csv")
            complete = commands[commands["clients_executed"] == CLIENTS]["execution_divergence_ms"]
            rows.append({"scenario": scenario, "code": code,
                         "commands_sent": int(runs["commands"].sum()),
                         "commands_completed": int(runs["completed_commands"].sum()),
                         "runs_finished": int((runs["completed_commands"] == runs["commands"]).sum())
                         if code == "Phase 1" else len(runs),
                         "runs": len(runs),
                         "median_divergence_ms": complete.median(),
                         "max_divergence_ms": complete.max()})
    return pd.DataFrame(rows)


def read_log(path):
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def details_table(root):
    folders = [root / s for s in SCENARIOS]
    folders += sorted(p.parent for p in root.glob("no-last-chance/*/summary.csv"))
    folders += [root / "milestone2" / s for s in SCENARIOS]
    rows = []
    for folder in folders:
        if not (folder / "summary.csv").is_file():
            continue
        runs = pd.read_csv(folder / "summary.csv").set_index("run")
        first_copy = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
        lateness, markers = [], []
        sent = received = copies = overtaken = 0
        for path in sorted(folder.glob("run-*/*.jsonl")):
            events = read_log(path)
            sent += sum(e["event"] == "send" for e in events)
            received += sum(e["event"] == "recv" for e in events)
            copies += sum(e["event"] == "send" and e["kind"] == "DATA" for e in events)
            first, highest = {}, {}
            for event in events:
                if event["event"] == "marker":
                    lateness.append(event["at_us"] - event["local_due_us"])
                    markers.append((path.parent.name, event["seq"]))
                if event["event"] == "recv" and event["kind"] == "DATA":
                    seq, attempt = event["seq"], event["body"][2]
                    first.setdefault(seq, attempt)
                    overtaken += attempt < highest.get(seq, 0)
                    highest[seq] = max(attempt, highest.get(seq, 0))
            arrived = {(e["seq"], e["body"][2]) for e in events
                       if e["event"] == "recv" and e["kind"] == "DATA"}
            for seq in first:
                first_copy[min(a for s, a in arrived if s == seq)] += 1
        deliveries = int(runs["commands"].sum()) * CLIENTS
        samples = read_runs(folder, "sync.csv")
        raw = (samples["raw_offset_us"] - samples["expected_offset_us"]) / 1000
        filtered = (samples["offset_us"] - samples["expected_offset_us"]) / 1000
        rows.append({"test": folder.relative_to(root).as_posix(), "deliveries": deliveries,
                     "executed": len(markers),
                     "commands_completed": int((pd.Series(markers).value_counts() == CLIENTS).sum()),
                     "data_copies_sent": copies, "lowest_arrived_copy_1": first_copy[1],
                     "lowest_arrived_copy_2": first_copy[2], "lowest_arrived_copy_3": first_copy[3],
                     "lowest_arrived_copy_4_or_5": first_copy[4] + first_copy[5],
                     "never_arrived": deliveries - sum(first_copy.values()),
                     "overtaken_copies": overtaken,
                     "missing_confirmations": int(runs["missing_confirmations"].sum()),
                     "packet_loss_percent": 100 * (1 - received / sent),
                     "wake_up_delay_median_us": float(np.median(lateness)),
                     "raw_offset_error_sd_ms": raw.std(), "filtered_offset_error_sd_ms": filtered.std()})
    return pd.DataFrame(rows)


def write_table(frame, path):
    frame.to_csv(path.with_suffix(".csv"), index=False, float_format="%.3f")
    lines = ["| " + " | ".join(frame.columns) + " |", "|" + "---|" * len(frame.columns)]
    for row in frame.itertuples(index=False):
        cells = [f"{v:.3f}" if isinstance(v, float) else str(v) for v in row]
        lines.append("| " + " | ".join("-" if c == "nan" else c for c in cells) + " |")
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def save(fig, path):
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)
    print(f"wrote {path}")


def plot_strategies(spreads, path):
    names = [s for s in SCENARIOS if s in spreads]
    fig, ax = plt.subplots(figsize=(7, 2.9))
    width = 0.2
    for index, (key, (label, color, _)) in enumerate(STRATEGIES.items()):
        values = [spreads[s][key].quantile(0.95) for s in names]
        places = [i + (index - 1.5) * width for i in range(len(names))]
        bars = ax.bar(places, values, width * 0.9, color=color, label=label)
        ax.bar_label(bars, [f"{v:.0f}" if v >= 10 else f"{v:.1f}" for v in values],
                     fontsize=6.5, padding=1)
    ax.set_yscale("log")
    ax.set_xticks(range(len(names)), names)
    ax.set_ylabel("95th percentile divergence (ms)")
    ax.grid(axis="x", visible=False)
    ax.legend(ncols=4, fontsize=7.5, frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.16))
    save(fig, path)


def plot_phase1(table, path):
    names = list(dict.fromkeys(table["scenario"]))
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    for shift, code, color in ((-0.2, "Phase 1", "#f47230"), (0.2, "Final", "#257de0")):
        part = table[table["code"] == code].set_index("scenario").reindex(names)
        percent = 100 * part["commands_completed"] / part["commands_sent"]
        bars = ax.bar([i + shift for i in range(len(names))], percent, 0.36, color=color, label=code)
        ax.bar_label(bars, [f"{v:.0f}" if v < 99.5 else "" for v in percent], fontsize=6.5, padding=1)
    ax.set_xticks(range(len(names)), names, rotation=20, fontsize=7.5)
    ax.set_ylabel("Completed commands (%)")
    ax.set_ylim(0, 112)
    ax.grid(axis="x", visible=False)
    ax.legend(ncols=2, fontsize=7.5, frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.2))
    save(fig, path)


def plot_sweep(root, path):
    points = {}
    for folder in sorted((root / "sweep").glob("sweep-*")):
        executions = read_runs(folder, "executions.csv")
        if not executions.empty:
            points[int(folder.name[-2:])] = divergence(replay(executions))
    if not points:
        return
    pd.DataFrame([{"jitter_ms": jitter, "strategy": label,
                   "median_divergence_ms": spread[key].median(),
                   "p95_divergence_ms": spread[key].quantile(0.95),
                   "max_divergence_ms": spread[key].max()}
                  for jitter, spread in points.items()
                  for key, (label, _, _) in STRATEGIES.items()]
                 + [{"jitter_ms": jitter, "strategy": "Best 4 of 8 (model)",
                     "median_divergence_ms": np.median(model(jitter)),
                     "p95_divergence_ms": np.quantile(model(jitter), 0.95),
                     "max_divergence_ms": model(jitter).max()} for jitter in points]
                 ).to_csv(root / "sweep_table.csv", index=False, float_format="%.3f")
    fig, ax = plt.subplots(figsize=(3.5, 2.8))
    for key, (label, color, style) in STRATEGIES.items():
        ax.plot(list(points), [s[key].median() for s in points.values()], style, color=color,
                marker="o", ms=4, lw=1.8, label=label)
    ax.plot(list(points), [np.median(model(jitter)) for jitter in points], "--", color="#222222",
            lw=1, label="Best 4 of 8 (model)")
    filtered = [s["filtered"] for s in points.values()]
    ax.fill_between(list(points), [s.quantile(0.05) for s in filtered],
                    [s.quantile(0.95) for s in filtered], color="#257de0", alpha=0.15, lw=0)
    ax.set_xlabel("netem jitter around a 40 ms delay (± ms)")
    ax.set_ylabel("Median divergence (ms)")
    ax.legend(fontsize=7, frameon=False)
    save(fig, path)


def plot_drift(root, path):
    executions = read_runs(root / "drift", "executions.csv")
    if executions.empty:
        return
    spread = divergence(replay(executions)).groupby("seq").median()
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    for key in ("startup", "filtered"):
        label, color, style = STRATEGIES[key]
        ax.plot(spread.index, spread[key], style, color=color, lw=1.8, label=label)
    ax.axhline(5, color="#666666", lw=1, ls=":")
    ax.text(1, 5.15, "5 ms limit", fontsize=7, color="#444444")
    ax.set_xlabel("Command number (one every 0.85 s)")
    ax.set_ylabel("Divergence (ms)")
    ax.set_ylim(bottom=0)
    ax.legend(fontsize=7, frameon=False, loc="upper left", bbox_to_anchor=(0, 0.95))
    save(fig, path)


def plot_trace(root, path, run=1, seq=28):
    folder = root / "stress" / f"run-{run:02d}"
    if not folder.is_dir():
        return
    sends = [e for e in read_log(folder / "server.jsonl")
             if e["event"] == "send" and e["kind"] == "DATA" and e["seq"] == seq]
    start, deadline = sends[0]["at_us"], sends[0]["body"][1]
    colors = {1: "#666666", 2: "#257de0"}
    fig, ax = plt.subplots(figsize=(3.5, 2.6))
    for client in range(1, CLIENTS + 1):
        events = read_log(folder / f"client-{client}.jsonl")
        port = next(e["peer"][1] for e in read_log(folder / "server.jsonl")
                    if e["event"] == "recv" and e["kind"] == "INIT" and e["body"][0] == client)
        for send in (e for e in sends if e["peer"][1] == port):
            attempt = send["body"][2]
            row = CLIENTS - client + (0.17 if attempt == 1 else -0.17)
            left = (send["at_us"] - start) / 1000
            got = [e["at_us"] for e in events if e["event"] == "recv" and e["kind"] == "DATA"
                   and e["seq"] == seq and e["body"][2] == attempt]
            if got:
                ax.annotate("", ((got[0] - start) / 1000, row), (left, row),
                            arrowprops={"arrowstyle": "-|>", "color": colors[attempt], "lw": 1.6,
                                        "shrinkA": 0, "shrinkB": 0})
            else:
                ax.plot([left, left + 60], [row, row], ":", color=colors[attempt], lw=1.6)
                ax.plot(left + 66, row, "x", color="#c0392b", ms=7, mew=2)
        for event in events:
            if event["event"] == "marker" and event["seq"] == seq:
                ax.plot((event["true_us"] - start) / 1000, CLIENTS - client, "D", color="#f47230", ms=6)
    ax.axvline((deadline - start) / 1000, color="#222222", lw=1, ls="--")
    for style, color, label in (("-", colors[1], "Copy 1"), ("-", colors[2], "Copy 2 (last chance)")):
        ax.plot([], [], style, color=color, label=label)
    ax.plot([], [], "D", color="#f47230", ms=5, label="Action")
    ax.set_yticks(range(CLIENTS), [f"Client {c}" for c in range(CLIENTS, 0, -1)])
    ax.set_ylim(-0.6, CLIENTS - 0.4)
    ax.set_xlim(-8, 335)
    ax.set_xlabel("Time since the first copy was sent (ms)")
    ax.grid(axis="y", visible=False)
    ax.legend(ncols=3, fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.45, 1.17),
              columnspacing=1, handlelength=1.6)
    save(fig, path)


def plot_offsets(root, path):
    samples = read_runs(root / "jitter", "sync.csv")
    if samples.empty:
        return
    one = samples[(samples["run"] == 1) & (samples["client_id"] == 1)]
    seconds = (one["at_us"] - one["at_us"].min()) / 1e6
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    ax.axhline(0, color="#666666", lw=1)
    ax.plot(seconds, (one["raw_offset_us"] - one["expected_offset_us"]) / 1000, "o", ms=3,
            color="#f47230", label="Raw sample")
    ax.plot(seconds, (one["offset_us"] - one["expected_offset_us"]) / 1000, "-", lw=1.8,
            color="#257de0", label="Best 4 of 8")
    ax.set_xlabel("Time since first sample (s)")
    ax.set_ylabel("Offset error (ms)")
    ax.legend(ncols=2, fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.17))
    save(fig, path)


def plot_asymmetric(root, path):
    names = [s for s in ("delay", "asymmetric") if (root / s).is_dir()]
    if len(names) < 2:
        return
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    for name, color, label in (("delay", "#257de0", "50 ms up, 50 ms down"),
                               ("asymmetric", "#f47230", "20 ms up, 40 ms down")):
        errors = read_runs(root / name, "executions.csv")["true_error_ms"]
        ax.hist(errors, bins=[x / 2 for x in range(-36, 37)], color=color, label=label)
    for limit in (-15, 15):
        ax.axvline(limit, color="#666666", lw=1, ls=":")
    ax.set_xlabel("Execution time minus target (ms)")
    ax.set_ylabel("Executions")
    ax.legend(ncols=2, fontsize=7, frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.17))
    save(fig, path)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path, nargs="?", default=Path("evidence/phase3"))
    root = parser.parse_args().root
    if not root.is_dir():
        parser.error(f"{root} is not a folder")
    plots = root / "plots"
    plots.mkdir(exist_ok=True)

    strategies, spreads = strategies_table(root)
    if not strategies.empty:
        write_table(strategies, root / "strategies_table")
        plot_strategies(spreads, plots / "strategies.png")
        print((root / "strategies_table.md").read_text(encoding="utf-8"))
    phase1 = phase1_table(root)
    if not phase1.empty:
        write_table(phase1, root / "phase1_table")
        plot_phase1(phase1, plots / "phase1_vs_current.png")
        print((root / "phase1_table.md").read_text(encoding="utf-8"))
    details = details_table(root)
    if not details.empty:
        write_table(details, root / "details_table")
        print((root / "details_table.md").read_text(encoding="utf-8"))
    plot_sweep(root, plots / "jitter_sweep.png")
    plot_trace(root, plots / "stress_command.png")
    plot_drift(root, plots / "drift.png")
    plot_offsets(root, plots / "offset_error.png")
    plot_asymmetric(root, plots / "asymmetric.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())

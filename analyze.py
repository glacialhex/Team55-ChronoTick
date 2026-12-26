"""Build the results table and plots from the experiment evidence.

Usage:
    python3 analyze.py evidence/phase3

Expected layout (written by experiment.py):
    <root>/<scenario>/summary.csv          one row per run (optional)
    <root>/<scenario>/run-NN/commands.csv  seq, clients_confirmed, execution_divergence_ms, ...
    <root>/<scenario>/run-NN/sync.csv      client_id, at_us, rtt_us, raw_offset_us, offset_us, ...
    <root>/<scenario>/run-NN/misses.csv    seq, client_id, attempt, lead_at_receive_us
    <root>/<scenario>/run-NN/executions.csv

Outputs:
    <root>/results_table.csv   min / median / max over runs for every scenario
    <root>/results_table.md    the same table in Markdown for the report
    <root>/plots/*.png         divergence, offset filter, loss and RTT plots

Missing files or columns are reported and skipped, so the script also runs on
partial results and on the Phase 1 evidence folder.
"""

import argparse
from pathlib import Path
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402


SCENARIO_ORDER = ["baseline", "delay", "jitter", "loss", "burst", "stress", "asymmetric", "drift"]
DIVERGENCE_LIMIT_MS = {"baseline": 5.0, "delay": 15.0, "jitter": 25.0, "drift": 5.0}

# Metric column -> label used in the table.
METRICS = [
    ("median_divergence_ms", "Median divergence per run (ms)"),
    ("max_divergence_ms", "Max divergence per run (ms)"),
    ("max_abs_target_error_ms", "Max error against the target (ms)"),
    ("mean_abs_offset_error_ms", "Mean absolute offset error (ms)"),
    ("deadline_miss_count", "Deadline misses"),
    ("resends", "DATA resends"),
    ("missing_confirmations", "Missing confirmations"),
    ("rtt_variance_ms2", "RTT variance (ms^2)"),
]


def warn(message):
    print(f"warning: {message}", file=sys.stderr)


def read_csv(path):
    if not path.is_file():
        return None
    try:
        frame = pd.read_csv(path)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()
    return frame


def scenario_sort_key(name):
    if name in SCENARIO_ORDER:
        return (SCENARIO_ORDER.index(name), name)
    return (len(SCENARIO_ORDER), name)


def run_number(folder):
    digits = "".join(ch for ch in folder.name if ch.isdigit())
    return int(digits) if digits else 0


def find_scenarios(root):
    scenarios = {}
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        runs = sorted((p for p in folder.glob("run-*") if p.is_dir()), key=run_number)
        if runs:
            scenarios[folder.name] = runs
    return dict(sorted(scenarios.items(), key=lambda item: scenario_sort_key(item[0])))


def offset_columns(sync):
    """Return (raw, filtered) offset column names present in sync.csv."""
    raw = "raw_offset_us" if "raw_offset_us" in sync else None
    if "offset_us" in sync:
        filtered = "offset_us"
    elif "clock_offset_us" in sync:  # Phase 1 name
        filtered = "clock_offset_us"
    else:
        filtered = None
    return raw, filtered


def summarise_run(scenario, run_folder, summary_row):
    """Compute one row of per-run metrics from the run's CSV files."""
    row = {"scenario": scenario, "run": run_number(run_folder)}

    commands = read_csv(run_folder / "commands.csv")
    if commands is not None and "execution_divergence_ms" in commands:
        divergence = commands["execution_divergence_ms"].dropna()
        row["commands"] = len(commands)
        row["min_divergence_ms"] = divergence.min() if len(divergence) else float("nan")
        row["median_divergence_ms"] = divergence.median() if len(divergence) else float("nan")
        row["max_divergence_ms"] = divergence.max() if len(divergence) else float("nan")
        row["resends"] = int(commands["resends"].sum()) if "resends" in commands else 0
        if "max_abs_target_error_ms" in commands:
            row["max_abs_target_error_ms"] = commands["max_abs_target_error_ms"].max()
        if "clients_confirmed" in commands:
            confirmed = commands["clients_confirmed"]
        else:
            confirmed = commands.get("clients")
        if confirmed is not None:
            expected = int(confirmed.max()) if summary_row is None else int(
                summary_row.get("clients", confirmed.max()))
            row["missing_confirmations"] = int((expected - confirmed).clip(lower=0).sum())
    else:
        warn(f"{run_folder}/commands.csv missing or has no execution_divergence_ms")

    sync = read_csv(run_folder / "sync.csv")
    if sync is not None and len(sync):
        if "rtt_us" in sync:
            row["rtt_variance_ms2"] = (sync["rtt_us"] / 1000).var(ddof=0)
            row["median_rtt_ms"] = sync["rtt_us"].median() / 1000
        if "offset_error_ms" in sync:
            row["mean_abs_offset_error_ms"] = sync["offset_error_ms"].abs().mean()
        row["sync_samples"] = len(sync)

    misses = read_csv(run_folder / "misses.csv")
    if misses is not None:
        row["deadline_miss_count"] = len(misses)
    elif summary_row is not None and "deadline_miss_count" in summary_row:
        row["deadline_miss_count"] = summary_row["deadline_miss_count"]

    # Values only experiment.py knows (pass/fail rule, duplicates) come from summary.csv.
    if summary_row is not None:
        for key in ("passed", "duplicate_count", "missing_confirmations", "resends"):
            if key in summary_row and pd.notna(summary_row[key]) and key not in row:
                row[key] = summary_row[key]
        if "passed" in summary_row:
            row["passed"] = str(summary_row["passed"]).strip().lower() in ("true", "1", "yes")
    if "passed" not in row and scenario in DIVERGENCE_LIMIT_MS and "max_divergence_ms" in row:
        row["passed"] = bool(row["max_divergence_ms"] <= DIVERGENCE_LIMIT_MS[scenario])
    return row


def load(root):
    scenarios = find_scenarios(root)
    if not scenarios:
        raise SystemExit(f"no <scenario>/run-NN folders found under {root}")
    rows, per_command, per_sync = [], [], []
    for scenario, runs in scenarios.items():
        summary = read_csv(root / scenario / "summary.csv")
        for run_folder in runs:
            summary_row = None
            if summary is not None and "run" in summary:
                match = summary[summary["run"] == run_number(run_folder)]
                if len(match):
                    summary_row = match.iloc[0].to_dict()
            rows.append(summarise_run(scenario, run_folder, summary_row))

            commands = read_csv(run_folder / "commands.csv")
            if commands is not None and "execution_divergence_ms" in commands:
                per_command.append(commands.assign(scenario=scenario, run=run_number(run_folder)))
            sync = read_csv(run_folder / "sync.csv")
            if sync is not None and len(sync):
                per_sync.append(sync.assign(scenario=scenario, run=run_number(run_folder)))
    runs = pd.DataFrame(rows)
    commands = pd.concat(per_command, ignore_index=True) if per_command else pd.DataFrame()
    syncs = pd.concat(per_sync, ignore_index=True) if per_sync else pd.DataFrame()
    return runs, commands, syncs


def results_table(runs):
    records = []
    for scenario, group in runs.groupby("scenario", sort=False):
        record = {"scenario": scenario, "runs": len(group)}
        for column, _ in METRICS:
            if column in group and group[column].notna().any():
                values = group[column].astype(float)
                record[f"{column}_min"] = values.min()
                record[f"{column}_median"] = values.median()
                record[f"{column}_max"] = values.max()
        if "passed" in group:
            passed = group["passed"].fillna(False).astype(bool)
            record["passed_runs"] = f"{int(passed.sum())}/{len(group)}"
        records.append(record)
    return pd.DataFrame(records)


def fmt(value):
    if pd.isna(value):
        return "-"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.3f}"


def markdown_table(table):
    header = ["Metric (min / median / max over runs)"] + list(table["scenario"])
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for column, label in METRICS:
        cells = []
        for _, record in table.iterrows():
            values = [record.get(f"{column}_{stat}") for stat in ("min", "median", "max")]
            cells.append("-" if all(v is None or pd.isna(v) for v in values)
                         else " / ".join(fmt(v) for v in values))
        if any(cell != "-" for cell in cells):
            lines.append("| " + " | ".join([label] + cells) + " |")
    if "passed_runs" in table:
        lines.append("| " + " | ".join(["Runs passed"] + list(table["passed_runs"].fillna("-"))) + " |")
    lines.append("| " + " | ".join(["Runs"] + [str(n) for n in table["runs"]]) + " |")
    return "\n".join(lines) + "\n"


def plot_divergence(commands, plots):
    if commands.empty:
        return None
    scenarios = list(dict.fromkeys(commands["scenario"]))
    data = [commands.loc[commands["scenario"] == s, "execution_divergence_ms"].dropna()
            for s in scenarios]
    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.boxplot(data, showfliers=True)
    ax.set_xticks(range(1, len(scenarios) + 1), scenarios)
    for index, scenario in enumerate(scenarios, start=1):
        limit = DIVERGENCE_LIMIT_MS.get(scenario)
        if limit is not None:
            ax.hlines(limit, index - 0.4, index + 0.4, colors="tab:red", linestyles="dashed")
    ax.set_ylabel("Execution divergence per command (ms)")
    ax.set_title("Execution divergence by scenario (dashed: acceptance limit)")
    ax.grid(axis="y", alpha=0.3)
    return save(fig, plots / "divergence_by_scenario.png")


def plot_offset_filter(syncs, plots, scenario="jitter", client_id=1):
    if syncs.empty or "scenario" not in syncs:
        return None
    subset = syncs[syncs["scenario"] == scenario]
    if subset.empty:
        warn(f"no sync samples for scenario '{scenario}'; skipping offset plot")
        return None
    run = int(subset["run"].min())
    subset = subset[(subset["run"] == run) & (subset["client_id"] == client_id)]
    raw, filtered = offset_columns(subset)
    if subset.empty or filtered is None or "at_us" not in subset:
        warn("sync.csv lacks client/at_us/offset columns; skipping offset plot")
        return None
    seconds = (subset["at_us"] - subset["at_us"].min()) / 1e6
    fig, ax = plt.subplots(figsize=(7, 4.2))
    if raw:
        ax.plot(seconds, subset[raw] / 1000, "o", ms=3, alpha=0.6, label="Raw sample offset")
    ax.plot(seconds, subset[filtered] / 1000, "-", lw=2, label="Filtered offset (best 4 of 8 by RTT)")
    if "expected_offset_us" in subset:
        ax.axhline(subset["expected_offset_us"].iloc[0] / 1000, color="tab:red",
                   linestyle="dashed", label="Expected offset (-skew)")
    ax.set_xlabel("Time since first sample (s)")
    ax.set_ylabel("Offset (ms)")
    ax.set_title(f"Raw vs filtered offset, client {client_id}, {scenario} run {run}")
    ax.legend()
    ax.grid(alpha=0.3)
    return save(fig, plots / f"offset_filter_{scenario}.png")


def plot_loss(runs, plots):
    loss = runs[runs["scenario"].str.contains("loss")]
    if loss.empty:
        return None
    labels = [f"{s}\nrun {r}" if loss["scenario"].nunique() > 1 else f"run {r}"
              for s, r in zip(loss["scenario"], loss["run"])]
    misses = loss.get("deadline_miss_count", pd.Series(0, index=loss.index)).fillna(0)
    resends = loss.get("resends", pd.Series(0, index=loss.index)).fillna(0)
    positions = range(len(loss))
    width = 0.38
    fig, ax = plt.subplots(figsize=(max(6, len(loss) * 0.9), 4.2))
    ax.bar([p - width / 2 for p in positions], misses, width, label="Deadline misses")
    ax.bar([p + width / 2 for p in positions], resends, width, label="DATA resends")
    ax.set_xticks(list(positions), labels)
    ax.set_ylabel("Count per run")
    ax.set_title("Bursty loss: deadline misses and resends per run")
    ax.legend()
    ax.grid(axis="y", alpha=0.3)
    return save(fig, plots / "loss_misses_resends.png")


def plot_rtt(syncs, plots):
    if syncs.empty or "rtt_us" not in syncs:
        return None
    scenarios = list(dict.fromkeys(syncs["scenario"]))
    data = [syncs.loc[syncs["scenario"] == s, "rtt_us"].dropna() / 1000 for s in scenarios]
    fig, ax = plt.subplots(figsize=(7, 4.2))
    ax.boxplot(data, showfliers=True)
    ax.set_xticks(range(1, len(scenarios) + 1), scenarios)
    ax.set_ylabel("Sync RTT (ms)")
    ax.set_title("RTT distribution by scenario")
    ax.grid(axis="y", alpha=0.3)
    return save(fig, plots / "rtt_by_scenario.png")


def save(fig, path):
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path, nargs="?", default=Path("evidence/phase3"))
    parser.add_argument("--offset-scenario", default="jitter",
                        help="scenario used for the raw vs filtered offset plot")
    parser.add_argument("--offset-client", type=int, default=1)
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error(f"{args.root} is not a folder")

    runs, commands, syncs = load(args.root)
    table = results_table(runs)
    runs.to_csv(args.root / "runs_table.csv", index=False)
    table.to_csv(args.root / "results_table.csv", index=False)
    (args.root / "results_table.md").write_text(markdown_table(table), encoding="utf-8")

    plots = args.root / "plots"
    plots.mkdir(exist_ok=True)
    written = [plot_divergence(commands, plots),
               plot_offset_filter(syncs, plots, args.offset_scenario, args.offset_client),
               plot_loss(runs, plots),
               plot_rtt(syncs, plots)]

    print(markdown_table(table))
    for path in [args.root / "runs_table.csv", args.root / "results_table.csv",
                 args.root / "results_table.md", *filter(None, written)]:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

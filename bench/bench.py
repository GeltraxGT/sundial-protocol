#!/usr/bin/env python3
"""Benchmark harness for Sundial Protocol (Slice B).

Runs every policy x every scenario x several seeds through the core
simulation (Slice A, ``sundial`` package) on identical seeded traces and
writes ``bench/results.json``.

Contract (CONTRACT.md): the core exposes
``run_simulation(policy, scenario, seed=...) -> dict`` with keys
mean_abs_error_min, p95_abs_error_min, max_abs_error_min,
schedule_miss_rate, availability, readings, corrections.

If the core is absent this script REFUSES: exit 2, writes nothing.
Results are never fabricated. ``SUNDIAL_NO_CORE=1`` forces the absent-core
path (used by tests to simulate a checkout without Slice A merged).

Exit codes: 0 success, 2 usage error / core absent, 1 runtime failure.
"""
import argparse
import importlib
import json
import os
import statistics
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUTPUT = os.path.join(REPO_ROOT, "bench", "results.json")

POLICIES = ["sundial", "sundial_raw", "ntp", "clock"]
SCENARIOS = [
    "clear",
    "cloudy",
    "overcast_week",
    "clock_drift",
    "ntp_outage",
    "high_latitude_winter",
    "equation_of_time_peak",
]
DEFAULT_SEEDS = [1, 2, 3, 4, 5]
METRICS = [
    "mean_abs_error_min",
    "p95_abs_error_min",
    "max_abs_error_min",
    "schedule_miss_rate",
    "availability",
    "readings",
    "corrections",
]


class CoreAbsent(Exception):
    """Raised when the Slice A core package cannot be imported."""


def load_core():
    """Return the core's run_simulation callable, tolerant to layout.

    Accepts run_simulation exported from ``sundial`` itself or from a
    submodule (core / simulation / sim). Raises CoreAbsent otherwise.
    """
    if os.environ.get("SUNDIAL_NO_CORE") == "1":
        raise CoreAbsent("SUNDIAL_NO_CORE=1 (core absence simulated)")
    if REPO_ROOT not in sys.path:
        # Append, not prepend: an explicit PYTHONPATH core wins, which is
        # how tests inject a fake core; the in-repo core is the fallback.
        sys.path.append(REPO_ROOT)
    last_err = None
    for name in ("sundial", "sundial.core", "sundial.simulation", "sundial.sim"):
        try:
            module = importlib.import_module(name)
        except ImportError as exc:  # core not merged yet, or submodule absent
            last_err = exc
            continue
        fn = getattr(module, "run_simulation", None)
        if callable(fn):
            return fn, module
    raise CoreAbsent(
        "core package 'sundial' with run_simulation() not found "
        f"(last import error: {last_err}). Merge Slice A first; "
        "refusing to fabricate results."
    )


def _names_from(module, attr, fallback):
    """Prefer policy/scenario lists the core publishes, if it publishes any."""
    value = getattr(module, attr, None)
    if isinstance(value, dict):
        value = list(value.keys())
    if isinstance(value, (list, tuple)) and value and all(
        isinstance(v, str) for v in value
    ):
        return list(value)
    return list(fallback)


def call_core(run_simulation, policy, scenario, seed):
    """Call the core tolerantly: keyword seed, else positional."""
    try:
        result = run_simulation(policy, scenario, seed=seed)
    except TypeError:
        result = run_simulation(policy, scenario, seed)
    if not isinstance(result, dict):
        raise RuntimeError(
            f"run_simulation({policy!r}, {scenario!r}, seed={seed}) returned "
            f"{type(result).__name__}, expected dict"
        )
    return result


def run_bench(seeds, output):
    run_simulation, module = load_core()  # raises CoreAbsent
    # If the core publishes its own registries, trust them; otherwise the
    # CONTRACT.md lists above are authoritative.
    policies = _names_from(module, "POLICIES", POLICIES)
    scenarios = _names_from(module, "SCENARIOS", SCENARIOS)

    runs = []
    for scenario in scenarios:
        for policy in policies:
            for seed in seeds:
                result = call_core(run_simulation, policy, scenario, seed)
                run = {"policy": policy, "scenario": scenario, "seed": seed}
                for metric in METRICS:
                    if metric in result:
                        run[metric] = result[metric]
                # Keep any extra JSON-serialisable fields the core returns.
                for key, value in result.items():
                    if key not in run:
                        try:
                            json.dumps(value)
                        except (TypeError, ValueError):
                            continue
                        run[key] = value
                runs.append(run)

    aggregates = {}
    for scenario in scenarios:
        aggregates[scenario] = {}
        for policy in policies:
            cell = [
                r for r in runs
                if r["scenario"] == scenario and r["policy"] == policy
            ]
            agg = {"runs": len(cell)}
            for metric in METRICS:
                values = [
                    r[metric] for r in cell
                    if isinstance(r.get(metric), (int, float))
                ]
                if values:
                    agg[metric] = statistics.fmean(values)
            aggregates[scenario][policy] = agg

    payload = {
        "generated_by": "bench/bench.py",
        "note": (
            "Measured by running the sundial core simulation on identical "
            "seeded traces per policy. Aggregates are means across seeds. "
            "See SPEC.md section 9 (measurement rules)."
        ),
        "policies": policies,
        "scenarios": scenarios,
        "seeds": list(seeds),
        "metrics": METRICS,
        "aggregates": aggregates,
        "runs": runs,
    }
    out_dir = os.path.dirname(os.path.abspath(output))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    tmp = output + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, output)
    return payload


def print_summary(payload):
    print(
        f"{'scenario':<24} {'policy':<12} {'mean_err':>9} {'p95_err':>9} "
        f"{'miss':>7} {'avail':>7}"
    )
    for scenario in payload["scenarios"]:
        for policy in payload["policies"]:
            agg = payload["aggregates"][scenario][policy]

            def fmt(key, width, prec=2):
                value = agg.get(key)
                return f"{value:>{width}.{prec}f}" if isinstance(
                    value, (int, float)) else f"{'-':>{width}}"

            print(
                f"{scenario:<24} {policy:<12} "
                f"{fmt('mean_abs_error_min', 9)} {fmt('p95_abs_error_min', 9)} "
                f"{fmt('schedule_miss_rate', 7, 3)} {fmt('availability', 7, 3)}"
            )


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="bench.py",
        description="Run all Sundial Protocol policies x scenarios x seeds "
                    "and write bench/results.json. Refuses (exit 2) without "
                    "the core simulation; never fabricates results.",
    )
    parser.add_argument(
        "--seeds", default=",".join(str(s) for s in DEFAULT_SEEDS),
        help="comma-separated seeds (default: %(default)s)",
    )
    parser.add_argument(
        "--output", default=DEFAULT_OUTPUT,
        help="results path (default: bench/results.json)",
    )
    args = parser.parse_args(argv)
    try:
        seeds = [int(s) for s in args.seeds.split(",") if s.strip()]
    except ValueError:
        parser.error("--seeds must be comma-separated integers")
    if not seeds:
        parser.error("--seeds must name at least one seed")
    try:
        payload = run_bench(seeds, args.output)
    except CoreAbsent as exc:
        print(f"bench: refusing to run: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # core present but failed: runtime error
        print(f"bench: failed: {exc}", file=sys.stderr)
        return 1
    print_summary(payload)
    print(f"\nwrote {args.output} "
          f"({len(payload['runs'])} runs: "
          f"{len(payload['policies'])} policies x "
          f"{len(payload['scenarios'])} scenarios x {len(seeds)} seeds)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

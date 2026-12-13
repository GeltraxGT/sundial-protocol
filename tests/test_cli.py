"""Slice B tests: SPEC presence, CLI exit codes, core-absence refusal.

Core absence is simulated with SUNDIAL_NO_CORE=1 so these tests keep
passing after Slice A merges. A fake core injected via PYTHONPATH proves
bench/sim work once a core with the CONTRACT.md API lands, without
fabricating a results.json in the repo.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(REPO, "bin", "sundial")
BENCH = os.path.join(REPO, "bench", "bench.py")


def run(argv, env_extra=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        argv, cwd=REPO, env=env, capture_output=True, text=True, timeout=60
    )


NO_CORE = {"SUNDIAL_NO_CORE": "1"}


class SpecTest(unittest.TestCase):
    def test_spec_exists_and_is_explicitly_not_ietf(self):
        path = os.path.join(REPO, "SPEC.md")
        self.assertTrue(os.path.isfile(path), "SPEC.md missing")
        with open(path, encoding="utf-8") as fh:
            spec = fh.read()
        self.assertIn("not an IETF", spec)
        for topic in (
            "equation of time",
            "gnomon",
            "cloud",
            "spoofing",
            "artificial light",
            "latitude",
            "denial of service",
            "NTP",
            "schedule miss",
        ):
            self.assertIn(topic.lower(), spec.lower(), f"SPEC.md lacks {topic!r}")


class CliTest(unittest.TestCase):
    def test_help_exits_0(self):
        for argv in ([CLI, "--help"], [sys.executable, CLI, "--help"],
                     [CLI, "sim", "--help"], [CLI, "bench", "--help"]):
            proc = run(argv)
            self.assertEqual(proc.returncode, 0, (argv, proc.stderr))
            self.assertIn("sundial", (proc.stdout + proc.stderr).lower())

    def test_no_args_and_bad_args_exit_2(self):
        for argv in ([CLI], [CLI, "frobnicate"], [CLI, "sim", "--policy", "x"],
                     [CLI, "sim", "--seed", "notanint"],
                     [sys.executable, BENCH, "--seeds", "a,b"]):
            proc = run(argv, NO_CORE)
            self.assertEqual(proc.returncode, 2, (argv, proc.stdout, proc.stderr))

    def test_demo_works_without_core(self):
        proc = run([CLI, "demo"], NO_CORE)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("equation of time", proc.stdout.lower())
        self.assertIn("not measured", proc.stdout.lower())

    def test_bench_and_sim_refuse_without_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "results.json")
            proc = run([CLI, "bench", "--output", out], NO_CORE)
            self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
            self.assertFalse(os.path.exists(out),
                             "bench must not write results without core")
            proc = run([sys.executable, BENCH, "--output", out], NO_CORE)
            self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
            self.assertFalse(os.path.exists(out))
        proc = run([CLI, "sim", "--policy", "sundial",
                    "--scenario", "clear", "--seed", "1"], NO_CORE)
        self.assertEqual(proc.returncode, 2, (proc.stdout, proc.stderr))
        self.assertIn("refusing", proc.stderr.lower())

    def test_cli_is_executable(self):
        self.assertTrue(os.access(CLI, os.X_OK), "bin/sundial not executable")


FAKE_CORE = textwrap.dedent(
    '''
    """Fake core with the CONTRACT.md API, for adapter tests only."""
    POLICIES = ["sundial", "sundial_raw", "ntp", "clock"]
    SCENARIOS = ["clear", "cloudy"]

    def run_simulation(policy, scenario, seed=1):
        base = {"sundial": 2.0, "sundial_raw": 9.0, "ntp": 0.1, "clock": 5.0}
        err = base[policy] + seed * 0.01
        return {
            "mean_abs_error_min": err,
            "p95_abs_error_min": err * 2,
            "max_abs_error_min": err * 3,
            "schedule_miss_rate": 0.0,
            "availability": 0.5,
            "readings": 10,
            "corrections": 3,
        }
    '''
)


class AdapterWithCoreTest(unittest.TestCase):
    def _fake_core_env(self, tmp):
        pkg = os.path.join(tmp, "sundial")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "__init__.py"), "w", encoding="utf-8") as fh:
            fh.write(FAKE_CORE)
        env = dict(os.environ)
        env.pop("SUNDIAL_NO_CORE", None)
        env["PYTHONPATH"] = tmp + os.pathsep + env.get("PYTHONPATH", "")
        return env

    def test_bench_writes_results_with_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._fake_core_env(tmp)
            out = os.path.join(tmp, "results.json")
            proc = subprocess.run(
                [sys.executable, BENCH, "--seeds", "1,2", "--output", out],
                cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            with open(out, encoding="utf-8") as fh:
                payload = json.load(fh)
            # Fake core publishes 4 policies x 2 scenarios; 2 seeds.
            self.assertEqual(len(payload["runs"]), 4 * 2 * 2)
            agg = payload["aggregates"]["clear"]["sundial"]
            self.assertAlmostEqual(agg["mean_abs_error_min"], 2.015)
            self.assertIn("ntp", payload["aggregates"]["cloudy"])

    def test_sim_runs_with_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._fake_core_env(tmp)
            proc = subprocess.run(
                [CLI, "sim", "--policy", "ntp", "--scenario", "clear",
                 "--seed", "3"],
                cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["policy"], "ntp")
            self.assertIn("mean_abs_error_min", payload["result"])


if __name__ == "__main__":
    unittest.main()

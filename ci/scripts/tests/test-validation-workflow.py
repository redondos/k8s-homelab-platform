#!/usr/bin/env python3
"""Regression probes for validate steps that used to pass after checking nothing."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
STEPS = yaml.safe_load((ROOT / ".github/workflows/agent-pr-validation.yml").read_text())[
    "jobs"
]["validate"]["steps"]


class ValidationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cwd = Path(self.temp.name)
        self.bin = self.cwd / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"}
        self.env["GITHUB_OUTPUT"] = str(self.cwd / "output")
        self.env["KUBE_VERSION"] = "1.35.5"

    def mock(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def run_step(self, name, start=None):
        code = next(step["run"] for step in STEPS if step["name"] == name)
        if start:
            code = "set -euo pipefail\n" + code[code.index(start):]
        code = code.replace("${{ github.event.pull_request.base.sha }}", "base")
        code = code.replace("${{ github.event.pull_request.head.sha }}", "head")
        code = code.replace("/tmp/", f"{self.cwd}/")
        return subprocess.run(
            ["bash", "-c", code], cwd=self.cwd, env=self.env,
            capture_output=True, text=True,
        )

    def targets(self, path):
        file = self.cwd / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: test\n")
        (self.cwd / "yaml-changed.nul").write_bytes(path.encode() + b"\0")

    def test_changed_names_stay_nul_delimited(self):
        self.mock("git", "printf 'argocd/a b.yaml\\0argocd/a\\nb.yml\\0README.md\\0'")
        result = self.run_step("Detect changed files")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            (self.cwd / "yaml-changed.nul").read_bytes(),
            b"argocd/a b.yaml\0argocd/a\nb.yml\0",
        )
        self.assertIn("3 changed file(s), 2 YAML", result.stdout)

    def test_discovery_failure_is_fatal(self):
        self.mock("git", "exit 2")
        self.assertNotEqual(self.run_step("Detect changed files").returncode, 0)

    def test_changed_file_lists_exclude_deleted_paths(self):
        code = next(step["run"] for step in STEPS if step["name"] == "Detect changed files")
        self.assertIn("git diff --name-only --diff-filter=d", code)

    def test_argocd_cm_guard_still_triggers_on_deletions(self):
        code = next(
            step["run"] for step in STEPS if step["name"] == "argocd-cm keys land in argocd-cm"
        )
        self.assertIn('git diff --name-only -z "$BASE_SHA" "$HEAD_SHA"', code)
        self.assertNotIn("--diff-filter", code)

    def test_gitleaks_empty_commit_range_is_fatal(self):
        self.mock("git", "echo 0")
        result = self.run_step("gitleaks", "base=")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("commit range is empty", result.stdout)

    def test_kubeconform_requires_validated_resources(self):
        self.targets("resources/test.yaml")
        for valid, expected in [(0, False), (1, True)]:
            with self.subTest(valid=valid):
                self.mock(
                    "kubeconform", f"""echo '{{"summary":{{"valid":{valid},"skipped":1}}}}'"""
                )
                result = self.run_step("kubeconform validate raw manifests")
                self.assertEqual(result.returncode == 0, expected, result.stdout + result.stderr)

    def test_kubeconform_exit_failure_is_not_hidden_by_tee(self):
        self.targets("resources/test.yaml")
        self.mock("kubeconform", """echo '{"summary":{"valid":1}}'; exit 2""")
        self.assertNotEqual(self.run_step("kubeconform validate raw manifests").returncode, 0)

    def test_calico_schema_added_only_for_calico_files(self):
        self.mock(
            "kubeconform",
            f"""echo "$@" > {self.cwd}/kc-args; echo '{{"summary":{{"valid":1}}}}'""",
        )
        for body, expected in [
            ("apiVersion: crd.projectcalico.org/v1\nkind: GlobalNetworkPolicy\n", True),
            ("apiVersion: metallb.io/v1beta2\nkind: BGPPeer\n", False),
        ]:
            with self.subTest(expected=expected):
                self.targets("resources/test.yaml")
                (self.cwd / "resources/test.yaml").write_text(body)
                result = self.run_step("kubeconform validate raw manifests")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                args = (self.cwd / "kc-args").read_text()
                self.assertEqual("projectcalico.org/{{.ResourceKind}}_v3.json" in args, expected)

    def test_no_relevant_raw_manifest_is_an_explicit_skip(self):
        (self.cwd / "yaml-changed.nul").write_bytes(b"docs/test.yaml\0")
        result = self.run_step("kubeconform validate raw manifests")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no eligible changed manifests", result.stdout)

    def test_empty_chart_is_fatal(self):
        self.targets("argocd/test/app/app.yaml")
        self.mock("yq", """case "$1" in
          '.chartPath // ""') echo '' ;;
          *) echo test ;;
        esac""")
        self.mock("helm", "exit 0")
        self.mock("kubeconform", """echo '{"summary":{"valid":0,"skipped":0}}'""")
        result = self.run_step("Helm template + validate (changed apps)")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rendered chart validated zero resources", result.stdout, result.stderr)

    def test_missing_or_empty_kyverno_inventory_is_fatal(self):
        for body in ["exit 2", "exit 0"]:
            with self.subTest(body=body):
                self.mock("find", body)
                self.assertNotEqual(self.run_step("Kyverno policy tests").returncode, 0)

    def test_kyverno_suite_must_execute_tests(self):
        suite = self.cwd / "suite.tests"
        suite.mkdir()
        self.mock("find", f"printf '%s\\0' '{suite}'")
        for count, expected in [(0, False), (1, True)]:
            with self.subTest(count=count):
                self.mock(
                    "kyverno", f"echo 'Test Summary: {count} tests passed and 0 tests failed'"
                )
                result = self.run_step("Kyverno policy tests")
                self.assertEqual(result.returncode == 0, expected, result.stdout + result.stderr)

    def test_malformed_kubeconform_output_is_fatal(self):
        self.targets("resources/test.yaml")
        self.mock("kubeconform", "echo not-json")
        self.assertNotEqual(self.run_step("kubeconform validate raw manifests").returncode, 0)

    def test_tree_scanners_reject_empty_inventories(self):
        for script in [
            "check-database-volumes-retain.py",
            "check-insecure-flags-justified.py",
            "check-emptydir-readonly-staging.py",
        ]:
            with self.subTest(script=script):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / script)], cwd=self.cwd,
                    capture_output=True, text=True,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("::error", result.stdout)

    def test_database_scanner_counts_only_cnpg_clusters(self):
        manifest = self.cwd / "argocd/test/psql.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text("apiVersion: example.io/v1\nkind: Cluster\nmetadata:\n  name: test\n")
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/check-database-volumes-retain.py")],
            cwd=self.cwd,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("no CNPG Cluster manifests checked", result.stdout)


if __name__ == "__main__":
    unittest.main()

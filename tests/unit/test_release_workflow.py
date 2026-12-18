"""Offline tests for release version guards and downloadable asset metadata."""

import configparser
from contextlib import chdir
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
RELEASE = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
METADATA_SCRIPT = next(
    step["run"]
    for step in RELEASE["jobs"]["build"]["steps"]
    if step.get("id") == "release"
)
PUBLISH_SCRIPT = RELEASE["jobs"]["publish"]["steps"][-1]["run"]


class ReleaseWorkflowTests(TestCase):
    def prepare(self, root, version, wheel_names=None):
        source = root / "src" / "capacity-fallback"
        source.mkdir(parents=True)
        config = configparser.ConfigParser()
        config["metadata"] = {"version": version}
        with (source / "setup.cfg").open("w", encoding="utf-8") as stream:
            config.write(stream)
        dist = root / "dist"
        dist.mkdir()
        for name in wheel_names or [f"capacity_fallback-{version}-py3-none-any.whl"]:
            (dist / name).write_bytes(b"synthetic-checked-wheel")
        return dist

    def run_metadata(self, root, *, prerelease):
        environment = {
            "PRERELEASE": "true" if prerelease else "false",
            "GITHUB_REPOSITORY": "example/capacity-fallback",
            "GITHUB_SERVER_URL": "https://github.example",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_OUTPUT": str(root / "outputs"),
        }
        with chdir(root), patch.dict(os.environ, environment):
            exec(compile(METADATA_SCRIPT, str(WORKFLOW), "exec"), {"__name__": "__main__"})

    def run_publish(self, root, *, tag_conflict=False):
        stub = (
            'gh() {\n'
            '  printf "%s\\n" "$*" >> "$CALL_LOG"\n'
            '  if [ "$1" = "api" ] && [ "$TAG_CONFLICT" = "true" ]; then return 1; fi\n'
            '  return 0\n'
            '}\n'
        )
        script = root / "publish.sh"
        script.write_text(stub + PUBLISH_SCRIPT, encoding="utf-8", newline="\n")
        bash = shutil.which("bash")
        if bash is None:
            raise RuntimeError("Bash is required to test the Linux publishing job.")
        return subprocess.run(
            [bash, "-e", "-o", "pipefail", script.name],
            cwd=root,
            env={
                **os.environ,
                "CALL_LOG": str(root / "calls"),
                "TAG_CONFLICT": "true" if tag_conflict else "false",
                "GH_REPO": "example/capacity-fallback",
                "RELEASE_TAG": "v0.1.0.dev0",
                "RELEASE_WHEEL": "capacity_fallback-0.1.0.dev0-py3-none-any.whl",
                "PRERELEASE": "true",
                "GITHUB_SHA": "a" * 40,
                "GITHUB_SERVER_URL": "https://github.example",
                "GITHUB_STEP_SUMMARY": str(root / "summary"),
            },
            check=False,
            capture_output=True,
            text=True,
        )

    def test_preview_notes_point_to_the_versioned_wheel_and_checksum_matches(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            dist = self.prepare(root, "0.1.0.dev0")
            self.run_metadata(root, prerelease=True)
            wheel = next(dist.glob("*.whl"))
            self.assertEqual(
                (dist / "SHA256SUMS").read_text(encoding="utf-8"),
                f"{hashlib.sha256(wheel.read_bytes()).hexdigest()}  {wheel.name}\n",
            )
            notes = (dist / "RELEASE_NOTES.md").read_text(encoding="utf-8")
            self.assertIn(
                "https://github.example/example/capacity-fallback/releases/download/"
                f"v0.1.0.dev0/{wheel.name}",
                notes,
            )
            self.assertIn("az extension add --upgrade --source", notes)
            self.assertIn("provisional schema gates", notes)
            self.assertEqual(
                (root / "outputs").read_text(encoding="utf-8"),
                f"tag=v0.1.0.dev0\nwheel={wheel.name}\n",
            )

    def test_development_and_release_candidate_versions_cannot_be_marked_stable(self):
        for version in ("0.1.0.dev0", "1.0.0rc1"):
            with self.subTest(version=version), TemporaryDirectory() as directory:
                root = Path(directory)
                dist = self.prepare(root, version)
                with self.assertRaisesRegex(SystemExit, "must be published as a preview"):
                    self.run_metadata(root, prerelease=False)
                self.assertFalse((dist / "SHA256SUMS").exists())
                self.assertFalse((root / "outputs").exists())

    def test_stable_version_can_be_explicitly_published_as_stable(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root, "1.0.0")
            self.run_metadata(root, prerelease=False)
            self.assertIn("tag=v1.0.0\n", (root / "outputs").read_text(encoding="utf-8"))

    def test_mismatched_or_extra_wheels_fail_before_preparing_publication(self):
        for names in (
            ["capacity_fallback-9.0.0-py3-none-any.whl"],
            ["capacity_fallback-0.1.0.dev0-py3-none-any.whl", "unexpected.whl"],
        ):
            with self.subTest(names=names), TemporaryDirectory() as directory:
                root = Path(directory)
                dist = self.prepare(root, "0.1.0.dev0", names)
                with self.assertRaisesRegex(SystemExit, "exactly the wheel matching"):
                    self.run_metadata(root, prerelease=True)
                self.assertFalse((dist / "SHA256SUMS").exists())
                self.assertFalse((root / "outputs").exists())

    @skipUnless(sys.platform == "linux", "The release publishing job runs Bash on Linux.")
    def test_publication_creates_a_commit_bound_tag_and_uploads_before_publishing(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root, "0.1.0.dev0")
            self.run_metadata(root, prerelease=True)
            result = self.run_publish(root)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            calls = (root / "calls").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 3)
            self.assertIn(f"-f sha={'a' * 40}", calls[0])
            self.assertIn(
                "release create v0.1.0.dev0 capacity_fallback-0.1.0.dev0-py3-none-any.whl SHA256SUMS",
                calls[1],
            )
            self.assertIn("--draft --latest=false", calls[1])
            self.assertIn("--prerelease", calls[1])
            self.assertEqual(calls[2], "release edit v0.1.0.dev0 --draft=false --latest=false")
            self.assertIn("az extension add --source", (root / "summary").read_text(encoding="utf-8"))

    @skipUnless(sys.platform == "linux", "The release publishing job runs Bash on Linux.")
    def test_bad_checksum_or_existing_tag_prevents_release_creation(self):
        for failure in ("checksum", "tag"):
            with self.subTest(failure=failure), TemporaryDirectory() as directory:
                root = Path(directory)
                dist = self.prepare(root, "0.1.0.dev0")
                self.run_metadata(root, prerelease=True)
                if failure == "checksum":
                    next(dist.glob("*.whl")).write_bytes(b"modified-after-validation")
                result = self.run_publish(root, tag_conflict=failure == "tag")
                self.assertNotEqual(result.returncode, 0)
                call_log = root / "calls"
                calls = call_log.read_text(encoding="utf-8") if call_log.exists() else ""
                self.assertNotIn("release create", calls)
                self.assertNotIn("release edit", calls)
                self.assertFalse((root / "summary").exists())

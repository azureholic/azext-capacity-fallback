"""Offline tests for release version guards and downloadable asset metadata."""

import configparser
from contextlib import chdir
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
RELEASE = yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
METADATA_SCRIPT = next(
    step["run"]
    for step in RELEASE["jobs"]["build"]["steps"]
    if step.get("id") == "release"
)
PUBLISH_SCRIPT = RELEASE["jobs"]["publish"]["steps"][-1]["run"]
ARTIFACT_GUARD = RELEASE["jobs"]["publish"]["steps"][0]["run"]


class ReleaseWorkflowTests(TestCase):
    def test_artifact_selection_rejects_empty_zero_or_multiple_ids_before_download(self):
        for value in ("", "0", "12,13", "42"):
            with self.subTest(value=value), patch.dict(os.environ, {"RELEASE_ARTIFACT": value}):
                if value == "42":
                    exec(compile(ARTIFACT_GUARD, str(WORKFLOW), "exec"), {"__name__": "__main__"})
                else:
                    with self.assertRaisesRegex(SystemExit, "one positive build artifact ID"):
                        exec(compile(ARTIFACT_GUARD, str(WORKFLOW), "exec"), {"__name__": "__main__"})

    def test_release_lock_preserves_direct_pins_and_requires_sha256_for_every_package(self):
        locked = {}
        text = (ROOT / "tests" / "requirements-release.txt").read_text(encoding="utf-8")
        for line in text.replace("\\\n", "").splitlines():
            requirement, *hashes = line.split("--hash=")
            parsed = Requirement(requirement.strip())
            self.assertEqual(len(parsed.specifier), 1)
            self.assertTrue(all(specifier.operator == "==" for specifier in parsed.specifier))
            self.assertTrue(hashes)
            for value in hashes:
                self.assertRegex(value.strip(), r"^sha256:[0-9a-f]{64}$")
            locked[canonicalize_name(parsed.name)] = parsed
        for line in (ROOT / "tests" / "requirements-ci.txt").read_text(encoding="utf-8").splitlines():
            direct = Requirement(line)
            self.assertEqual(locked[canonicalize_name(direct.name)].specifier, direct.specifier)

    def prepare(self, root, version, wheel_names=None, *, preview=True):
        source = root / "src" / "capacity-fallback"
        source.mkdir(parents=True)
        config = configparser.ConfigParser()
        config["metadata"] = {"version": version}
        with (source / "setup.cfg").open("w", encoding="utf-8") as stream:
            config.write(stream)
        dist = root / "dist"
        dist.mkdir()
        for name in wheel_names or [f"capacity_fallback-{version}-py3-none-any.whl"]:
            with ZipFile(dist / name, "w") as archive:
                archive.writestr(
                    "azext_capacity_fallback/azext_metadata.json",
                    json.dumps({"azext.isPreview": preview}),
                )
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
        outputs = dict(
            line.split("=", 1) for line in (root / "outputs").read_text(encoding="utf-8").splitlines()
        )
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
                "EXPECTED_SHA256": outputs["sha256"],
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
            digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
            self.assertEqual(
                (dist / "SHA256SUMS").read_text(encoding="utf-8"),
                f"{digest} *{wheel.name}\n",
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
                f"tag=v0.1.0.dev0\nwheel={wheel.name}\nsha256={digest}\n",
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
            self.prepare(root, "1.0.0", preview=False)
            self.run_metadata(root, prerelease=False)
            self.assertIn("tag=v1.0.0\n", (root / "outputs").read_text(encoding="utf-8"))

    def test_stable_publication_rejects_a_preview_wheel_despite_a_final_version(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            dist = self.prepare(root, "1.0.0", preview=True)
            with self.assertRaisesRegex(SystemExit, "disable Preview metadata"):
                self.run_metadata(root, prerelease=False)
            self.assertFalse((dist / "SHA256SUMS").exists())
            self.assertFalse((root / "outputs").exists())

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
    def test_publication_creates_a_commit_bound_tag_and_publishes_only_its_uploaded_release(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root, "0.1.0.dev0")
            self.run_metadata(root, prerelease=True)
            result = self.run_publish(root)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            calls = (root / "calls").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(calls), 2)
            self.assertIn(f"-f sha={'a' * 40}", calls[0])
            self.assertIn(
                "release create v0.1.0.dev0 capacity_fallback-0.1.0.dev0-py3-none-any.whl SHA256SUMS",
                calls[1],
            )
            self.assertIn("--latest=false", calls[1])
            self.assertIn("--prerelease", calls[1])
            self.assertNotIn("--draft", calls[1])
            self.assertFalse(any("release edit" in call for call in calls))
            self.assertIn("az extension add --source", (root / "summary").read_text(encoding="utf-8"))

    @skipUnless(sys.platform == "linux", "The release publishing job runs Bash on Linux.")
    def test_bad_checksum_wrong_manifest_or_existing_tag_prevents_release_creation(self):
        for failure in ("checksum", "manifest", "replaced-bundle", "tag"):
            with self.subTest(failure=failure), TemporaryDirectory() as directory:
                root = Path(directory)
                dist = self.prepare(root, "0.1.0.dev0")
                self.run_metadata(root, prerelease=True)
                if failure == "checksum":
                    next(dist.glob("*.whl")).write_bytes(b"modified-after-validation")
                elif failure == "replaced-bundle":
                    wheel = next(dist.glob("*.whl"))
                    wheel.write_bytes(b"replaced-wheel")
                    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
                    (dist / "SHA256SUMS").write_text(f"{digest} *{wheel.name}\n", encoding="utf-8")
                elif failure == "manifest":
                    other = dist / "other.whl"
                    other.write_bytes(b"unrelated-file")
                    digest = hashlib.sha256(other.read_bytes()).hexdigest()
                    (dist / "SHA256SUMS").write_text(f"{digest}  {other.name}\n", encoding="utf-8")
                result = self.run_publish(root, tag_conflict=failure == "tag")
                self.assertNotEqual(result.returncode, 0)
                call_log = root / "calls"
                calls = call_log.read_text(encoding="utf-8") if call_log.exists() else ""
                self.assertNotIn("release create", calls)
                self.assertNotIn("release edit", calls)
                self.assertFalse((root / "summary").exists())

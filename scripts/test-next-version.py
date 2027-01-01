#!/usr/bin/env python3
"""Unit tests for scripts/next-version.py."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).with_name("next-version.py")
spec = importlib.util.spec_from_file_location("next_version", SCRIPT)
assert spec is not None and spec.loader is not None
nv = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = nv
spec.loader.exec_module(nv)


def assert_eq(got, want, msg):
    if got != want:
        raise AssertionError(f"{msg}: expected {want!r}, got {got!r}")


def run_tests() -> None:
    # SemVer sorting and ignoring rolling/canary/non-semver tags
    tags = ["canary", "canary-20270101-9b608b2", "v0.1.0-beta.2", "v0.1.0-beta.10", "v0.1.0-beta.1", "notes"]
    assert_eq(nv.compute_next("beta", tags)["version"], "0.1.0-beta.11", "numeric beta bump")
    assert_eq(nv.compute_next("beta", tags)["prev_tag"], "v0.1.0-beta.10", "highest numeric beta")
    assert_eq(nv.compute_next("rc", tags)["version"], "0.1.0-rc.1", "promote beta to rc.1")
    assert_eq(nv.compute_next("patch", tags)["version"], "0.1.0", "graduate beta to stable 0.1.0")
    assert_eq(nv.compute_next("minor", tags)["version"], "0.2.0", "minor bump from beta")
    assert_eq(nv.compute_next("major", tags)["version"], "1.0.0", "major bump from beta")
    assert_eq(nv.compute_next("canary-base", tags)["version"], "0.1.0", "canary base on beta line")

    # Stable precedence > prerelease; next bumps from stable 0.1.0
    stable_tags = ["canary", "v0.1.0-beta.1", "v0.1.0-rc.1", "v0.1.0"]
    assert_eq(nv.compute_next("beta", stable_tags)["version"], "0.2.0-beta.1", "next beta after stable")
    assert_eq(nv.compute_next("rc", stable_tags)["version"], "0.2.0-rc.1", "next rc after stable")
    assert_eq(nv.compute_next("patch", stable_tags)["version"], "0.1.1", "patch bump after stable")
    assert_eq(nv.compute_next("minor", stable_tags)["version"], "0.2.0", "minor bump after stable")
    assert_eq(nv.compute_next("major", stable_tags)["version"], "1.0.0", "major bump after stable")
    assert_eq(nv.compute_next("canary-base", stable_tags)["version"], "0.1.1", "canary base after stable")

    # Never regress from rc.1 back to beta.1 on the same version
    rc_tags = ["v0.1.0-beta.2", "v0.1.0-rc.1"]
    assert_eq(nv.compute_next("rc", rc_tags)["version"], "0.1.0-rc.2", "increment rc")
    assert_eq(nv.compute_next("beta", rc_tags)["version"], "0.2.0-beta.1", "beta after rc advances minor")

    # Empty repository uses base version
    assert_eq(nv.compute_next("beta", [], base_version="0.1.0")["version"], "0.1.0-beta.1", "first beta")
    assert_eq(nv.compute_next("patch", [], base_version="0.1.0")["version"], "0.1.0", "first stable")
    assert_eq(nv.compute_next("canary-base", [], base_version="0.1.0")["version"], "0.1.0", "first canary base")

    # Custom version (including hyphenated prerelease identifiers and backport prev_tag)
    custom = nv.compute_next("custom", stable_tags, custom_version="v0.2.0-rc-1")
    assert_eq(custom["version"], "0.2.0-rc-1", "custom hyphenated prerelease")
    assert_eq(custom["tag"], "v0.2.0-rc-1", "custom tag")
    assert_eq(custom["is_prerelease"], True, "custom prerelease flag")
    backport = nv.compute_next("custom", ["v0.1.0", "v0.2.0"], custom_version="v0.1.1")
    assert_eq(backport["prev_tag"], "v0.1.0", "backport prev_tag picks highest tag below chosen")

    # Invalid inputs raise ValueError
    for bad_args in [
        ("custom", stable_tags, "0.1.0", ""),
        ("custom", stable_tags, "0.1.0", "0.1.0-beta.01"),
        ("custom", stable_tags, "0.1.0", "../evil"),
        ("beta", stable_tags, "0.1.0", "0.2.0"),
    ]:
        try:
            nv.compute_next(*bad_args)
            raise AssertionError(f"Expected ValueError for {bad_args}")
        except ValueError:
            pass

    # CLI JSON mode via stdin
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--type", "beta", "--tags-stdin", "--json"],
        input="canary\nv0.1.0-beta.1\n",
        text=True,
        capture_output=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert_eq(out, {"version": "0.1.0-beta.2", "tag": "v0.1.0-beta.2", "prev_tag": "v0.1.0-beta.1", "is_prerelease": True}, "CLI JSON output")

    print("ok: scripts/next-version.py checks passed")


if __name__ == "__main__":
    run_tests()

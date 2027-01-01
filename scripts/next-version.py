#!/usr/bin/env python3
"""SemVer 2.0 release version calculator for Prefaix GitHub Actions workflows.

Reads existing git/release tag names (ignoring rolling tags like `canary`) and
computes the next release version (or canary base version) monotonically.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from typing import Iterable

SEMVER_RE = re.compile(
    r"^v?(?P<major>0|[1-9][0-9]*)\.(?P<minor>0|[1-9][0-9]*)\.(?P<patch>0|[1-9][0-9]*)"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    pre: str | None = None

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-{self.pre}" if self.pre else base

    @property
    def tag(self) -> str:
        return f"v{self}"

    @property
    def is_prerelease(self) -> bool:
        return self.pre is not None

    def sort_key(self) -> tuple:
        # SemVer 2.0 §11: stable release has higher precedence than prerelease.
        if self.pre is None:
            return (self.major, self.minor, self.patch, 1, ())
        parts = []
        for ident in self.pre.split("."):
            if ident.isdigit():
                parts.append((0, int(ident), ""))
            else:
                parts.append((1, 0, ident))
        return (self.major, self.minor, self.patch, 0, tuple(parts))


def parse_semver(raw: str, require_v_prefix: bool = False) -> SemVer | None:
    s = raw.strip()
    if not s:
        return None
    if require_v_prefix and not s.startswith("v"):
        return None
    m = SEMVER_RE.match(s)
    if not m:
        return None
    pre = m.group("pre")
    if pre is not None:
        # SemVer 2.0 §9: numeric prerelease identifiers must not include leading zeroes.
        for ident in pre.split("."):
            if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
                return None
    return SemVer(
        major=int(m.group("major")),
        minor=int(m.group("minor")),
        patch=int(m.group("patch")),
        pre=pre,
    )


def highest_version_tag(tags: Iterable[str]) -> SemVer | None:
    parsed: list[SemVer] = []
    for t in tags:
        v = parse_semver(t, require_v_prefix=True)
        if v is not None:
            parsed.append(v)
    if not parsed:
        return None
    return max(parsed, key=lambda v: v.sort_key())


def next_prerelease(latest: SemVer, label: str) -> SemVer:
    if latest.pre is None:
        return SemVer(latest.major, latest.minor + 1, 0, f"{label}.1")

    m = re.match(rf"^{re.escape(label)}\.(0|[1-9][0-9]*)$", latest.pre)
    if m:
        return SemVer(latest.major, latest.minor, latest.patch, f"{label}.{int(m.group(1)) + 1}")

    candidate = SemVer(latest.major, latest.minor, latest.patch, f"{label}.1")
    if candidate.sort_key() > latest.sort_key():
        return candidate
    return SemVer(latest.major, latest.minor + 1, 0, f"{label}.1")


def compute_next(
    release_type: str,
    tags: Iterable[str],
    base_version: str = "0.1.0",
    custom_version: str = "",
) -> dict[str, object]:
    parsed_tags = [v for t in tags if (v := parse_semver(t, require_v_prefix=True)) is not None]
    latest = max(parsed_tags, key=lambda v: v.sort_key()) if parsed_tags else None

    base = parse_semver(base_version, require_v_prefix=False)
    if base is None:
        raise ValueError(f"Invalid base version: {base_version!r}")

    if release_type == "custom":
        if not custom_version.strip():
            raise ValueError("release_type 'custom' requires --version.")
        chosen = parse_semver(custom_version, require_v_prefix=False)
        if chosen is None:
            raise ValueError(f"Invalid SemVer release version: {custom_version!r}")
    else:
        if custom_version.strip():
            raise ValueError(
                f"Pass --type custom when specifying an explicit --version ({custom_version!r})."
            )
        if latest is None:
            if release_type == "beta":
                chosen = SemVer(base.major, base.minor, base.patch, "beta.1")
            elif release_type == "rc":
                chosen = SemVer(base.major, base.minor, base.patch, "rc.1")
            elif release_type in ("patch", "minor", "canary-base"):
                chosen = SemVer(base.major, base.minor, base.patch)
            elif release_type == "major":
                chosen = SemVer(max(base.major, 1), 0, 0)
            else:
                raise ValueError(f"Unsupported release_type: {release_type!r}")
        else:
            if release_type == "beta":
                chosen = next_prerelease(latest, "beta")
            elif release_type == "rc":
                chosen = next_prerelease(latest, "rc")
            elif release_type == "patch":
                if latest.is_prerelease:
                    # Graduate active prerelease line (e.g. 0.1.0-beta.1 -> 0.1.0).
                    chosen = SemVer(latest.major, latest.minor, latest.patch)
                else:
                    chosen = SemVer(latest.major, latest.minor, latest.patch + 1)
            elif release_type == "minor":
                chosen = SemVer(latest.major, latest.minor + 1, 0)
            elif release_type == "major":
                chosen = SemVer(latest.major + 1, 0, 0)
            elif release_type == "canary-base":
                if latest.is_prerelease:
                    chosen = SemVer(latest.major, latest.minor, latest.patch)
                else:
                    chosen = SemVer(latest.major, latest.minor, latest.patch + 1)
            else:
                raise ValueError(f"Unsupported release_type: {release_type!r}")

    older = [v for v in parsed_tags if v.sort_key() < chosen.sort_key()]
    prev_tag = max(older, key=lambda v: v.sort_key()).tag if older else ""

    return {
        "version": str(chosen),
        "tag": chosen.tag,
        "prev_tag": prev_tag,
        "is_prerelease": chosen.is_prerelease,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute next SemVer release version.")
    parser.add_argument(
        "--type",
        dest="release_type",
        required=True,
        choices=["beta", "rc", "patch", "minor", "major", "custom", "canary-base"],
    )
    parser.add_argument("--version", dest="custom_version", default="")
    parser.add_argument("--base", dest="base_version", default="0.1.0")
    parser.add_argument("--tags-stdin", action="store_true", help="Read newline-separated tags from stdin")
    parser.add_argument("--tag", action="append", default=[], help="Existing tag (repeatable)")
    parser.add_argument("--json", dest="as_json", action="store_true")
    args = parser.parse_args(argv)

    tags = list(args.tag)
    if args.tags_stdin:
        tags.extend(line.strip() for line in sys.stdin if line.strip())

    try:
        res = compute_next(
            release_type=args.release_type,
            tags=tags,
            base_version=args.base_version,
            custom_version=args.custom_version,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps(res))
    else:
        print(res["version"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

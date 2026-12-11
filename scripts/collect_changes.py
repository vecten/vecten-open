#!/usr/bin/env python3
"""Turn the changes/ fragments and any [Unreleased] entries into a version's changelog section."""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Keep a Changelog's sections, in the order it gives them.
SECTIONS = ("added", "changed", "deprecated", "removed", "fixed", "security")
FRAGMENT_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*\.(?P<section>[a-z]+)\.md$")
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
UNRELEASED_HEADING = "## [Unreleased]\n"
UNRELEASED_LINK = re.compile(
    r"^\[Unreleased\]: (?P<repo>\S+)/compare/v(?P<previous>\S+)\.\.\.HEAD$", re.M
)
# Explains the folder to contributors; every other file in it is a fragment.
FOLDER_README = "README.md"
CONFIG_ERROR_EXIT = 2


class ChangelogError(Exception):
    """A fragment, the changelog or the version cannot make a release section."""


@dataclass(frozen=True, slots=True)
class Fragment:
    name: str
    section: str
    entry: str


def parse_fragment(name: str, text: str) -> Fragment:
    """One file of changes/: `<name>.<section>.md`, holding one or more `- ` entries."""
    match = FRAGMENT_NAME.match(name)
    if match is None:
        raise ChangelogError(f"{name}: expected a name of the form <name>.<section>.md")
    section = match["section"]
    if section not in SECTIONS:
        raise ChangelogError(f"{name}: the section must be one of {', '.join(SECTIONS)}")
    entry = text.strip()
    if not entry:
        raise ChangelogError(f"{name} is empty")
    if not entry.startswith("- "):
        raise ChangelogError(f"{name}: an entry must start with '- '")
    return Fragment(name=name, section=section, entry=entry)


def load_fragments(changes: Path) -> list[Fragment]:
    """Every fragment in `changes`, sorted by file name so the order never depends on the disk."""
    paths = sorted(p for p in changes.iterdir() if p.is_file() and p.name != FOLDER_README)
    return [parse_fragment(path.name, path.read_text()) for path in paths]


def release_changelog(
    changelog: str, fragments: Sequence[Fragment], version: str, date: str
) -> str:
    """The changelog with `version`'s section under an emptied [Unreleased], and its links."""
    if not VERSION.match(version):
        raise ChangelogError(f"version {version!r} is not X.Y.Z")
    if f"## [{version}]" in changelog:
        raise ChangelogError(f"CHANGELOG.md already has a section for {version}")
    head, unreleased, rest = _split_unreleased(changelog)
    entries = _unreleased_entries(unreleased)
    for fragment in sorted(fragments, key=lambda f: f.name):
        entries[fragment.section].append(fragment.entry)
    if not any(entries.values()):
        raise ChangelogError(
            "nothing to release: no fragments in changes/ and no [Unreleased] entries"
        )
    section = f"## [{version}] - {date}\n\n" + "".join(
        f"### {name.capitalize()}\n\n" + "\n".join(entries[name]) + "\n\n"
        for name in SECTIONS
        if entries[name]
    )
    return head + UNRELEASED_HEADING + "\n" + section + _move_links(rest, version)


def _split_unreleased(changelog: str) -> tuple[str, str, str]:
    start = changelog.find(UNRELEASED_HEADING)
    if start < 0:
        raise ChangelogError("CHANGELOG.md has no '## [Unreleased]' heading")
    body_start = start + len(UNRELEASED_HEADING)
    next_heading = changelog.find("\n## [", body_start)
    if next_heading < 0:
        raise ChangelogError("CHANGELOG.md has no released version below [Unreleased]")
    return (
        changelog[:start],
        changelog[body_start : next_heading + 1],
        changelog[next_heading + 1 :],
    )


def _unreleased_entries(body: str) -> dict[str, list[str]]:
    entries: dict[str, list[str]] = {name: [] for name in SECTIONS}
    current: str | None = None
    for line in body.splitlines():
        if line.startswith("### "):
            current = line[4:].strip().lower()
            if current not in SECTIONS:
                raise ChangelogError(f"[Unreleased] has an unknown section {line!r}")
        elif not line.strip():
            continue
        elif current is None:
            raise ChangelogError(f"[Unreleased] has an entry outside a section: {line!r}")
        elif line.startswith("- ") or not entries[current]:
            entries[current].append(line)
        else:
            entries[current][-1] += "\n" + line
    return entries


def _move_links(rest: str, version: str) -> str:
    match = UNRELEASED_LINK.search(rest)
    if match is None:
        raise ChangelogError(
            "CHANGELOG.md has no '[Unreleased]: <repo>/compare/v<version>...HEAD' link"
        )
    repo, previous = match["repo"], match["previous"]
    links = (
        f"[Unreleased]: {repo}/compare/v{version}...HEAD\n"
        f"[{version}]: {repo}/compare/v{previous}...v{version}"
    )
    return rest[: match.start()] + links + rest[match.end() :]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="the version being released, X.Y.Z")
    parser.add_argument("date", help="its release date, YYYY-MM-DD")
    parser.add_argument("--changelog", type=Path, default=ROOT / "CHANGELOG.md")
    parser.add_argument("--changes", type=Path, default=ROOT / "changes")
    parser.add_argument(
        "--dry-run", action="store_true", help="print the section; write and remove nothing"
    )
    args = parser.parse_args(argv)
    changelog_path: Path = args.changelog
    changes: Path = args.changes
    try:
        fragments = load_fragments(changes)
        released = release_changelog(changelog_path.read_text(), fragments, args.version, args.date)
    except ChangelogError as error:
        print(f"collect changes: {error}", file=sys.stderr)
        return CONFIG_ERROR_EXIT
    if args.dry_run:
        heading = f"## [{args.version}]"
        section = heading + released.split(heading, 1)[1].split("\n## [", 1)[0]
        print(section.strip())
        print(f"\ncollect changes: dry run; would write {changelog_path} and remove "
              f"{len(fragments)} fragment(s) from {changes}")  # fmt: skip
        return 0
    changelog_path.write_text(released)
    for fragment in fragments:
        (changes / fragment.name).unlink()
    print(f"collect changes: {len(fragments)} fragment(s) into {args.version} in {changelog_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

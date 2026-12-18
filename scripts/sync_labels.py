#!/usr/bin/env python3
"""Create or update the repository's GitHub labels from .github/labels.yml; never delete one."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

LABELS_FILE = Path(".github/labels.yml")
GH_TIMEOUT_SECONDS = 30
COLOR = re.compile(r"^[0-9a-f]{6}$")
# The file is the generated subset of YAML: a list of name, color and description, each quoted.
FIELD = re.compile(r'^\s*(?:- )?(name|color|description): "(.*)"$')


@dataclass(frozen=True, slots=True)
class Label:
    name: str
    color: str
    description: str


def parse_labels(text: str) -> tuple[Label, ...]:
    entries: list[dict[str, str]] = []
    for line in text.splitlines():
        match = FIELD.match(line)
        if match is None:
            continue
        key, value = match.groups()
        if key == "name":
            entries.append({})
        if not entries:
            raise ValueError(f"{key} before any name: {line!r}")
        entries[-1][key] = value
    labels: list[Label] = []
    for entry in entries:
        missing = {"name", "color", "description"} - entry.keys()
        if missing or not entry["name"]:
            raise ValueError(f"label {entry.get('name')!r} needs a name, color and description")
        if not COLOR.match(entry["color"]):
            raise ValueError(f"label {entry['name']!r} color must be 6 hex digits")
        labels.append(Label(entry["name"], entry["color"], entry["description"]))
    names = [label.name for label in labels]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"duplicate labels: {duplicates}")
    return tuple(labels)


def label_commands(labels: Sequence[Label]) -> list[list[str]]:
    return [
        [
            "gh",
            "label",
            "create",
            label.name,
            "--color",
            label.color,
            "--description",
            label.description,
            "--force",
        ]
        for label in labels
    ]


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true", help="run the commands (default: list them)"
    )
    arguments = parser.parse_args(argv)
    try:
        commands = label_commands(parse_labels(LABELS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        print(f"{LABELS_FILE}: {error}", file=sys.stderr)
        return 2
    for command in commands:
        print(" ".join(command[:4]) + f" ({command[5]})")
        if arguments.apply:
            subprocess.run(command, check=True, timeout=GH_TIMEOUT_SECONDS)
    if not arguments.apply:
        print("dry run: rerun with --apply (make labels APPLY=1) to create or update these labels")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

import re
from itertools import pairwise
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OPENSPEC = REPO / ".ai/openspec"
CHANGES = OPENSPEC / "changes"
ARCHIVE = CHANGES / "archive"
SPECS = OPENSPEC / "specs"
OPEN_TASK = re.compile(r"^\s*- \[ \]", re.M)
REQUIREMENT = re.compile(r"^### Requirement: (.+?)\s*$", re.M)
SCENARIO = re.compile(r"^#### Scenario: (.+?)\s*$", re.M)
SECTION = re.compile(r"^## (ADDED|MODIFIED|REMOVED|RENAMED) Requirements\s*$", re.M)
RENAME = re.compile(
    r"^- FROM: `?### Requirement: (.+?)`?\s*\n- TO: `?### Requirement: (.+?)`?\s*$", re.M
)

ARCHIVING = (
    "merge its delta specs into .ai/openspec/specs/ and move the folder to "
    ".ai/openspec/changes/archive/<YYYY-MM-DD>-<name>/, carrying any open live check "
    "into a live-checks.md there"
)


def visible_dirs(parent, *skip):
    if not parent.is_dir():
        return []
    return sorted(
        p for p in parent.iterdir() if p.is_dir() and p not in skip and not p.name.startswith(".")
    )


def requirements(text):
    """Map each requirement name in a spec or a delta section to its body."""
    found = list(REQUIREMENT.finditer(text))
    ends = [m.start() for m in found[1:]] + [len(text)]
    return {m.group(1): text[m.end() : end] for m, end in zip(found, ends, strict=True)}


def deltas(changes):
    """Yield (change, capability, operation, name, body) for every requirement in the deltas;
    a rename yields its old name with operation RENAMED and its new name with RENAMED_TO."""
    for change in changes:
        for delta in sorted(change.glob("specs/**/spec.md")):
            capability = delta.parent.relative_to(change / "specs").as_posix()
            text = delta.read_text()
            bounds = [(m.start(), m.group(1)) for m in SECTION.finditer(text)]
            for (start, operation), (end, _) in pairwise([*bounds, (len(text), None)]):
                section = text[start:end]
                if operation == "RENAMED":
                    for old, new in RENAME.findall(section):
                        yield change, capability, "RENAMED", old, ""
                        yield change, capability, "RENAMED_TO", new, ""
                else:
                    for name, body in requirements(section).items():
                        yield change, capability, operation, name, body


def canonical():
    return {
        spec.parent.relative_to(SPECS).as_posix(): requirements(spec.read_text())
        for spec in SPECS.glob("**/spec.md")
    }


def retired_requirements():
    return {
        (capability, name)
        for _, capability, operation, name, _ in deltas(visible_dirs(ARCHIVE))
        if operation in ("REMOVED", "RENAMED")
    }


def test_every_active_change_has_an_open_task():
    finished = []
    for change in visible_dirs(CHANGES, ARCHIVE):
        tasks = change / "tasks.md"
        if not tasks.exists():
            finished.append(f"{change.name} (no tasks.md, so nothing says it is unfinished)")
        elif not OPEN_TASK.search(tasks.read_text()):
            finished.append(f"{change.name} (every task is ticked)")
    assert not finished, f"Archive each finished change ({ARCHIVING}): " + "; ".join(finished)


def test_archived_task_lists_carry_open_checks_in_live_checks():
    open_tasks = [
        f"{change.name}/tasks.md"
        for change in visible_dirs(ARCHIVE)
        if (change / "tasks.md").exists() and OPEN_TASK.search((change / "tasks.md").read_text())
    ]
    assert not open_tasks, (
        "An archived change keeps open checks in live-checks.md, linked from its tasks.md: "
        + ", ".join(open_tasks)
    )


def test_archived_requirements_are_in_the_specs():
    specs, retired = canonical(), retired_requirements()
    missing = [
        f"{change.name}: [{capability}] {name}"
        for change, capability, operation, name, _ in deltas(visible_dirs(ARCHIVE))
        if operation in ("ADDED", "MODIFIED", "RENAMED_TO")
        and (capability, name) not in retired
        and name not in specs.get(capability, {})
    ]
    assert not missing, "Archived without merging into .ai/openspec/specs/: " + "; ".join(missing)


def test_archived_scenarios_are_in_the_specs():
    """Two changes that rewrote one requirement each keep their scenarios in the merged text.
    A scenario an active change also carries arrives when that change is archived."""
    specs, retired = canonical(), retired_requirements()
    pending = {
        (capability, name, scenario)
        for _, capability, _, name, body in deltas(visible_dirs(CHANGES, ARCHIVE))
        for scenario in SCENARIO.findall(body)
    }
    missing = []
    for change, capability, operation, name, body in deltas(visible_dirs(ARCHIVE)):
        if operation not in ("ADDED", "MODIFIED") or (capability, name) in retired:
            continue
        present = set(SCENARIO.findall(specs.get(capability, {}).get(name, "")))
        missing += [
            f"{change.name}: [{capability}] {name}: {scenario}"
            for scenario in SCENARIO.findall(body)
            if scenario not in present and (capability, name, scenario) not in pending
        ]
    assert not missing, "Scenario lost from .ai/openspec/specs/: " + "; ".join(missing)


def test_requirement_names_are_unique_within_a_spec():
    duplicated = []
    for spec in sorted(SPECS.glob("**/spec.md")):
        names = REQUIREMENT.findall(spec.read_text())
        duplicated += [
            f"{spec.relative_to(SPECS).as_posix()}: {name}"
            for name in sorted(set(names))
            if names.count(name) > 1
        ]
    assert not duplicated, "Requirement named twice: " + "; ".join(duplicated)

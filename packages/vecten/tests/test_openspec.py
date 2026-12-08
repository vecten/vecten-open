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
SECTION = re.compile(r"^## (ADDED|MODIFIED|REMOVED|RENAMED) Requirements\s*$", re.M)
RENAMED_FROM = re.compile(r"^- FROM: `?### Requirement: (.+?)`?\s*$", re.M)

ARCHIVING = (
    "merge its delta specs into .ai/openspec/specs/ and move the folder to "
    ".ai/openspec/changes/archive/<YYYY-MM-DD>-<name>/, carrying any open live check "
    "into a live-checks.md there"
)


def active_changes():
    if not CHANGES.is_dir():
        return []
    return sorted(
        p for p in CHANGES.iterdir() if p.is_dir() and p != ARCHIVE and not p.name.startswith(".")
    )


def archived_changes():
    if not ARCHIVE.is_dir():
        return []
    return sorted(p for p in ARCHIVE.iterdir() if p.is_dir() and not p.name.startswith("."))


def delta_sections(path):
    """Yield (operation, requirement name) for each requirement of one delta spec."""
    text = path.read_text()
    bounds = [(m.start(), m.group(1)) for m in SECTION.finditer(text)] + [(len(text), None)]
    for (start, operation), (end, _) in pairwise(bounds):
        body = text[start:end]
        names = RENAMED_FROM.findall(body) if operation == "RENAMED" else REQUIREMENT.findall(body)
        for name in names:
            yield operation, name


def test_every_active_change_has_an_open_task():
    finished = []
    for change in active_changes():
        tasks = change / "tasks.md"
        if not tasks.exists():
            finished.append(f"{change.name} (no tasks.md, so nothing says it is unfinished)")
        elif not OPEN_TASK.search(tasks.read_text()):
            finished.append(f"{change.name} (every task is ticked)")
    assert not finished, f"Archive each finished change ({ARCHIVING}): " + "; ".join(finished)


def test_archived_task_lists_carry_open_checks_in_live_checks():
    open_tasks = [
        f"{change.name}/tasks.md"
        for change in archived_changes()
        if (change / "tasks.md").exists() and OPEN_TASK.search((change / "tasks.md").read_text())
    ]
    assert not open_tasks, (
        "An archived change keeps open checks in live-checks.md, linked from its tasks.md: "
        + ", ".join(open_tasks)
    )


def test_archived_requirements_are_in_the_specs():
    retired = {
        name
        for change in archived_changes()
        for delta in change.glob("specs/**/spec.md")
        for operation, name in delta_sections(delta)
        if operation in ("REMOVED", "RENAMED")
    }
    missing = []
    for change in archived_changes():
        for delta in sorted(change.glob("specs/**/spec.md")):
            capability = delta.parent.relative_to(change / "specs")
            spec = SPECS / capability / "spec.md"
            present = set(REQUIREMENT.findall(spec.read_text())) if spec.exists() else set()
            missing += [
                f"{change.name}: [{capability.as_posix()}] {name}"
                for operation, name in delta_sections(delta)
                if operation in ("ADDED", "MODIFIED") and name not in present | retired
            ]
    assert not missing, "Archived without merging into .ai/openspec/specs/: " + "; ".join(missing)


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

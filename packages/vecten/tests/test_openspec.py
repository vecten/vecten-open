import re
import tomllib
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[3]
OPENSPEC = REPO / ".ai/openspec"
OPEN_TASK = re.compile(r"^\s*- \[ \]", re.M)
REQUIREMENT = re.compile(r"^### Requirement: (.+?)\s*$", re.M)
SCENARIO = re.compile(r"^#### Scenario: (.+?)\s*$", re.M)
SECTION = re.compile(r"^## (ADDED|MODIFIED|REMOVED|RENAMED) Requirements\s*$", re.M)
RENAME = re.compile(
    r"^- FROM: `?### Requirement: (.+?)`?\s*\n- TO: `?### Requirement: (.+?)`?\s*$", re.M
)
LEDGER = "superseded.toml"

ARCHIVING = (
    "merge its delta specs into .ai/openspec/specs/ and move the folder to "
    ".ai/openspec/changes/archive/<YYYY-MM-DD>-<name>/, carrying any open live check "
    "into a live-checks.md there"
)
UNLESS = f"add it to .ai/openspec/specs/, or record in changes/archive/{LEDGER} what replaced it"


def visible_dirs(parent, *skip):
    if not parent.is_dir():
        return []
    return sorted(
        p for p in parent.iterdir() if p.is_dir() and p not in skip and not p.name.startswith(".")
    )


def archived(root):
    return visible_dirs(root / "changes/archive")


def active(root):
    return visible_dirs(root / "changes", root / "changes/archive")


def requirements(text):
    """Map each requirement name in a spec or a delta section to its body."""
    found = list(REQUIREMENT.finditer(text))
    ends = [m.start() for m in found[1:]] + [len(text)]
    return {
        m.group(1): text[m.end() : end] for m, end in zip(found, ends[: len(found)], strict=True)
    }


def deltas(changes):
    """Yield (change, capability, operation, name, body) for every requirement in the deltas;
    a rename yields its old name as RENAMED and its new name as RENAMED_TO."""
    for change in changes:
        for delta in sorted(change.glob("specs/**/spec.md")):
            capability = delta.parent.relative_to(change / "specs").as_posix()
            text = delta.read_text()
            bounds = [(m.start(), m.group(1)) for m in SECTION.finditer(text)]
            for (start, operation), (end, _) in pairwise([*bounds, (len(text), None)]):
                section = text[start:end]
                if operation == "RENAMED":
                    for old, new in RENAME.findall(section):
                        yield change.name, capability, "RENAMED", old, ""
                        yield change.name, capability, "RENAMED_TO", new, ""
                else:
                    for name, body in requirements(section).items():
                        yield change.name, capability, operation, name, body


def canonical(root):
    specs = root / "specs"
    return {
        spec.parent.relative_to(specs).as_posix(): requirements(spec.read_text())
        for spec in specs.glob("**/spec.md")
    }


def demands(changes):
    """What each change requires of the specs: (change, capability, requirement, scenario),
    with scenario None for the requirement itself."""
    out = []
    for change, capability, operation, name, body in deltas(changes):
        if operation in ("ADDED", "MODIFIED", "RENAMED_TO"):
            out.append((change, capability, name, None))
            out += [(change, capability, name, s) for s in SCENARIO.findall(body)]
    return out


def ledger(root):
    path = root / "changes/archive" / LEDGER
    return tomllib.loads(path.read_text()) if path.exists() else {}


def exempt(root):
    entries = ledger(root)
    return {
        (e["change"], e["capability"], e["requirement"], e.get("scenario"))
        for kind in ("superseded", "deferred")
        for e in entries.get(kind, [])
    }


def unmet(root):
    """Demands of archived changes that the specs miss and the ledger does not excuse."""
    specs, excused = canonical(root), exempt(root)
    missing = []
    for change, capability, name, scenario in demands(archived(root)):
        if {(change, capability, name, None), (change, capability, name, scenario)} & excused:
            continue
        body = specs.get(capability, {}).get(name)
        if body is None:
            missing.append(f"{change}: [{capability}] {name}")
        elif scenario is not None and scenario not in SCENARIO.findall(body):
            missing.append(f"{change}: [{capability}] {name}: {scenario}")
    return missing


def stale_removals(root):
    """Requirements an archived change removed or renamed away that are still in the specs
    while no archived change demands them."""
    specs = canonical(root)
    excused = exempt(root)
    wanted = {
        (capability, name)
        for change, capability, name, scenario in demands(archived(root))
        if scenario is None and (change, capability, name, None) not in excused
    }
    return [
        f"{change}: [{capability}] {name}"
        for change, capability, operation, name, _ in deltas(archived(root))
        if operation in ("REMOVED", "RENAMED")
        and (capability, name) not in wanted
        and name in specs.get(capability, {})
    ]


def ledger_errors(root):
    """Entries naming what no delta specified, or a replacement or deferral that does not hold."""
    given = set(demands(archived(root)))
    touched = {
        (change, capability, name)
        for change, capability, operation, name, _ in deltas(archived(root))
        if operation in ("MODIFIED", "REMOVED", "RENAMED")
    }
    carried = set(demands(active(root)))
    active_names = {change.name for change in active(root)}
    errors = []
    entries = ledger(root)
    for kind in ("superseded", "deferred"):
        for e in entries.get(kind, []):
            key = (e["change"], e["capability"], e["requirement"], e.get("scenario"))
            label = f"{kind} {key}"
            if not e.get("reason"):
                errors.append(f"{label}: no reason")
            if key not in given:
                errors.append(f"{label}: {e['change']} does not specify it")
            if kind == "superseded" and (
                e["by"] == e["change"]
                or (e["by"], e["capability"], e["requirement"]) not in touched
            ):
                errors.append(f"{label}: {e['by']} does not modify, remove or rename it")
            if kind == "deferred" and (
                e["to"] not in active_names or (e["to"], *key[1:]) not in carried
            ):
                errors.append(f"{label}: active change {e['to']} does not carry it")
    return errors


def test_every_active_change_has_an_open_task():
    finished = []
    for change in active(OPENSPEC):
        tasks = change / "tasks.md"
        if not tasks.exists():
            finished.append(f"{change.name} (no tasks.md, so nothing says it is unfinished)")
        elif not OPEN_TASK.search(tasks.read_text()):
            finished.append(f"{change.name} (every task is ticked)")
    assert not finished, f"Archive each finished change ({ARCHIVING}): " + "; ".join(finished)


def test_archived_task_lists_carry_open_checks_in_live_checks():
    open_tasks = [
        f"{change.name}/tasks.md"
        for change in archived(OPENSPEC)
        if (change / "tasks.md").exists() and OPEN_TASK.search((change / "tasks.md").read_text())
    ]
    assert not open_tasks, (
        "An archived change keeps open checks in live-checks.md, linked from its tasks.md: "
        + ", ".join(open_tasks)
    )


def test_archived_requirements_and_scenarios_are_in_the_specs():
    missing = unmet(OPENSPEC)
    assert not missing, f"Missing from the specs ({UNLESS}): " + "; ".join(missing)


def test_removed_requirements_are_gone_from_the_specs():
    stale = stale_removals(OPENSPEC)
    assert not stale, "Removed by an archived change but still in the specs: " + "; ".join(stale)


def test_every_superseded_entry_holds():
    errors = ledger_errors(OPENSPEC)
    assert not errors, f"changes/archive/{LEDGER}: " + "; ".join(errors)


def test_requirement_names_are_unique_within_a_spec():
    duplicated = []
    for spec in sorted((OPENSPEC / "specs").glob("**/spec.md")):
        names = REQUIREMENT.findall(spec.read_text())
        duplicated += [
            f"{spec.relative_to(OPENSPEC / 'specs').as_posix()}: {name}"
            for name in sorted(set(names))
            if names.count(name) > 1
        ]
    assert not duplicated, "Requirement named twice: " + "; ".join(duplicated)


def requirement(name, *scenarios):
    text = f"### Requirement: {name}\n\nIt SHALL hold.\n"
    return text + "".join(
        f"\n#### Scenario: {s}\n\n- **WHEN** x\n- **THEN** y\n" for s in scenarios
    )


def delta(operation, body):
    return f"## {operation} Requirements\n\n{body}"


@pytest.fixture
def tree(tmp_path):
    def write(path, text):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    write("specs/cli/x/spec.md", "# cli/x Specification\n\n## Requirements\n")
    return SimpleNamespace(root=tmp_path, write=write)


def spec(tree, *requirement_texts):
    tree.write(
        "specs/cli/x/spec.md",
        "# cli/x Specification\n\n## Requirements\n\n" + "\n".join(requirement_texts),
    )


def test_a_requirement_added_again_after_its_removal_is_demanded(tree):
    tree.write("changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R")))
    tree.write(
        "changes/archive/2026-01-02-x/specs/cli/x/spec.md", delta("REMOVED", requirement("R"))
    )
    tree.write("changes/archive/2026-01-03-y/specs/cli/x/spec.md", delta("ADDED", requirement("R")))
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[superseded]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'by = "2026-01-02-x"\nreason = "Removed."\n',
    )
    assert unmet(tree.root) == ["2026-01-03-y: [cli/x] R"]
    assert ledger_errors(tree.root) == []
    spec(tree, requirement("R"))
    assert unmet(tree.root) == []
    assert stale_removals(tree.root) == []


def test_a_removed_requirement_left_in_the_specs_is_reported(tree):
    tree.write("changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R")))
    tree.write(
        "changes/archive/2026-01-02-x/specs/cli/x/spec.md", delta("REMOVED", requirement("R"))
    )
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[superseded]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'by = "2026-01-02-x"\nreason = "Removed."\n',
    )
    spec(tree, requirement("R"))
    assert stale_removals(tree.root) == ["2026-01-02-x: [cli/x] R"]


def test_a_renamed_scenario_is_excused_only_once_recorded(tree):
    tree.write(
        "changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R", "Old"))
    )
    tree.write(
        "changes/archive/2026-01-02-x/specs/cli/x/spec.md",
        delta("MODIFIED", requirement("R", "New")),
    )
    spec(tree, requirement("R", "New"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R: Old"]
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[superseded]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'scenario = "Old"\nby = "2026-01-02-x"\nreason = "Renamed."\n',
    )
    assert unmet(tree.root) == []
    assert ledger_errors(tree.root) == []


def test_an_active_change_repeating_a_scenario_does_not_excuse_its_loss(tree):
    tree.write(
        "changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R", "S"))
    )
    tree.write("changes/active/specs/cli/x/spec.md", delta("MODIFIED", requirement("R", "S")))
    spec(tree, requirement("R"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R: S"]


def test_a_deferral_holds_only_while_the_active_change_carries_it(tree):
    tree.write(
        "changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("MODIFIED", requirement("R", "S"))
    )
    tree.write("changes/active/specs/cli/x/spec.md", delta("MODIFIED", requirement("R", "S")))
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[deferred]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'scenario = "S"\nto = "active"\nreason = "Belongs to active."\n',
    )
    spec(tree, requirement("R"))
    assert unmet(tree.root) == []
    assert ledger_errors(tree.root) == []
    tree.write("changes/active/specs/cli/x/spec.md", delta("MODIFIED", requirement("R")))
    assert ledger_errors(tree.root) == [
        "deferred ('2026-01-01-w', 'cli/x', 'R', 'S'): active change active does not carry it"
    ]


def test_a_superseded_entry_must_name_a_change_that_touches_it(tree):
    tree.write("changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R")))
    tree.write("changes/archive/2026-01-02-x/specs/cli/x/spec.md", delta("ADDED", requirement("Q")))
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[superseded]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'by = "2026-01-02-x"\nreason = "Wrong."\n',
    )
    assert ledger_errors(tree.root) == [
        "superseded ('2026-01-01-w', 'cli/x', 'R', None): "
        "2026-01-02-x does not modify, remove or rename it"
    ]


def test_a_removal_in_another_capability_excuses_nothing(tree):
    tree.write("changes/archive/2026-01-01-w/specs/cli/x/spec.md", delta("ADDED", requirement("R")))
    tree.write(
        "changes/archive/2026-01-02-x/specs/cli/y/spec.md", delta("REMOVED", requirement("R"))
    )
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R"]


def test_a_rename_needs_its_new_name_in_the_specs(tree):
    tree.write(
        "changes/archive/2026-01-01-w/specs/cli/x/spec.md",
        "## RENAMED Requirements\n\n- FROM: `### Requirement: Old`\n- TO: `### Requirement: New`\n",
    )
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] New"]

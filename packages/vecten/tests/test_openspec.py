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
DATED = re.compile(r"^\d{4}-\d{2}-\d{2}-")
PRESENT = {"ADDED", "MODIFIED", "RENAMED_TO"}
GONE = {"REMOVED", "RENAMED"}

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
    a rename yields its old name as RENAMED, then its new name as RENAMED_TO."""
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
        if operation in PRESENT:
            out.append((change, capability, name, None))
            out += [(change, capability, name, s) for s in SCENARIO.findall(body)]
    return out


def removals(changes):
    """The requirements each change takes out of the specs, as (change, capability, name, None)."""
    return [
        (change, capability, name, None)
        for change, capability, operation, name, _ in deltas(changes)
        if operation in GONE
    ]


def renames(changes):
    """Map (change, capability, old name) to the new name, for every rename."""
    out, old = {}, None
    for change, capability, operation, name, _ in deltas(changes):
        if operation == "RENAMED":
            old = name
        elif operation == "RENAMED_TO":
            out[(change, capability, old)] = name
    return out


def ledger(root):
    path = root / "changes/archive" / LEDGER
    return tomllib.loads(path.read_text()) if path.exists() else {}


def entry_key(entry):
    return (entry["change"], entry["capability"], entry["requirement"], entry.get("scenario"))


def supersessions(root):
    """The ledger as ({key: the change that replaced it}, {deferred keys})."""
    entries = ledger(root)
    return (
        {entry_key(e): e["by"] for e in entries.get("superseded", [])},
        {entry_key(e) for e in entries.get("deferred", [])},
    )


def successors(change, capability, name, superseded, renamed):
    """The changes that took over a requirement `change` specified, by requirement-level
    entries: [(by, its name for the requirement, or None once removed)], stopping at a change
    already met."""
    hops, seen = [], {change}
    while (by := superseded.get((change, capability, name, None))) and by not in seen:
        name = renamed.get((by, capability, name))
        hops.append((by, name))
        if name is None:
            break
        seen.add(by)
        change = by
    return hops


def destination(demand, superseded, deferred, renamed):
    """The requirement a demand must be met under, or None when the ledger excuses it.
    A scenario follows its requirement through a recorded rename."""
    change, capability, name, scenario = demand
    if demand in deferred or demand in superseded:
        return None
    hops = successors(change, capability, name, superseded, renamed)
    return hops[-1][1] if hops else name


def unmet(root):
    """Demands of archived changes that the specs miss and the ledger does not excuse."""
    specs = canonical(root)
    superseded, deferred = supersessions(root)
    renamed = renames(archived(root))
    missing = []
    for demand in demands(archived(root)):
        target = destination(demand, superseded, deferred, renamed)
        if target is None:
            continue
        change, capability, name, scenario = demand
        body = specs.get(capability, {}).get(target)
        if body is None or (scenario is not None and scenario not in SCENARIO.findall(body)):
            moved = f" (as {target})" if target != name else ""
            missing.append(
                f"{change}: [{capability}] {name}{moved}" + (f": {scenario}" if scenario else "")
            )
    return missing


def stale_removals(root):
    """Requirements an archived change removed or renamed away that are still in the specs,
    unless the ledger records the change that brought them back."""
    specs = canonical(root)
    superseded, _ = supersessions(root)
    return [
        f"{change}: [{capability}] {name}"
        for change, capability, name, _ in removals(archived(root))
        if (change, capability, name, None) not in superseded and name in specs.get(capability, {})
    ]


def loops_back(change, capability, requirement, superseded):
    seen, step = set(), change
    while (step, capability, requirement, None) in superseded and step not in seen:
        seen.add(step)
        step = superseded[(step, capability, requirement, None)]
        if step == change:
            return True
    return False


def ledger_errors(root):
    """Entries naming what no delta specified, a replacement that does not replace it or was
    archived before it, a loop of replacements, or a deferral the active change does not carry.
    Changes archived on the same day cannot be ordered, so either may replace the other."""
    changes = archived(root)
    present, gone = set(demands(changes)), set(removals(changes))
    operations = {}
    for change, capability, operation, name, _ in deltas(changes):
        operations.setdefault((change, capability, name), set()).add(operation)
    superseded, _ = supersessions(root)
    renamed = renames(changes)
    names = {change.name for change in changes}
    carried = set(demands(active(root)))
    active_names = {change.name for change in active(root)}
    errors = []
    entries = ledger(root)
    for kind in ("superseded", "deferred"):
        for e in entries.get(kind, []):
            key = entry_key(e)
            change, capability, requirement, scenario = key
            label = f"{kind} {key}"
            if not e.get("reason"):
                errors.append(f"{label}: no reason")
            if key not in present | gone:
                errors.append(f"{label}: {change} does not specify it")
            if kind == "deferred":
                if not scenario:
                    errors.append(f"{label}: a deferral names one scenario")
                elif e["to"] not in active_names or (e["to"], *key[1:]) not in carried:
                    errors.append(f"{label}: active change {e['to']} does not carry it")
                continue
            by = e["by"]
            done = operations.get((by, capability, requirement), set())
            held = {requirement} | {
                n for _, n in successors(change, capability, requirement, superseded, renamed) if n
            }
            if by == change or by not in names:
                errors.append(f"{label}: {by} is not another archived change")
            elif by[:10] < change[:10]:
                errors.append(f"{label}: {by} was archived before {change}")
            elif key in gone:
                if not done & PRESENT:
                    errors.append(f"{label}: {by} does not bring it back")
            elif scenario is None:
                if not done & GONE:
                    errors.append(f"{label}: {by} does not remove or rename it")
            elif not any((by, capability, n) in operations for n in held):
                errors.append(f"{label}: {by} does not change it")
            elif any((by, capability, n, scenario) in present for n in held):
                errors.append(f"{label}: {by} still specifies it")
            if scenario is None and loops_back(change, capability, requirement, superseded):
                errors.append(f"{label}: its replacements lead back to {change}")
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
    assert not stale, (
        f"Removed by an archived change but still in the specs (delete it, or record in "
        f"changes/archive/{LEDGER} the change that brought it back): " + "; ".join(stale)
    )


def test_every_superseded_entry_holds():
    errors = ledger_errors(OPENSPEC)
    assert not errors, f"changes/archive/{LEDGER}: " + "; ".join(errors)


def test_archived_folders_start_with_their_archive_date():
    undated = [change.name for change in archived(OPENSPEC) if not DATED.match(change.name)]
    assert not undated, "Name each archived change <YYYY-MM-DD>-<name>: " + ", ".join(undated)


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


def rename(old, new):
    return (
        "## RENAMED Requirements\n\n"
        f"- FROM: `### Requirement: {old}`\n- TO: `### Requirement: {new}`\n"
    )


def superseded(change, requirement_name, by, scenario=None):
    line = f'scenario = "{scenario}"\n' if scenario else ""
    return (
        f'[[superseded]]\nchange = "{change}"\ncapability = "cli/x"\n'
        f'requirement = "{requirement_name}"\n{line}by = "{by}"\nreason = "Replaced."\n'
    )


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


def archive(tree, change, text):
    tree.write(f"changes/archive/{change}/specs/cli/x/spec.md", text)


def record(tree, *entries):
    tree.write(f"changes/archive/{LEDGER}", "\n".join(entries))


def test_a_removal_holds_even_when_an_earlier_change_added_the_requirement(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R")))
    archive(tree, "2026-01-02-x", delta("REMOVED", requirement("R")))
    spec(tree, requirement("R"))
    assert stale_removals(tree.root) == ["2026-01-02-x: [cli/x] R"]
    spec(tree)
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R"]
    record(tree, superseded("2026-01-01-w", "R", by="2026-01-02-x"))
    assert unmet(tree.root) == []
    assert stale_removals(tree.root) == []
    assert ledger_errors(tree.root) == []


def test_a_requirement_added_again_after_its_removal_needs_the_reintroduction_recorded(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R")))
    archive(tree, "2026-01-02-x", delta("REMOVED", requirement("R")))
    archive(tree, "2026-01-03-y", delta("ADDED", requirement("R")))
    record(tree, superseded("2026-01-01-w", "R", by="2026-01-02-x"))
    assert unmet(tree.root) == ["2026-01-03-y: [cli/x] R"]
    spec(tree, requirement("R"))
    assert unmet(tree.root) == []
    assert stale_removals(tree.root) == ["2026-01-02-x: [cli/x] R"]
    record(
        tree,
        superseded("2026-01-01-w", "R", by="2026-01-02-x"),
        superseded("2026-01-02-x", "R", by="2026-01-03-y"),
    )
    assert stale_removals(tree.root) == []
    assert ledger_errors(tree.root) == []


def test_a_replacement_archived_before_what_it_replaces_is_refused(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R")))
    archive(tree, "2026-01-02-x", delta("REMOVED", requirement("R")))
    spec(tree, requirement("R"))
    record(
        tree,
        superseded("2026-01-01-w", "R", by="2026-01-02-x"),
        superseded("2026-01-02-x", "R", by="2026-01-01-w"),
    )
    assert stale_removals(tree.root) == []
    assert (
        "superseded ('2026-01-02-x', 'cli/x', 'R', None): 2026-01-01-w was archived before "
        "2026-01-02-x" in ledger_errors(tree.root)
    )


def test_replacements_that_lead_back_to_their_start_are_refused(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R")))
    archive(tree, "2026-01-01-x", delta("REMOVED", requirement("R")))
    record(
        tree,
        superseded("2026-01-01-w", "R", by="2026-01-01-x"),
        superseded("2026-01-01-x", "R", by="2026-01-01-w"),
    )
    assert ledger_errors(tree.root) == [
        "superseded ('2026-01-01-w', 'cli/x', 'R', None): its replacements lead back to "
        "2026-01-01-w",
        "superseded ('2026-01-01-x', 'cli/x', 'R', None): its replacements lead back to "
        "2026-01-01-x",
    ]


def test_a_renamed_requirement_keeps_its_scenarios_under_the_new_name(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("Old", "S")))
    archive(
        tree, "2026-01-02-x", rename("Old", "New") + "\n" + delta("MODIFIED", requirement("New"))
    )
    record(tree, superseded("2026-01-01-w", "Old", by="2026-01-02-x"))
    spec(tree, requirement("New"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] Old (as New): S"]
    spec(tree, requirement("New", "S"))
    assert unmet(tree.root) == []
    spec(tree, requirement("New"))
    record(
        tree,
        superseded("2026-01-01-w", "Old", by="2026-01-02-x"),
        superseded("2026-01-01-w", "Old", by="2026-01-02-x", scenario="S"),
    )
    assert unmet(tree.root) == []
    assert ledger_errors(tree.root) == []


def test_a_renamed_scenario_is_excused_only_once_recorded(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R", "Old")))
    archive(tree, "2026-01-02-x", delta("MODIFIED", requirement("R", "New")))
    spec(tree, requirement("R", "New"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R: Old"]
    record(tree, superseded("2026-01-01-w", "R", by="2026-01-02-x", scenario="Old"))
    assert unmet(tree.root) == []
    assert ledger_errors(tree.root) == []


def test_a_scenario_entry_must_name_a_change_that_drops_it(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R", "S")))
    archive(tree, "2026-01-02-x", delta("MODIFIED", requirement("R", "S")))
    record(tree, superseded("2026-01-01-w", "R", by="2026-01-02-x", scenario="S"))
    assert ledger_errors(tree.root) == [
        "superseded ('2026-01-01-w', 'cli/x', 'R', 'S'): 2026-01-02-x still specifies it"
    ]


def test_a_requirement_entry_must_name_a_change_that_removes_or_renames_it(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R", "S")))
    archive(tree, "2026-01-02-x", delta("MODIFIED", requirement("R")))
    archive(tree, "2026-01-03-y", delta("ADDED", requirement("Q")))
    record(
        tree,
        superseded("2026-01-01-w", "R", by="2026-01-02-x"),
        superseded("2026-01-01-w", "R", by="2026-01-03-y", scenario="S"),
    )
    assert ledger_errors(tree.root) == [
        "superseded ('2026-01-01-w', 'cli/x', 'R', None): "
        "2026-01-02-x does not remove or rename it",
        "superseded ('2026-01-01-w', 'cli/x', 'R', 'S'): 2026-01-03-y does not change it",
    ]


def test_an_active_change_repeating_a_scenario_does_not_excuse_its_loss(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R", "S")))
    tree.write("changes/active/specs/cli/x/spec.md", delta("MODIFIED", requirement("R", "S")))
    spec(tree, requirement("R"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R: S"]


def test_a_deferral_holds_only_while_the_active_change_carries_it(tree):
    archive(tree, "2026-01-01-w", delta("MODIFIED", requirement("R", "S")))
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


def test_a_deferral_names_the_scenario_the_active_change_carries(tree):
    archive(tree, "2026-01-01-w", delta("MODIFIED", requirement("R", "S", "T")))
    tree.write("changes/active/specs/cli/x/spec.md", delta("MODIFIED", requirement("R", "T")))
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[deferred]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'to = "active"\nreason = "Belongs to active."\n',
    )
    spec(tree, requirement("R", "T"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R: S"]
    assert ledger_errors(tree.root) == [
        "deferred ('2026-01-01-w', 'cli/x', 'R', None): a deferral names one scenario"
    ]
    tree.write(
        f"changes/archive/{LEDGER}",
        '[[deferred]]\nchange = "2026-01-01-w"\ncapability = "cli/x"\nrequirement = "R"\n'
        'scenario = "S"\nto = "active"\nreason = "Belongs to active."\n',
    )
    assert ledger_errors(tree.root) == [
        "deferred ('2026-01-01-w', 'cli/x', 'R', 'S'): active change active does not carry it"
    ]


def test_a_removal_in_another_capability_excuses_nothing(tree):
    archive(tree, "2026-01-01-w", delta("ADDED", requirement("R")))
    tree.write(
        "changes/archive/2026-01-02-x/specs/cli/y/spec.md", delta("REMOVED", requirement("R"))
    )
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] R"]


def test_a_rename_needs_its_new_name_in_the_specs(tree):
    archive(tree, "2026-01-01-w", rename("Old", "New"))
    assert unmet(tree.root) == ["2026-01-01-w: [cli/x] New"]

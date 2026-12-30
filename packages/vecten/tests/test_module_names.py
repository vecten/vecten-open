"""The four packages' `tests` folders share one import name, so a repeated path hides tests."""

import tomllib
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).parents[3]


def test_no_two_packages_have_a_test_module_of_the_same_name():
    config = tomllib.loads((REPO / "pyproject.toml").read_text())
    found = defaultdict(list)
    for folder in config["tool"]["pytest"]["ini_options"]["testpaths"]:
        for path in (REPO / folder).rglob("test_*.py"):
            found[path.relative_to(REPO / folder)].append(folder)
    repeated = {str(name): folders for name, folders in found.items() if len(folders) > 1}
    assert not repeated, f"pytest collects only one of each; rename them: {repeated}"

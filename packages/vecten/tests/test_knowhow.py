import json
from importlib import resources

import pytest

from vecten.knowhow import GUIDES, load_costs, load_guide, skill_body


def test_guides_load_from_package_data():
    for name in ("guide", "cloud", "domain", "github"):
        text = load_guide(name)
        assert len(text) > 200, name


def test_guide_topic_is_the_guide_skill_body():
    assert "guide" in GUIDES
    assert load_guide("guide") == skill_body("guide")
    assert not resources.files("vecten.knowhow").joinpath("guide.md").is_file()


def test_costs_cover_every_cloud_tier_and_profile():
    costs = load_costs()
    assert costs.clouds == ["aws", "scaleway", "azure"] and costs.tiers == [
        "small",
        "medium",
        "large",
    ]
    for cloud in costs.clouds:
        for tier in costs.tiers:
            full = costs.estimate(cloud, tier, ["platform", "mcp"], "standard")
            mcp_only = costs.estimate(cloud, tier, ["mcp"], "standard")
            assert mcp_only.monthly_usd < full.monthly_usd
            for comps in (["mcp"], ["platform"]):
                for warehouse in ("postgres", "snowflake"):
                    case = (cloud, tier, comps, warehouse)
                    # One component under minimal runs on the minimal VM, which can cost more
                    # than the standard profile's VM for it, so only a positive figure holds.
                    for profile in ("minimal", "standard"):
                        figure = costs.estimate(cloud, tier, comps, profile, warehouse)
                        assert figure.monthly_usd > 0, (*case, profile)


@pytest.mark.parametrize("tier", ["small", "medium", "large"])
@pytest.mark.parametrize("cloud", ["aws", "scaleway", "azure"])
def test_minimal_profile_saves_with_both_components(cloud, tier):
    costs = load_costs()
    both = ["platform", "mcp"]
    for warehouse in ("postgres", "snowflake"):
        standard = costs.estimate(cloud, tier, both, "standard", warehouse)
        minimal = costs.estimate(cloud, tier, both, "minimal", warehouse)
        assert minimal.monthly_usd <= standard.monthly_usd, warehouse
        if warehouse == "postgres":
            assert minimal.monthly_usd < standard.monthly_usd


@pytest.mark.parametrize("cloud", ["aws", "scaleway", "azure"])
@pytest.mark.parametrize("tier", ["small", "medium", "large"])
def test_minimal_single_component_runs_on_the_minimal_vm(cloud, tier):
    # The module puts the one host, `main`, on the minimal VM whatever its components.
    costs = load_costs()
    vm = costs.table[cloud]["vm"]
    platform = costs.estimate(cloud, tier, ["platform"], "minimal")
    mcp = costs.estimate(cloud, tier, ["mcp"], "minimal")
    assert platform.lines[0].item == "VM (platform)" and platform.lines[0].usd == vm["minimal"]
    assert mcp.lines[0].item == "VM (mcp)" and mcp.lines[0].usd == vm["minimal"]


def test_estimate_dedupes_components():
    costs = load_costs()
    for profile in ("standard", "minimal"):
        doubled = costs.estimate("aws", "small", ["platform", "platform"], profile)
        single = costs.estimate("aws", "small", ["platform"], profile)
        assert doubled == single, profile


def test_minimal_drops_second_vm_and_second_instance():
    costs = load_costs()
    standard = costs.estimate("aws", "small", ["platform", "mcp"], "standard")
    minimal = costs.estimate("aws", "small", ["platform", "mcp"], "minimal")
    assert {line.item for line in standard.lines} >= {
        "platform VM",
        "MCP VM",
        "state Postgres",
        "warehouse Postgres",
    }
    assert {line.item for line in minimal.lines} == {
        "VM (both components)",
        "Postgres (all databases)",
        "object storage and DNS",
    }


def test_snowflake_warehouse_has_no_warehouse_postgres_line():
    costs = load_costs()
    postgres = costs.estimate("aws", "small", ["platform", "mcp"], "standard")
    snowflake = costs.estimate("aws", "small", ["platform", "mcp"], "standard", "snowflake")
    assert "warehouse Postgres" not in {line.item for line in snowflake.lines}
    assert snowflake.monthly_usd < postgres.monthly_usd


def _postgres_line(estimate):
    return next(line for line in estimate.lines if line.item == "Postgres (all databases)")


def test_minimal_snowflake_prices_postgres_at_state_class():
    costs = load_costs()
    est = costs.estimate("aws", "medium", ["platform", "mcp"], "minimal", "snowflake")
    assert _postgres_line(est).usd == costs.table["aws"]["postgres"]["state"]


def test_minimal_postgres_uses_the_minimal_price_where_the_class_differs():
    costs = load_costs()
    scw = costs.table["scaleway"]
    small = costs.estimate("scaleway", "small", ["platform", "mcp"], "minimal")
    assert _postgres_line(small).usd == scw["postgres_minimal"]["small"]
    platform = costs.estimate("scaleway", "small", ["platform"], "minimal")
    assert _postgres_line(platform).usd == scw["postgres_minimal"]["small"]
    medium = costs.estimate("scaleway", "medium", ["platform", "mcp"], "minimal")
    assert _postgres_line(medium).usd == scw["postgres"]["medium"]
    snowflake = costs.estimate("scaleway", "small", ["platform", "mcp"], "minimal", "snowflake")
    assert _postgres_line(snowflake).usd == scw["postgres"]["state"]
    assert "postgres_minimal" not in costs.table["aws"]
    assert "postgres_minimal" not in costs.table["azure"]


def test_minimal_mcp_only_prices_postgres_at_state_class():
    costs = load_costs()
    est = costs.estimate("aws", "medium", ["mcp"], "minimal", "postgres")
    assert _postgres_line(est).usd == costs.table["aws"]["postgres"]["state"]


def test_guide_cloud_json_offline(invoke):
    r = invoke("guide", "cloud", "--json")
    assert r.exit_code == 0
    doc = json.loads(r.stdout)
    assert doc["topic"] == "cloud" and "aws" in doc["text"].lower()


def test_guide_default_is_entry_skill(invoke):
    r = invoke("guide", "--json")
    doc = json.loads(r.stdout)
    assert r.exit_code == 0 and doc["topic"] == "guide"
    assert doc["text"] == skill_body("guide")
    assert doc["text"].startswith("# ")


def test_guide_text_output_is_the_skill_body(invoke):
    r = invoke("guide")
    assert r.exit_code == 0
    assert r.stdout.rstrip("\n") == skill_body("guide").rstrip("\n")


def test_guide_unknown_topic(invoke):
    r = invoke("guide", "kubernetes", "--json")
    assert r.exit_code == 2


def test_estimate_json_carries_date_and_every_cloud(invoke):
    r = invoke("estimate", "--json")
    doc = json.loads(r.stdout)
    assert set(doc["clouds"]) == {"aws", "scaleway", "azure"}
    assert doc["gathered_on"].count("-") == 2
    assert doc["size"] == "small" and doc["profile"] == "standard"
    for cloud in doc["clouds"].values():
        assert cloud["minimal_monthly_usd"] < cloud["monthly_usd"]


def test_each_cloud_carries_the_date_its_figures_were_gathered(invoke):
    costs = load_costs()
    doc = json.loads(invoke("estimate", "--json").stdout)
    for cloud, figures in doc["clouds"].items():
        assert figures["gathered_on"] == costs.gathered_on_for(cloud).isoformat(), cloud
    # Azure's prices were read on a later day than the table's default.
    assert costs.gathered_on_for("azure") > costs.gathered_on
    assert costs.gathered_on_for("aws") == costs.gathered_on
    # The default selection spans two dates, so each line carries its own and no footer
    # claims one date for all.
    assert doc["gathered_on"] == costs.gathered_on.isoformat()
    lines = invoke("estimate").stdout.strip().splitlines()
    assert [line.split(":")[0] for line in lines] == ["aws", "scaleway", "azure"]
    for line in lines:
        cloud = line.split(":")[0]
        assert line.endswith(f", gathered on {costs.gathered_on_for(cloud).isoformat()}"), line


def test_one_clouds_estimate_names_that_clouds_date_once(invoke):
    costs = load_costs()
    azure = costs.gathered_on_for("azure").isoformat()
    figure = costs.estimate("azure", "small", ["platform", "mcp"], "standard").monthly_usd
    text = invoke("estimate", "--cloud", "azure").stdout.strip()
    assert text == f"azure: ~${figure:.0f}/month (standard)\nfigures gathered on {azure}"
    assert (
        json.loads(invoke("estimate", "--cloud", "azure", "--json").stdout)["gathered_on"] == azure
    )


def test_estimate_minimal_profile(invoke):
    r = invoke("estimate", "--profile", "minimal", "--json")
    doc = json.loads(r.stdout)
    assert doc["profile"] == "minimal"


@pytest.mark.parametrize(
    "args",
    [("--size", "xl"), ("--cloud", "gcp"), ("--cloud", ""), ("--components", "bi")],
)
def test_estimate_rejects_bad_values(invoke, args):
    assert invoke("estimate", *args, "--json").exit_code == 2

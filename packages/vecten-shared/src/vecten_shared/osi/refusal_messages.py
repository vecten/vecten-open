"""Plain-language text for a compiler refusal, written from its reason code and context."""

from collections.abc import Callable, Mapping

type RefusalContext = Mapping[str, object]


def named(value: object) -> str:
    """A context value as text: a list as its items joined, anything absent as `unknown`."""
    if value is None or value == "" or value == []:
        return "unknown"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def join_required(context: RefusalContext) -> str:
    text = (
        f"This needs data from more than one dataset ({named(context.get('datasets'))}), "
        "and query_metrics reads one dataset per question."
    )
    if context.get("metric") and context.get("references"):
        text += (
            f" Metric {named(context['metric'])} uses {named(context['references'])}, "
            "which lives on another dataset."
        )
    relationship = context.get("relationship")
    if isinstance(relationship, Mapping):
        text += (
            f" The model relates them through {named(relationship.get('name'))}, on "
            f"{named(relationship.get('from_columns'))} = {named(relationship.get('to_columns'))}."
        )
    return text + " Next step: finish the SQL skeleton and run it with sql-exec."


def unknown_metric(context: RefusalContext) -> str:
    text = f"No metric named {named(context.get('metric'))} is available to you."
    if context.get("suggestions"):
        text += f" The nearest names are {named(context['suggestions'])}."
    return text + " Next step: retry with one of the nearest names, or find one with search."


def unknown_field(context: RefusalContext) -> str:
    if "metric" in context:
        return (
            f"Metric {named(context['metric'])} reads a field you are not allowed to see. "
            "Next step: ask an admin for access, or choose another metric."
        )
    if context.get("selected") is False:
        return (
            f"The request sorts by {named(context.get('field'))}, which is not in the result "
            f"(its columns are {named(context.get('output'))}). Next step: add it as a "
            "dimension, or drop the sort."
        )
    if context.get("field") == "time.dimension":
        candidates = context.get("candidates")
        if candidates:
            return (
                f"The dataset has several time dimensions: {named(candidates)}. "
                "Next step: name one of them in time.dimension."
            )
        return (
            "The dataset has no time dimension you can use. "
            "Next step: drop time from the request, or describe the dataset to find another."
        )
    return (
        f"Field {named(context.get('field'))} is not one this request can use on the metric's "
        "dataset: it does not exist there, is a fact rather than a dimension, or is ordered by "
        "without being in the result. Next step: correct the request; describe lists the fields."
    )


def ambiguous_dataset(context: RefusalContext) -> str:
    return (
        f"Field {named(context.get('field'))} is not on {named(context.get('home'))} but on "
        f"several other datasets: {named(context.get('candidates'))}. Next step: write it as "
        "dataset.field to pick one; a field from another dataset then needs a join."
    )


def dialect_missing(context: RefusalContext) -> str:
    return (
        f"Definition {named(context.get('definition'))} has no expression for the "
        f"{named(context.get('dialect'))} warehouse. Next step: report it with report_feedback; "
        "the model needs an ANSI_SQL expression or one for this warehouse."
    )


def rollup_not_allowed(context: RefusalContext) -> str:
    if "construct" in context:
        return (
            f"Metric {named(context.get('metric'))} uses a {named(context['construct'])} "
            "function, which query_metrics does not run. "
            "Next step: write the SQL and run it with sql-exec."
        )
    if "requires" in context:
        return (
            f"These metrics cannot be added up across time: {named(context.get('metrics'))}. "
            "The request needs a time grain, and their dataset needs a grain in the model. "
            "Next step: add time.grain to the request; if it is still refused, the model needs "
            "the dataset's grain."
        )
    return (
        f"Metric {named(context.get('metric'))} cannot be added up across "
        f"{named(context.get('dimension'))} at this grain, and names no rule for it (accepted: "
        f"{named(context.get('rules'))}). Next step: ask at the dataset's own grain, or have "
        "the metric name a rule."
    )


REFUSAL_MESSAGES: Mapping[str, Callable[[RefusalContext], str]] = {
    "join_required": join_required,
    "unknown_metric": unknown_metric,
    "unknown_field": unknown_field,
    "ambiguous_dataset": ambiguous_dataset,
    "dialect_missing": dialect_missing,
    "rollup_not_allowed": rollup_not_allowed,
}


def refusal_message(reason: str, context: RefusalContext) -> str:
    """The refusal in plain language, with its context values and a next step."""
    if reason not in REFUSAL_MESSAGES:
        raise ValueError(f"refusal reason {reason!r} has no message")
    return REFUSAL_MESSAGES[reason](context)

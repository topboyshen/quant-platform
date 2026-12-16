"""Property tests for experiment plan validation and template resolution."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qp.research.experiments import (
    ExperimentInputError,
    resolve_command,
    validate_command_template,
    validate_outputs,
)
from qp.research.experiments.common import strict_json_dumps, validate_json_value, validate_relative_output_path

SAFE_SEGMENT = st.from_regex(r"[A-Za-z0-9_-]{1,12}\.[A-Za-z0-9_-]{1,12}", fullmatch=True)
SAFE_LITERAL = st.text(
    alphabet=st.characters(blacklist_categories=("Cc",), blacklist_characters="{}"),
    min_size=0,
    max_size=20,
)


@settings(max_examples=60, deadline=None)
@given(
    prefix=SAFE_LITERAL,
    suffix=SAFE_LITERAL,
    plan_id=st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,20}", fullmatch=True),
    dataset=SAFE_LITERAL,
    output_dir=SAFE_LITERAL,
    experiment_id=SAFE_LITERAL,
)
def test_command_placeholders_resolve_only_from_declared_values(
    prefix, suffix, plan_id, dataset, output_dir, experiment_id
):
    token = f"{prefix}{{plan_id}}{suffix}"
    values = {
        "dataset": dataset,
        "output_dir": output_dir,
        "plan_id": plan_id,
        "experiment_id": experiment_id,
    }
    command = validate_command_template([token, "{dataset}", "{output_dir}/{experiment_id}"])
    assert resolve_command(command, values) == [
        f"{prefix}{plan_id}{suffix}",
        dataset,
        f"{output_dir}/{experiment_id}",
    ]
    for forbidden in ("unknown", "plan_id.__class__", "", "dataset[0]"):
        bad = "{" + forbidden + "}"
        with pytest.raises(ExperimentInputError):
            validate_command_template([bad])
    for bad_format in ("{plan_id!r}", "{plan_id:>4}"):
        with pytest.raises(ExperimentInputError):
            validate_command_template([bad_format])


@settings(max_examples=60, deadline=None)
@given(
    names=st.dictionaries(
        st.from_regex(r"[A-Za-z][A-Za-z0-9_.-]{0,20}", fullmatch=True).filter(
            lambda key: key not in {"plan.json", "stdout.log", "stderr.log", "failure.json", "reproduction.json"}
        ),
        st.lists(SAFE_SEGMENT, min_size=1, max_size=3).map("/".join),
        min_size=1,
        max_size=4,
    )
)
def test_output_paths_accept_safe_relative_paths_and_reject_traversal(names):
    normalized = validate_outputs(names)
    assert normalized == names
    for relative in names.values():
        assert validate_relative_output_path(relative) == relative
        with pytest.raises(ExperimentInputError):
            validate_relative_output_path("../" + relative)
        with pytest.raises(ExperimentInputError):
            validate_relative_output_path("/" + relative)
        with pytest.raises(ExperimentInputError):
            validate_relative_output_path(relative + "\\x")
    with pytest.raises(ExperimentInputError):
        validate_outputs({"stdout.log": "result.txt"})
    with pytest.raises(ExperimentInputError):
        validate_outputs({"bad/name": "result.txt"})


JSON_LEAF = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-(2**31), max_value=2**31),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=20),
)
JSON_VALUE = st.recursive(
    JSON_LEAF,
    lambda children: (
        st.lists(children, max_size=5).map(list)
        | st.dictionaries(
            st.text(min_size=1, max_size=10).filter(lambda key: all(ord(char) >= 32 for char in key)),
            children,
            max_size=5,
        )
    ),
    max_leaves=20,
)


@settings(max_examples=50, deadline=None)
@given(value=JSON_VALUE)
def test_strict_json_validation_roundtrips_finite_json_and_rejects_nonfinite(value):
    normalized = validate_json_value(value)
    encoded = strict_json_dumps(normalized)

    def _reject_constant(token):
        raise AssertionError(f"non-finite JSON constant emitted: {token}")

    decoded = json.loads(encoded, parse_constant=_reject_constant)
    assert decoded == normalized
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ExperimentInputError):
            validate_json_value({"nested": [bad]})


@settings(max_examples=30, deadline=None)
@given(text=st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,11}", fullmatch=True))
def test_unsafe_identifiers_are_rejected_by_public_validation(text):
    from qp.research.experiments import validate_identifier

    assert validate_identifier(text) == text
    for bad in (f"{text}/{text}", f"../{text}", f"{text}\n", f" {text}"):
        with pytest.raises(ExperimentInputError):
            validate_identifier(bad)

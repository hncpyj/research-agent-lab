"""
Stage S4: analysis plan parsing and validation.

PLAN_8B holds replies llama3.1:8b actually gave for session c5a020c3 on
2026-09-14: commas between parameters, plain names ("urban,rural") instead of
codes, placeholders copied from the prompt, output names compared with each
other, and a correlation of a statistic with itself.
"""
from agents.analysis_plan import (
    _both_can_hold,
    allowed_values,
    evaluate_rule,
    hypothesis_variables,
    parse_plan,
    parse_rule,
    render_plan,
    validate_plan,
)
from tools.analysis_blocks import describe_menu

AREA = [{"code": "RESIDENCEAREATYPE_URB", "meaning": "Urban"}, {"code": "RESIDENCEAREATYPE_RUR", "meaning": "Rural"},
        {"code": "RESIDENCEAREATYPE_TOTL", "meaning": "Total"}]
AUDIT = {
    "indicators": [
        {"code": "CLEAN", "meaning": "Proportion clean fuels (%)", "unit": "%",
         "splits": {"Dim1": AREA}},
        {"code": "DEATHS", "meaning": "attributable death rate", "unit": "per 100 000",
         "splits": {"Dim1": [{"code": "SEX_FMLE", "meaning": "Female"}, {"code": "SEX_MLE", "meaning": "Male"}]}},
    ],
    "groups": {"ParentLocationCode": [{"code": "AFR", "meaning": "Africa"}, {"code": "EUR", "meaning": "Europe"}]},
}
HYPOTHESIS = {"id": "H3", "testable": True, "rows": [
    {"concept": "clean fuel", "variable": "CLEAN", "kind": "indicator", "problem": ""},
    {"concept": "area", "variable": "Dim1:RESIDENCEAREATYPE_URB,RESIDENCEAREATYPE_RUR", "kind": "split", "problem": ""},
    {"concept": "deaths", "variable": "DEATHS", "kind": "indicator", "problem": ""},
]}

PLAN_8B = """TEST: H3.T1
COMPARES: difference in trend between urban and rural areas
BLOCK: paired_difference
PARAMS: indicator=CLEAN, pair=urban,rural, stat=slope, window=10, min_years=5
SUPPORT_IF: mean > 0.5 AND ci_high > 0.2
REJECT_IF: mean <= 0.5
THREATS: short series

TEST: H3.T2
COMPARES: urban versus rural in rising countries
BLOCK: group_comparison
PARAMS: indicator=CLEAN; groups=Column:CODE,REVERSED; stat=slope
SUPPORT_IF: mean_first > mean_second AND ci_low > 0
REJECT_IF: mean_first < mean_second
THREATS: none

TEST: H3.T3
COMPARES: correlation of trends
BLOCK: correlation
PARAMS: indicator_x=CLEAN, indicator_y=CLEAN, stat_x=slope, stat_y=slope
SUPPORT_IF: r > 0.5
REJECT_IF: r <= 0.5
THREATS: other factors
"""


def _validated(text):
    return {t["id"]: t for t in validate_plan(parse_plan(text), {"H3": HYPOTHESIS}, AUDIT)}


def test_commas_and_plain_names_from_the_8b_model_are_read_as_codes():
    t = _validated(PLAN_8B)["H3.T1"]
    assert t["problems"] == []
    assert t["typed_params"]["pair"] == "Dim1:RESIDENCEAREATYPE_URB,RESIDENCEAREATYPE_RUR"
    assert t["typed_params"]["window"] == 10 and t["typed_params"]["bootstrap"] == 2000   # defaults filled


def test_placeholders_and_output_to_output_comparisons_are_rejected():
    problems = " ".join(_validated(PLAN_8B)["H3.T2"]["problems"])
    assert "is not a group of this hypothesis" in problems
    assert "cannot read condition 'mean_first > mean_second'" in problems


def test_correlating_a_statistic_with_itself_is_rejected():
    assert "correlation 1 by construction" in " ".join(_validated(PLAN_8B)["H3.T3"]["problems"])


def test_overlapping_rules_are_found():
    assert _both_can_hold("mean > 0", "mean < 1") is not None
    assert _both_can_hold("mean > 0 AND ci_low > 0", "ci_high < 0") is None     # ci_low <= ci_high
    assert _both_can_hold("r > 0.5", "r <= 0.5") is None


def test_split_must_exist_for_the_indicator_it_is_applied_to():
    text = ("TEST: H3.T1\nCOMPARES: x\nBLOCK: paired_difference\n"
            "PARAMS: indicator=DEATHS; pair=Dim1:RESIDENCEAREATYPE_URB,RESIDENCEAREATYPE_RUR; stat=last_value\n"
            "SUPPORT_IF: mean > 0\nREJECT_IF: mean < 0\nTHREATS: -")
    assert "DEATHS has no split" in " ".join(_validated(text)["H3.T1"]["problems"])


def test_saturation_only_for_percentages_and_circular_class_comparison_rejected():
    text = ("TEST: H3.T1\nCOMPARES: x\nBLOCK: trajectory_group_comparison\n"
            "PARAMS: indicator=CLEAN; classes=rising,not_rising; threshold=0.25; indicator_y=CLEAN; stat_y=slope\n"
            "SUPPORT_IF: difference > 0\nREJECT_IF: difference < 0\nTHREATS: -\n\n"
            "TEST: H3.T2\nCOMPARES: x\nBLOCK: trajectory_class\n"
            "PARAMS: indicator=DEATHS; threshold=0.25; saturation=95\n"
            "SUPPORT_IF: share_rising > 0.5\nREJECT_IF: share_rising < 0.5\nTHREATS: -")
    tests = _validated(text)
    assert "circular" in " ".join(tests["H3.T1"]["problems"])
    assert "only allowed for percentage indicators" in " ".join(tests["H3.T2"]["problems"])


def test_valid_class_comparison_with_within_country_difference():
    text = ("TEST: H3.T1\nCOMPARES: urban minus rural trend in rising vs other countries\n"
            "BLOCK: trajectory_group_comparison\n"
            "PARAMS: indicator=CLEAN; classes=rising,not_rising; threshold=0.25; saturation=95; indicator_y=CLEAN; "
            "pair_y=Dim1:RESIDENCEAREATYPE_URB,RESIDENCEAREATYPE_RUR; stat_y=slope\n"
            "SUPPORT_IF: difference > 0 AND ci_low > 0\nREJECT_IF: ci_high < 0\nTHREATS: -")
    assert _validated(text)["H3.T1"]["problems"] == []


PANEL_AUDIT = {
    "indicators": [
        {"code": "co2", "meaning": "annual CO2 emissions", "unit": "tonnes", "splits": {}},
        {"code": "co2_per_gdp", "meaning": "CO2 per unit of GDP", "unit": "kg per $", "splits": {}},
    ],
    "groups": {},
}
PANEL_HYPOTHESIS = {"id": "H1", "testable": True, "rows": [
    {"concept": "total emissions", "variable": "co2", "kind": "indicator", "problem": ""},
    {"concept": "emissions intensity", "variable": "co2_per_gdp", "kind": "indicator", "problem": ""},
]}


def _panel_variables():
    return hypothesis_variables(PANEL_HYPOTHESIS, PANEL_AUDIT)


def test_a_panel_with_no_splits_is_not_offered_blocks_that_compare_two():
    """Session 20ea24d8: OWID CO2 is a country-year panel with no categorical
    dimension, yet the menu offered paired_difference and group_comparison, and
    the model filled their required selectors from the question's prose."""
    offered = {line.split(":")[0][2:] for line in describe_menu(_panel_variables()).splitlines()
               if line.startswith("- ")}
    assert offered == {"series_trend", "trajectory_class", "trajectory_group_comparison",
                       "correlation", "panel_fe_regression"}


def test_the_whole_menu_is_still_listed_when_no_hypothesis_is_given():
    menu = describe_menu()
    assert all(name in menu for name in ("paired_difference", "group_comparison", "series_trend"))


def test_a_hypothesis_with_splits_keeps_the_blocks_that_use_them():
    """Negative control: the WHO fixture declares a split and a group, so nothing is withheld."""
    menu = describe_menu(hypothesis_variables(HYPOTHESIS, AUDIT))
    assert "paired_difference" in menu and "group_comparison" in menu


def test_the_menu_says_how_many_values_a_parameter_wants():
    """`classes:classes` alone made the 8b write a single class; the help says two."""
    menu = describe_menu(_panel_variables())
    assert "classes:classes (two of rising, stalled, reversed, saturated, not_rising)" in menu
    assert "window?:int (years in the recent window)" in menu


def test_a_panel_with_no_splits_is_told_so_rather_than_left_to_guess():
    allowed = allowed_values(_panel_variables())
    assert "no value exists" in allowed
    assert "- indicator / indicator_x / indicator_y: co2" in allowed


def test_percentage_only_parameters_are_withheld_when_no_indicator_is_a_percentage():
    menu = describe_menu(_panel_variables())
    assert "saturation" not in menu and "exclude_at_or_above" not in menu
    assert "saturation" in describe_menu(hypothesis_variables(HYPOTHESIS, AUDIT))     # CLEAN is a %


def test_an_optional_parameter_written_as_none_is_an_omission_not_a_bad_value():
    """The 8b writes `saturation=None` for an optional parameter it declined."""
    text = ("TEST: H3.T1\nCOMPARES: x\nBLOCK: trajectory_class\n"
            "PARAMS: indicator=CLEAN; threshold=0.25; saturation=None\n"
            "SUPPORT_IF: share_rising > 0.5\nREJECT_IF: share_rising <= 0.5\nTHREATS: -")
    test = _validated(text)["H3.T1"]
    assert test["problems"] == []
    assert "saturation" not in test["params"]


def test_a_required_parameter_written_as_none_is_still_rejected():
    """Negative control: dropping "None" must not quietly excuse a required parameter."""
    text = ("TEST: H3.T1\nCOMPARES: x\nBLOCK: series_trend\n"
            "PARAMS: indicator=None\n"
            "SUPPORT_IF: share_rising_ci > 0.5\nREJECT_IF: share_rising_ci <= 0.5\nTHREATS: -")
    assert _validated(text)["H3.T1"]["problems"] != []


def test_rules_evaluate_and_missing_outputs_are_undetermined():
    assert evaluate_rule("mean > 0 AND ci_low > 0", {"mean": 0.3, "ci_low": 0.1}) is True
    assert evaluate_rule("ci_high < 0 OR mean < -1", {"ci_high": 0.2, "mean": 0.3}) is False
    assert evaluate_rule("mean > 0", {}) is None
    assert parse_rule("mean >= 0.5")[1] == [("mean", ">=", 0.5)]


def test_untestable_hypothesis_cannot_have_tests():
    tests = validate_plan(parse_plan(PLAN_8B), {"H3": dict(HYPOTHESIS, testable=False)}, AUDIT)
    assert all("not a selected testable hypothesis" in t["problems"][0] for t in tests)


def test_render_round_trips():
    tests = parse_plan(PLAN_8B)
    assert [t["id"] for t in parse_plan(render_plan(tests))] == ["H3.T1", "H3.T2", "H3.T3"]

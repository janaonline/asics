"""The free checks on the required-source table (scripts/check_required_sources.py). No model call."""

import sys

from tests.refdata import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import check_required_sources as crs  # noqa: E402


def test_the_deriver_reads_the_sources_a_sentence_asks_for():
    assert crs.derive("Check the relevant Parastatal Act and rules to determine whether ...") == {
        "LEGAL_BASE",
        "RULES",
    }
    assert crs.derive(
        "Check the relevant Parastatal Act and Municipal Act as the primary sources."
    ) == {"LEGAL_BASE", "ULG-LAW"}
    assert crs.derive(
        "Check the relevant parastatal's website to determine whether the budget is public."
    ) >= {"WEB"}
    assert crs.derive(
        "Relevant Parastatal Act; applicable Town and Country Planning (T&CP) Act.", evidence=True
    ) == {"LEGAL_BASE", "TCP"}


def test_a_sentence_about_what_an_act_says_does_not_ask_for_the_thing_it_is_about():
    """DPG 4b: "Check the relevant Parastatal Act for provisions requiring that the annual report is published":
    the annual report is what the Act is about, not a document that has to be in the Citation Sheet."""
    tags = crs.derive(
        "Check the relevant Parastatal Act for provisions requiring that the annual report is to be published "
        "in accessible, open-data formats."
    )
    assert tags == {"LEGAL_BASE"}


def test_the_table_is_in_step_with_the_bank_so_a_sync_has_nothing_to_do():
    assert crs.sync(write=False) == []


def test_the_two_checks_run_and_the_new_rows_are_not_looser_than_their_derivations():
    lines = crs.derive_twice()
    assert lines[0].startswith("Deriver against the")
    looser = [x for x in lines if x.startswith("  - ")]
    # SC 6a to 7b take LEGAL_SET (the Act and rules, or the company documents, by the agency's type: the team's
    # answer of Dec 2026), which the deriver cannot know, so only the DPG 4 rows are held to their derivation
    assert not [x for x in looser if x.split(":")[0].strip("- ").startswith("DPG 4")]
    back = crs.backtest()
    assert back[0].startswith("Human zeros in the eval set:")
    assert any("table now" in x for x in back)

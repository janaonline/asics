from asics_agent.agents.initial_checks import build_initial_checks


def test_checks_confirm_assumptions_and_do_not_treat_unscored_questions_as_errors(services):
    out = build_initial_checks(services, step="sources").invoke({"city": "sample_city_a"})
    team = [i for i in out["issues"] if i.audience == "team"]
    # UPD 3b's applicability override was removed with the 24 Nov 2026 methodology: nothing to confirm
    assert not any(i.message.startswith("CONFIRM") and "UPD 3b" in i.message for i in team)
    # every question of the 24 Nov 2026 methodology has a Max Score; if one has none, the note is info
    unscored = [q for q in out["questions"].values() if q.max_score is None]
    for q in unscored:  # e.g. a question the source does not score
        mine = [i for i in out["issues"] if i.ref == q.id and "maximum score" in i.message]
        assert mine and all(i.severity == "info" for i in mine)
    assert not [i for i in out["issues"] if i.severity == "error"]
    assert any("Question bank version" in i.message for i in out["issues"])


def test_the_scale_warning_follows_the_setting_and_says_what_really_happens(services):
    import dataclasses

    def lines(settings):
        services.settings = settings
        out = build_initial_checks(services, step="sources").invoke({"city": "sample_city_a"})
        return {i.ref: i for i in out["issues"] if "scoring guide goes up to" in i.message}

    scaled = lines(dataclasses.replace(services.settings, scale_levels_questions=("DPG 4a",), scale_levels_to_max=False))
    assert scaled["DPG 4a"].severity == "info"
    assert "scaled in proportion" in scaled["DPG 4a"].message and "5 becomes 2" in scaled["DPG 4a"].message
    assert "reduced" not in scaled["DPG 4a"].message
    assert scaled["DPG 4b"].severity == "warning"  # not on the list: nothing is scaled
    assert "not written" in scaled["DPG 4b"].message and "left for a person" in scaled["DPG 4b"].message
    assert "reduced" not in scaled["DPG 4b"].message
    everything = lines(dataclasses.replace(services.settings, scale_levels_to_max=True, scale_levels_questions=()))
    assert all(i.severity == "info" for i in everything.values())


def test_the_how_to_review_text_for_insufficient_evidence_mentions_the_draft_score():
    from asics_agent.reporting import STATUS_HELP

    meaning, action = STATUS_HELP["Insufficient Evidence"]
    assert "No answer or score was given" not in meaning
    assert "draft" in meaning.lower() and "Review Queue" in meaning and "strict mode no score" in meaning
    assert "Review Queue" in action

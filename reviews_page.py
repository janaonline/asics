"""Reviews · import a reviewed Review Queue and write the Final scoring files.

The Step 2 workbook has a Review Queue sheet. Reviewers fill Reviewer Decision (Agree, Change, Disagree), Reviewer
Score and Reviewer Comment. Upload that workbook here, check the summary, press Import: the decisions are saved to
outputs/reviews/reviews.jsonl (one per city, agency and question; the earlier file is kept in outputs/reviews/
history/). Then "Write the Final files" builds scoring/<year>/final/PARASTATAL_<SECTION>_FINAL.xlsx in the team's
templates. Draft and final stay separate: the AI's own scoring files are never changed.

How rows are labelled in the Final files (the Additional Comments column and the Final status sheet):
  Reviewed: Agree / Change / Disagree     the reviewer's score is final (the draft for Agree)
  Disagree, no score (draft shown)        no Reviewer Score yet: the draft stays and is not a final score
  Draft only                              no review: the AI's draft is the score
"""

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from asics_agent import review_queue as rq
from asics_agent import reviews
from asics_agent.frames import arrow_safe
from asics_agent.hosting import can_open
from asics_agent.scoring import final as final_scoring
from asics_agent.workbook import answers_files

LABEL_HELP = {
    "Reviewed: Agree": "the reviewer agreed with the draft; the draft is the final score.",
    "Reviewed: Change / Disagree": "the reviewer typed a score; it is the final score.",
    "Disagree, no score (draft shown)": "the reviewer disagreed but typed no Reviewer Score: the draft stays visible and is NOT a final score until a score is entered.",
    "Reviewed, score to enter by hand": "a calculated question (its points come from Yes/No inputs): the reviewer's score is listed, to be entered by hand.",
    "Draft only": "no reviewer decision: the AI's draft is the score.",
}


def _outputs_root(settings) -> Path:
    return Path(settings.outputs_root or settings.outputs_dir)


def _current(settings, queue: list[dict]) -> dict:
    """The current Step 2 drafts of the cities in the upload (to see which drafts changed since the review)."""
    out = {}
    for city in {r["city"] for r in queue if r["city"]}:
        folder = Path(settings.outputs_dir) / "cities" / str(city)
        files = (
            sorted(answers_files(folder, settings), key=lambda p: p.stat().st_mtime)
            if folder.exists()
            else []
        )
        if files:
            out.update(reviews.current_drafts(files[-1]))
    return out


def render(settings, open_file=None) -> None:
    st.markdown("#### Reviews")
    st.caption(
        "Upload a Step 2 workbook whose **Review Queue** sheet your reviewers filled in "
        "(Reviewer Decision: Agree, Change or Disagree; Reviewer Score; Reviewer Comment). "
        "Import saves the decisions; the Final files then use the reviewer's score where there is one, "
        "and the AI's draft everywhere else. **Draft and final are kept apart:** the AI scoring files are never changed."
    )
    upload = st.file_uploader("Reviewed workbook (.xlsx)", type=["xlsx"], key="reviews_upload")
    queue: list[dict] = []
    if upload is not None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / upload.name
            path.write_bytes(upload.getvalue())
            try:
                queue = reviews.read_queue(path)
            except Exception as exc:  # a file that is not a workbook
                st.error(f"Could not read this file: {exc}")
        if not queue:
            st.warning("This workbook has no Review Queue sheet, or the sheet has no rows.")
        else:
            summary = reviews.summarize(queue, _current(settings, queue))
            cols = st.columns(6)
            for col, (name, n) in zip(
                cols,
                (
                    ("Rows in the queue", summary.rows),
                    ("Agree", summary.agree),
                    ("Change", summary.change),
                    ("Disagree", summary.disagree),
                    ("No decision", summary.no_decision),
                    ("Changed since the draft", len(summary.changed_since_draft)),
                ),
                strict=True,
            ):
                col.metric(name, n)
            if summary.no_score:
                st.warning(
                    f"{len(summary.no_score)} decision(s) are Change or Disagree with no Reviewer Score. They are saved, "
                    'labelled "no score", with the draft kept visible, and they stay out of the Final scores until a score is entered.'
                )
                with st.expander("Decisions with no Reviewer Score"):
                    st.dataframe(
                        arrow_safe(
                            pd.DataFrame(summary.no_score)[
                                [
                                    "city",
                                    "parastatal",
                                    "question",
                                    "decision",
                                    "draft_score",
                                    "comment",
                                ]
                            ]
                        ),
                        hide_index=True,
                    )
            if summary.changed_since_draft:
                st.info(
                    f"{len(summary.changed_since_draft)} row(s) have a different draft score in the latest Step 2 answers "
                    "than the reviewer saw. The reviewer's decision is still saved; check these rows."
                )
                with st.expander("Rows whose draft changed"):
                    st.dataframe(
                        arrow_safe(
                            pd.DataFrame(
                                summary.changed_since_draft,
                                columns=[
                                    "Agency",
                                    "Question",
                                    "Draft the reviewer saw",
                                    "Draft now",
                                ],
                            )
                        ),
                        hide_index=True,
                    )
            if summary.no_decision:
                with st.expander(f"{summary.no_decision} row(s) with no decision"):
                    st.dataframe(
                        arrow_safe(
                            pd.DataFrame([r for r in queue if not r["decision"]])[
                                ["city", "parastatal", "question", "draft_score", "confidence"]
                            ]
                        ),
                        hide_index=True,
                    )
            if st.button(
                f"Import {summary.importable} decision(s)",
                type="primary",
                disabled=not summary.importable,
                key="reviews_import",
            ):
                result = reviews.import_decisions(
                    _outputs_root(settings), queue, category=settings.category, source=upload.name
                )
                st.success(
                    f"{result.added} new, {result.replaced} replaced by a later decision, {result.unchanged} already saved. "
                    f"{result.total} decision(s) in {result.path.name}."
                    + (
                        f" The earlier file is kept as {result.history.name}."
                        if result.history
                        else ""
                    )
                )

    st.divider()
    st.markdown("##### Final scoring files")
    saved = rq.load_records(rq.reviews_path(_outputs_root(settings)))
    usable = [r for r in saved if r.get("final_score") is not None]
    st.caption(
        f"{len(saved)} saved decision(s), {len(usable)} with a final score. "
        "FINAL score = the reviewer's score when there is one, else the draft."
    )
    with st.expander("How rows are labelled"):
        for name, text in LABEL_HELP.items():
            st.markdown(f"- **{name}**: {text}")
        st.caption(
            "The label is in the template's Additional Comments column and in the Final status sheet of each file."
        )
    if st.button("Write the Final files", disabled=not saved, key="reviews_final"):
        with st.spinner("Writing the Final files and calculating them…"):
            report = final_scoring.build_final(settings, saved)
        st.success(
            f"Wrote {len(report.paths)} file(s) to {Path(report.paths[0]).parent if report.paths else ''}."
        )
        st.write(
            pd.DataFrame([{"Label": k, "Rows": v} for k, v in sorted(report.counts().items())])
        )
        if report.unchanged:
            st.info(
                "No change: "
                + ", ".join(Path(p).name for p in report.unchanged)
                + " already hold these scores and labels, so they were not rewritten and no copy was added to history."
            )
        for p in report.problems[:20]:
            st.warning(p)
        for p in report.paths:
            st.download_button(
                f"Download {Path(p).name}",
                Path(p).read_bytes(),
                file_name=Path(p).name,
                key=f"dl_{Path(p).name}",
            )
            if can_open(open_file):
                open_file(Path(p))
    folder = Path(settings.scoring_dir) / final_scoring.FINAL_DIR
    files = sorted(folder.glob("*.xlsx")) if folder.exists() else []
    if files:
        st.caption("Final files now: " + ", ".join(f"{f.name}" for f in files))

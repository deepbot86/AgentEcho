"""Record a synthetic retrieval and one inline assessment."""

from agent_feedback import Recorder, Resource


def search(_query):
    return [("guide", "Current guidance"), ("draft", "Unpublished draft")]


def main():
    with Recorder.open(
        "search.sqlite3", project="example", required_checks={"support": ["answer_match"]}
    ) as recorder:
        with recorder.run(
            agent="helpdesk",
            task="support",
            hooks=["candidates", "exposure", "citations", "survey", "decisions"],
        ) as run:
            with run.call("docs.search") as call:
                docs = search("How do I return an order?")
                refs = call.results([Resource("docs", key) for key, _ in docs])
            selection = run.decision(
                "select_context",
                candidate_refs=refs,
                selected_refs=refs[:1],
                policy_version="top1",
                candidate_coverage="complete",
                selection_mode="default",
            )
            # Build the application request independently of the recorder.
            request = [text for _, text in docs[:1]]
            assert request == ["Current guidance"]
            # The fake transport confirms that only item zero was sent.
            turn = run.present(refs[:1], decision_id=selection)
            run.cite(refs[:1], turn=turn)
            run.feedback(
                {
                    "assessments": [
                        {"target": "ref", "id": ref, "role": "direct", "issue": "none"}
                        for ref in refs[:1]
                    ]
                }
            )
        recorder.check(run.id, check_id="test-1", name="answer_match", verdict="pass")
        print(f"agent-feedback inspect {run.id} --db search.sqlite3")


if __name__ == "__main__":
    main()

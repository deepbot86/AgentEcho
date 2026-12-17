"""Count only discretionary selections when measuring preference."""

from agent_feedback import Recorder


def main():
    with Recorder.open("choices.sqlite3", project="checkout") as rec:
        for mode, provider in [
            ("required", "cache"),
            ("discretionary", "catalog"),
            ("discretionary", "catalog"),
        ]:
            with rec.run(agent="shopper", task="stock", hooks=["decisions"]) as run:
                decision = run.decision(
                    "select_tool",
                    tool_options=["cache", "catalog"],
                    selected_tool=provider,
                    source="agent" if mode == "discretionary" else "host",
                    selection_mode=mode,
                    candidate_coverage="complete",
                    policy_version="v1",
                )
                with run.call(provider, decision_id=decision):
                    pass
    print("agent-feedback choices --db choices.sqlite3")


if __name__ == "__main__":
    main()

"""A tool can be useful even when the regression suite fails."""

from agent_feedback import Recorder


def main():
    with Recorder.open(
        "coding.sqlite3", project="coding", required_checks={"fix": ["suite"]}
    ) as rec:
        with rec.run(agent="developer", task="fix", hooks=["dependencies", "survey"]) as run:
            with run.call("edit") as edit:
                patch = {"one": 1}
            with run.call("test", depends_on=[edit]):
                passed = patch.get("two") == 2
            handler = run.feedback_tool()
            handler(assessments=[dict(target="call", id=edit.id, role="direct", issue="none")])
        rec.check(run.id, check_id="suite-1", name="suite", verdict="pass" if passed else "fail")
        print(f"agent-feedback inspect {run.id} --db coding.sqlite3")


if __name__ == "__main__":
    main()

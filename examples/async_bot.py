"""Async message handler. The survey runs only after delivery."""

import asyncio

from agent_feedback import Recorder


async def survey(facts):
    # Your own agent could return structured feedback here.
    return {
        "assessments": [
            {"target": "call", "id": key, "role": "verification", "issue": "none"}
            for key, tool in facts["calls"].items()
            if tool == "lookup"
        ]
    }


async def main():
    async with Recorder.open("bot.sqlite3", project="bot") as recorder:

        @recorder.wrap("lookup")
        async def lookup(message):
            await asyncio.sleep(0)
            return "Order delivered"

        async def on_message(message):
            with recorder.run(agent="chat", task="orders", hooks=["survey"]) as run:
                answer = await lookup(message)
                print(answer)  # Simulated delivery to the channel
                run.retrospective(survey, probability=1)
            return run.id

        run_id = await on_message("Where is my order?")
    print(f"agent-feedback inspect {run_id} --db bot.sqlite3")


if __name__ == "__main__":
    asyncio.run(main())

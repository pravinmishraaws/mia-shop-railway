import os
import sys
import json
import time
import asyncio

import mia
from mia import Client, SERVER, CLOCK

with open("day-14/tests.json") as file:
    TESTS = json.load(file)
PASS_MARK = int(os.getenv("PASS_MARK", len(TESTS)))


def clean(text):
    text = text.replace("\u2019", "'")
    return " ".join(text.lower().split())


def check(test, reply, used):
    problems = []
    text = clean(reply)
    for words in test["must"]:
        if not any(clean(word) in text for word in words):
            problems.append("missing: "
                            + " or ".join(words))
    for word in test.get("must_not", []):
        if clean(word) in text:
            problems.append("should not say: " + word)
    tool = test.get("tool")
    if tool and tool not in used:
        problems.append("did not use " + tool)
    return problems


async def main():
    async with (Client(SERVER) as shop,
                Client(CLOCK) as clock):
        job, tools, where = await mia.plug_in(shop, clock)
        passed = 0
        began = time.time()
        results = []
        for number, test in enumerate(TESTS, start=1):
            question = test["question"]
            mia.CUSTOMER = test.get("customer", "test")
            messages = [
                {"role": "system", "content": job},
                {"role": "user", "content": question},
            ]
            reply, used = await mia.answer(messages, tools,
                                           where)
            problems = check(test, reply, used)
            if problems:
                print(f"Test {number}: FAIL", question)
                for problem in problems:
                    print("   -", problem)
                print("   Mia said:", reply)
            else:
                passed += 1
                print(f"Test {number}: PASS", question)
            results.append({"question": question,
                            "reply": reply,
                            "used": used,
                            "problems": problems})
        print(f"Score: {passed} of {len(TESTS)}")
        seconds = round(time.time() - began)
        print(f"Model calls: {mia.USAGE['calls']},",
              f"tokens: {mia.USAGE['tokens']},",
              f"seconds: {seconds}")
    with open("data/results.json", "w") as file:
        json.dump(results, file, indent=2)
    if passed < PASS_MARK:
        print(f"Below the pass mark of {PASS_MARK}.",
              "Do not deploy.")
        sys.exit(1)


asyncio.run(main())

import sys
import asyncio
from openai import OpenAI

import mia
from mia import Client, SERVER, CLOCK

QUESTION = "Do you have Jasmine Green in stock?"


async def main():
    mia.client = OpenAI(base_url="http://localhost:9/v1",
                        api_key="none", max_retries=0)
    async with (Client(SERVER) as shop,
                Client(CLOCK) as clock):
        job, tools, where = await mia.plug_in(shop, clock)
        messages = [
            {"role": "system", "content": job},
            {"role": "user", "content": QUESTION},
        ]
        try:
            reply, used = await mia.answer(messages, tools,
                                           where)
        except Exception as error:
            print("Down test: FAIL,", type(error).__name__)
            sys.exit(1)
    print("Mia said:", reply)
    if "check_stock" not in used:
        print("Down test: FAIL, no stock check")
        sys.exit(1)
    print("Down test: PASS")


asyncio.run(main())

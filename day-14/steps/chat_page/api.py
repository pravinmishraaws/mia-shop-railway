import uuid
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from langgraph.types import Command

import mia
from mia import Client, SERVER, CLOCK, AsyncSqliteSaver

SHOP = {}
ONE_AT_A_TIME = asyncio.Lock()


@asynccontextmanager
async def lifespan(app):
    async with (Client(SERVER) as shop,
                Client(CLOCK) as clock,
                AsyncSqliteSaver.from_conn_string(
                    "data/saved.db") as saver):
        SHOP["shop"], SHOP["clock"] = shop, clock
        SHOP["graph"] = mia.build(saver)
        yield


app = FastAPI(lifespan=lifespan)


class Question(BaseModel):
    customer: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=1000)


class Answer(BaseModel):
    customer: str = Field(min_length=1, max_length=40)
    answer: str = Field(pattern="^(yes|no)$")


@app.get("/")
def page():
    return FileResponse(mia.HERE + "/page.html")


def waiting(saved):
    return any(task.interrupts for task in saved.tasks)


async def plug_in(customer):
    mia.CUSTOMER = customer
    job, mia.TOOLS, mia.WHERE = await mia.plug_in(
        SHOP["shop"], SHOP["clock"])
    return job


@app.post("/chat")
async def chat(question: Question):
    customer = question.customer.strip().lower()
    async with ONE_AT_A_TIME:
        job = await plug_in(customer)
        config = {"configurable": {"thread_id": customer}}
        saved = await SHOP["graph"].aget_state(config)
        if waiting(saved):
            return {"reply": "Your last question is still "
                    "waiting for the team.",
                    "waiting": True}
        messages = mia.open_notebook(customer)
        messages[0]["content"] = job
        text = mia.hide_private(question.text)
        messages.append({"role": "user", "content": text})
        mia.save_message(customer, "user", text)
        start = {"messages": messages, "steps": 0,
                 "approved": False,
                 "job_id": uuid.uuid4().hex[:8]}
        return await run(start, config, customer)


@app.post("/team")
async def team(said: Answer):
    customer = said.customer.strip().lower()
    async with ONE_AT_A_TIME:
        await plug_in(customer)
        config = {"configurable": {"thread_id": customer}}
        saved = await SHOP["graph"].aget_state(config)
        if not waiting(saved):
            return {"reply": "Nothing is waiting.",
                    "waiting": False}
        return await run(Command(resume=said.answer),
                         config, customer)


async def run(start, config, customer):
    await SHOP["graph"].ainvoke(start, config,
                                durability="sync")
    saved = await SHOP["graph"].aget_state(config)
    if waiting(saved):
        asks = saved.tasks[0].interrupts[0].value
        return {"reply": "I asked the team. They will "
                "answer soon.", "waiting": True,
                "asks": asks}
    reply = saved.values["messages"][-1]["content"]
    mia.save_message(customer, "assistant", reply)
    return {"reply": reply, "waiting": False}

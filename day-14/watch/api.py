import os
import time
import uuid
import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from langgraph.types import Command

import mia
from mia import Client, SERVER, CLOCK, AsyncSqliteSaver
from monitor import router

logging.basicConfig(level=logging.WARNING,
                    format="%(asctime)s %(message)s",
                    datefmt="%H:%M:%S")
log = logging.getLogger("mia")
log.setLevel(logging.INFO)
logging.getLogger("openai").setLevel(logging.INFO)
SHOP = {}
ONE_AT_A_TIME = asyncio.Lock()
CALL_LIMIT = int(os.getenv("CALL_LIMIT", "500"))
TEAM_KEY = os.getenv("TEAM_KEY")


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
app.include_router(router)


class Question(BaseModel):
    customer: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=1000)


class Answer(BaseModel):
    customer: str = Field(min_length=1, max_length=40)
    answer: str = Field(pattern="^(yes|no)$")


@app.get("/")
def page():
    return FileResponse(mia.DAY_14 + "/page.html")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/ready")
async def ready():
    try:
        await SHOP["shop"].list_tools()
        mia.client.models.list()
    except Exception as error:
        log.info("not ready: %s", repr(error))
        return JSONResponse({"ready": False}, 503)
    return {"ready": True}


def is_team(key):
    return bool(TEAM_KEY) and key == TEAM_KEY


def not_team():
    return JSONResponse({"reply": "Only the team can "
                         "do this."}, 403)


def waiting(saved):
    return any(task.interrupts for task in saved.tasks)


async def plug_in(customer):
    mia.CUSTOMER = customer
    job, mia.TOOLS, mia.WHERE = await mia.plug_in(
        SHOP["shop"], SHOP["clock"])
    return job


@app.post("/chat")
async def chat(question: Question,
               x_team_key: str = Header("")):
    customer = question.customer.strip().lower()
    if customer == mia.OWNER and not is_team(x_team_key):
        return not_team()
    if mia.USAGE["calls"] >= CALL_LIMIT:
        log.info("call limit reached: %d", CALL_LIMIT)
        return {"reply": "Mia is resting now. Please "
                "come back tomorrow.", "waiting": False}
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
        job_id = uuid.uuid4().hex[:8]
        mia.log_step(job_id, "guard", "hide_private",
                     note=text)
        messages.append({"role": "user", "content": text})
        mia.save_message(customer, "user", text)
        start = {"messages": messages, "steps": 0,
                 "approved": False,
                 "job_id": job_id}
        return await run(start, config, customer)


@app.post("/team")
async def team(said: Answer,
               x_team_key: str = Header("")):
    if not is_team(x_team_key):
        return not_team()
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
    request = uuid.uuid4().hex[:6]
    began = time.time()
    calls = mia.USAGE["calls"]
    try:
        async for step in SHOP["graph"].astream(
                start, config, stream_mode="updates",
                durability="sync"):
            for node in step:
                log.info("%s %s %s %.1fs", request,
                         customer, node,
                         time.time() - began)
    except Exception as error:
        log.exception("%s %s failed: %s", request,
                      customer, repr(error))
        return {"reply": "Sorry, something went wrong. "
                "Please try again in a minute.",
                "waiting": False, "request": request}
    log.info("%s %s done in %.1fs, model calls: %d",
             request, customer, time.time() - began,
             mia.USAGE["calls"] - calls)
    saved = await SHOP["graph"].aget_state(config)
    if waiting(saved):
        asks = saved.tasks[0].interrupts[0].value
        mia.log_step(saved.values["job_id"], "hand-off",
                     "team", status="waiting", note=asks)
        return {"reply": "I asked the team. They will "
                "answer soon.", "waiting": True,
                "asks": asks, "request": request}
    reply = saved.values["messages"][-1]["content"]
    mia.save_message(customer, "assistant", reply)
    return {"reply": reply, "waiting": False,
            "request": request}

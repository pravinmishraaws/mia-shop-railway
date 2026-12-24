import os
import sys
import re
import copy
import json
import sqlite3
import uuid
import asyncio
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI
from openai import APIConnectionError, APITimeoutError
from openai import InternalServerError, RateLimitError
from mcp import Client, StdioServerParameters
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

load_dotenv()
WAIT = float(os.getenv("WAIT_SECONDS", "60"))
client = OpenAI(timeout=WAIT, max_retries=2)
BACKUP_URL = os.getenv("BACKUP_URL")
backup = None
if BACKUP_URL:
    backup = OpenAI(base_url=BACKUP_URL, api_key="ollama",
                    timeout=120, max_retries=0)
CAN_HEAL = (APIConnectionError, APITimeoutError,
            InternalServerError, RateLimitError)

JOB = """You are Mia, the assistant of Little Leaf Tea,
a small online tea shop.
{rules}
If a rule does not answer the question, say you
don't know and offer to pass it to the team.
For other shop questions, use search_docs, and name
the source in brackets, like (returns.md / Sale items).
When a customer tells you something new about
themselves, like a wish or a favourite tea, save it
with remember. Never save what you already know.
If what you know about the customer answers the
question, answer from it, without a tool.
You can check stock with check_stock.
Answer in plain text, in at most three sentences."""

OWNER = "anna"
OWNER_JOB = """You help Anna, the owner of Little Leaf Tea,
with her work. Check stock with check_stock. When a
tea has fewer than 5 tins, order more with
reorder_stock. Write friendly replies to reviews,
and short texts for the newsletter when she asks.
Answer in plain text, in at most three sentences."""
OWNER_TOOLS = ["check_stock", "reorder_stock",
               "search_docs"]

# LangGraph runs think in another thread, and think
# now writes to the log: let every thread use db.
db = sqlite3.connect("data/mia.db", check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS messages"
           " (customer TEXT, role TEXT, content TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS facts"
           " (customer TEXT, fact TEXT)")
db.execute("CREATE TABLE IF NOT EXISTS steps"
           " (time TEXT, conversation TEXT, customer TEXT,"
           " kind TEXT, name TEXT, tokens_in INTEGER,"
           " tokens_out INTEGER, cost REAL, model TEXT,"
           " status TEXT, note TEXT)")
CUSTOMER = "test"

# Dollars for one million tokens, as on Day 1.
# A model on your own computer is free: not in the list.
PRICES = {"gpt-6-luna": (0.10, 0.50)}


def log_step(conversation, kind, name, usage=None,
             model="", status="ok", note=""):
    tokens_in = usage.prompt_tokens if usage else 0
    tokens_out = usage.completion_tokens if usage else 0
    price_in, price_out = PRICES.get(model, (0, 0))
    cost = (tokens_in * price_in
            + tokens_out * price_out) / 1_000_000
    now = datetime.now().isoformat(timespec="seconds")
    db.execute("INSERT INTO steps VALUES"
               " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (now, conversation, CUSTOMER, kind, name,
                tokens_in, tokens_out, cost, model,
                status, str(note)[:120]))
    db.commit()


def save_message(customer, role, content):
    db.execute("INSERT INTO messages VALUES (?, ?, ?)",
               (customer, role, content))
    db.commit()


def load_messages(customer):
    rows = db.execute("SELECT role, content FROM messages"
                      " WHERE customer = ?", (customer,))
    return [{"role": role, "content": content}
            for role, content in rows]


KEEP = 4


def summarise(customer, old):
    lines = [f"{m['role']}: {m['content']}"
             for m in old[:-KEEP]]
    reply = client.chat.completions.create(
        model=os.environ["MODEL"],
        messages=[{"role": "user", "content":
                   "Summarise this chat between a tea "
                   "shop and a customer in at most "
                   "three sentences. Keep names, "
                   "orders and wishes.\n\n"
                   + "\n".join(lines)}],
        reasoning_effort="none",
    )
    log_step("", "model", "summarise", reply.usage,
             os.environ["MODEL"])
    summary = reply.choices[0].message.content
    print("   [Summary:", summary, "]")
    db.execute("DELETE FROM messages WHERE customer = ?",
               (customer,))
    save_message(customer, "system",
                 "Earlier chats, in short: " + summary)
    for m in old[-KEEP:]:
        save_message(customer, m["role"], m["content"])


def remember(fact):
    if fact in load_facts(CUSTOMER):
        return {"already saved": fact}
    db.execute("INSERT INTO facts VALUES (?, ?)",
               (CUSTOMER, fact))
    db.commit()
    return {"saved": fact}


def load_facts(customer):
    rows = db.execute("SELECT fact FROM facts"
                      " WHERE customer = ?", (customer,))
    return [fact for (fact,) in rows]


REMEMBER = {"type": "function", "function": {
        "name": "remember",
        "description": ("Save one short fact about "
                        "this customer for next time, "
                        "like a wish or a favourite tea"),
        "parameters": {
            "type": "object",
            "properties": {"fact": {"type": "string"}},
            "required": ["fact"],
        },
    }}


HIDDEN = ["customer", "key"]


def to_card(tool):
    params = copy.deepcopy(tool.input_schema)
    for field in HIDDEN:
        params["properties"].pop(field, None)
        if field in params.get("required", []):
            params["required"].remove(field)
    return {"type": "function", "function": {
        "name": tool.name,
        "description": tool.description,
        "parameters": params,
    }}


USAGE = {"calls": 0, "tokens": 0}


def ask(messages, tools, conversation=""):
    model = os.environ["MODEL"]
    try:
        reply = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            reasoning_effort="none",
        )
    except CAN_HEAL as error:
        log_step(conversation, "model", "think",
                 model=model, status="error",
                 note=type(error).__name__)
        if backup is None:
            raise
        print("   [Main kitchen failed:",
              type(error).__name__ + ". Second kitchen]")
        model = os.environ["BACKUP_MODEL"]
        reply = backup.chat.completions.create(
            model=model,
            messages=messages,
            tools=tools,
            reasoning_effort="none",
        )
    USAGE["calls"] += 1
    USAGE["tokens"] += reply.usage.total_tokens
    asked = reply.choices[0].message
    names = [call.function.name
             for call in asked.tool_calls or []]
    note = "answers"
    if names:
        note = "asks for " + ", ".join(names)
    log_step(conversation, "model", "think", reply.usage,
             model, note=note)
    return asked


MAX_STEPS = 5
NEEDS_CUSTOMER = ["get_order", "refund"]
NEEDS_YES = ["refund"]
NEEDS_KEY = ["refund"]
OWNER_ONLY = ["reorder_stock"]


NO_REFUND = ("The team said no to this refund, so "
             "nothing was paid. I can pass your "
             "question to the team.")


HERE = os.path.dirname(__file__)
DAY_14 = os.path.dirname(HERE)
SERVER = StdioServerParameters(
    command=sys.executable,
    args=[DAY_14 + "/shop_server.py"],
    env=dict(os.environ))
CLOCK = StdioServerParameters(
    command=sys.executable,
    args=["-m", "mcp_server_time",
          "--local-timezone", "Europe/Berlin"])


def open_notebook(customer):
    old = load_messages(customer)
    if len(old) > 2 * KEEP:
        summarise(customer, old)
        old = load_messages(customer)
    messages = [{"role": "system", "content": JOB}] + old
    facts = load_facts(customer)
    if facts:
        note = "What you know about this customer:\n- "
        note = note + "\n- ".join(facts)
        messages.append({"role": "system", "content": note})
    return messages


def allowed(name):
    if CUSTOMER == OWNER:
        return name in OWNER_TOOLS
    return name not in OWNER_ONLY


async def plug_in(shop, clock):
    read = await shop.read_resource("shop://rules")
    job = JOB.format(rules=read.contents[0].text)
    tools = [REMEMBER]
    if CUSTOMER == OWNER:
        job, tools = OWNER_JOB, []
    where = {}
    for server in [shop, clock]:
        listed = await server.list_tools()
        for tool in listed.tools:
            if not allowed(tool.name):
                continue
            tools.append(to_card(tool))
            where[tool.name] = server
    return job, tools, where


CARD = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def hide_private(text):
    text = CARD.sub("[card number]", text)
    return EMAIL.sub("[email]", text)


class Job(TypedDict):
    messages: list
    steps: int
    approved: bool
    job_id: str


TOOLS = []
WHERE = {}


def as_message(asked):
    message = {"role": "assistant",
               "content": asked.content}
    if asked.tool_calls:
        message["tool_calls"] = [
            {"id": call.id, "type": "function",
             "function": {
                 "name": call.function.name,
                 "arguments": call.function.arguments}}
            for call in asked.tool_calls]
    return message


def think(job):
    asked = ask(job["messages"], TOOLS, job["job_id"])
    message = as_message(asked)
    return {"messages": job["messages"] + [message],
            "steps": job["steps"] + 1}


def calls_in(job):
    return job["messages"][-1].get("tool_calls", [])


def after_think(job):
    calls = calls_in(job)
    if not calls:
        return END
    if job["steps"] >= MAX_STEPS:
        return "give_up"
    for call in calls:
        if call["function"]["name"] in NEEDS_YES:
            return "team"
    return "tools"


def team(job):
    print("   [Mia asks the team]")
    asks = []
    for call in calls_in(job):
        name = call["function"]["name"]
        if name in NEEDS_YES:
            args = json.loads(call["function"]["arguments"])
            args["customer"] = CUSTOMER
            asks.append([name, args])
    said = interrupt(asks)
    log_step(job["job_id"], "hand-off", "team",
             note="the team said " + str(said))
    return {"approved": said == "yes"}


def after_team(job):
    if job["approved"]:
        return "tools"
    return "said_no"


def said_no(job):
    results = [{"role": "tool", "tool_call_id": call["id"],
                "content": '{"error": "The team said no"}'}
               for call in calls_in(job)]
    reply = {"role": "assistant", "content": NO_REFUND}
    return {"messages": job["messages"] + results + [reply]}


async def use_tools(job):
    results = []
    for call in calls_in(job):
        name = call["function"]["name"]
        args = json.loads(call["function"]["arguments"])
        if name in NEEDS_CUSTOMER:
            args["customer"] = CUSTOMER
        if name in NEEDS_KEY:
            args["key"] = job["job_id"] + call["id"]
        print(f"   [Mia uses {name} {args}]")
        if name == "remember":
            result = json.dumps(remember(**args))
        else:
            done = await WHERE[name].call_tool(name, args)
            result = "\n".join(piece.text
                               for piece in done.content)
        failed = '"error"' in result
        log_step(job["job_id"], "tool", name,
                 status="error" if failed else "ok",
                 note=args)
        if os.getenv("POWER_CUT") == name:
            print("   [Power cut!]")
            os._exit(1)
        results.append({"role": "tool",
                        "tool_call_id": call["id"],
                        "content": result})
    return {"messages": job["messages"] + results}


def give_up(job):
    log_step(job["job_id"], "guard", "max_steps",
             status="stopped", note=f"{MAX_STEPS} steps")
    results = [{"role": "tool", "tool_call_id": call["id"],
                "content": '{"error": "Not run"}'}
               for call in calls_in(job)]
    reply = {"role": "assistant", "content":
             "Sorry, I need a person to help here."}
    return {"messages": job["messages"] + results + [reply]}


def build(saver):
    graph = StateGraph(Job)
    graph.add_node("think", think)
    graph.add_node("team", team)
    graph.add_node("tools", use_tools)
    graph.add_node("said_no", said_no)
    graph.add_node("give_up", give_up)
    graph.add_edge(START, "think")
    graph.add_conditional_edges(
        "think", after_think,
        ["tools", "team", "give_up", END])
    graph.add_conditional_edges(
        "team", after_team, ["tools", "said_no"])
    graph.add_edge("tools", "think")
    graph.add_edge("said_no", END)
    graph.add_edge("give_up", END)
    return graph.compile(checkpointer=saver)


async def run_job(graph, config, start):
    job = await graph.ainvoke(start, config,
                              durability="sync")
    while "__interrupt__" in job:
        asks = job["__interrupt__"][0].value
        said = "yes"
        for name, args in asks:
            said = team_answer(name, args)
            if said != "yes":
                break
        if said == "later":
            return None
        job = await graph.ainvoke(Command(resume=said),
                                  config,
                                  durability="sync")
    return job


def team_answer(name, args):
    print(f"   [Mia asks the team: {name} {args}]")
    said = input("   Team, yes or no? ").strip().lower()
    if said in ["yes", "later"]:
        return said
    return "no"


def used_in(messages):
    return [call["function"]["name"]
            for message in messages
            if isinstance(message, dict)
            for call in message.get("tool_calls", [])]


async def answer(messages, tools, where):
    global TOOLS, WHERE
    TOOLS, WHERE = tools, where
    graph = build(InMemorySaver())
    config = {"configurable": {"thread_id": "test"}}
    start = {"messages": list(messages), "steps": 0,
             "approved": False,
             "job_id": uuid.uuid4().hex[:8]}
    job = await run_job(graph, config, start)
    new = job["messages"][len(messages):]
    messages[:] = job["messages"]
    return new[-1]["content"], used_in(new)


async def main():
    global CUSTOMER, TOOLS, WHERE
    CUSTOMER = input("Your name: ").strip().lower()
    messages = open_notebook(CUSTOMER)
    print("Mia: Hi! I'm Mia. Type bye to stop.")
    config = {"configurable": {"thread_id": CUSTOMER}}
    async with (Client(SERVER) as shop,
                Client(CLOCK) as clock,
                AsyncSqliteSaver.from_conn_string(
                    "data/saved.db") as saver):
        job, TOOLS, WHERE = await plug_in(shop, clock)
        messages[0]["content"] = job
        print("   [Tools from the servers:",
              ", ".join(WHERE) + "]")
        graph = build(saver)
        saved = await graph.aget_state(config)
        if saved.next:
            print("   [Found an unfinished job:",
                  ", ".join(saved.next) + "]")
            done = await run_job(graph, config, None)
            messages = finish(done, CUSTOMER)
            if messages is None:
                return
        while True:
            question = input("You: ")
            if question == "bye":
                print("Mia: Bye! Come back soon.")
                break
            if question.startswith("/complaint "):
                order_id = question.split()[1]
                got = await shop.get_prompt(
                    "complaint", {"order_id": order_id})
                question = got.messages[0].content.text
                print("   [Prompt from the server]")
            question = hide_private(question)
            messages.append({"role": "user",
                             "content": question})
            save_message(CUSTOMER, "user", question)
            start = {"messages": messages, "steps": 0,
                     "approved": False,
                     "job_id": uuid.uuid4().hex[:8]}
            done = await run_job(graph, config, start)
            messages = finish(done, CUSTOMER)
            if messages is None:
                return


def finish(done, customer):
    if done is None:
        print("Mia: The team will answer later. "
              "I saved where we are.")
        return None
    reply = done["messages"][-1]["content"]
    print("Mia:", reply)
    save_message(customer, "assistant", reply)
    return done["messages"]


if __name__ == "__main__":
    asyncio.run(main())

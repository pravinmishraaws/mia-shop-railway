import os
import json
import sqlite3
from datetime import date, timedelta
from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter()
HERE = os.path.dirname(__file__)
TODAY = "date(time) = date('now', 'localtime')"
WEEK = "date(time) >= date('now', 'localtime', '-6 days')"


def rows(sql, *values):
    db = sqlite3.connect("data/mia.db")
    db.row_factory = sqlite3.Row
    found = [dict(row) for row in db.execute(sql, values)]
    db.close()
    return found


def number(sql):
    return rows(sql)[0]["n"] or 0


def load(name, empty):
    try:
        with open("data/" + name) as file:
            return json.load(file)
    except FileNotFoundError:
        return empty


WAITING = """SELECT * FROM steps AS s
WHERE kind = 'hand-off' AND status = 'waiting'
AND NOT EXISTS (SELECT 1 FROM steps AS t
  WHERE t.conversation = s.conversation
  AND t.kind = 'hand-off' AND t.rowid > s.rowid)"""

STATUS = {"waiting": "waiting for the team",
          "stopped": "stopped by a guard",
          "error": "failed"}


def conversations():
    latest = rows("SELECT conversation, customer,"
                  " MIN(time) AS started, SUM(cost) AS cost"
                  " FROM steps WHERE conversation != ''"
                  " GROUP BY conversation"
                  " ORDER BY MAX(rowid) DESC LIMIT 20")
    for talk in latest:
        talk["steps"] = rows(
            "SELECT time, kind, name, tokens_in, tokens_out,"
            " cost, model, status, note FROM steps"
            " WHERE conversation = ? ORDER BY rowid",
            talk["conversation"])
        last = talk["steps"][-1]["status"]
        talk["status"] = STATUS.get(last, "done")
    return latest


def cost_per_day():
    found = rows("SELECT date(time) AS day, SUM(cost) AS cost"
                 " FROM steps GROUP BY day")
    cost = {row["day"]: row["cost"] for row in found}
    days = [date.today() - timedelta(days=n)
            for n in range(13, -1, -1)]
    return [{"day": day.isoformat(),
             "cost": cost.get(day.isoformat(), 0)}
            for day in days]


@router.get("/monitor")
def monitor_page():
    return FileResponse(HERE + "/monitor.html")


@router.get("/monitor/data")
def monitor_data():
    tests = load("results.json", [])
    talks = number("SELECT COUNT(DISTINCT conversation) AS n"
                   " FROM steps WHERE conversation != ''"
                   f" AND {TODAY}")
    cost_today = number("SELECT SUM(cost) AS n FROM steps"
                        f" WHERE {TODAY}")
    today = {
        "conversations": talks,
        "orders": number("SELECT COUNT(*) AS n FROM steps"
                         " WHERE name = 'reorder_stock'"
                         f" AND status = 'ok' AND {TODAY}"),
        "refunds_paid": number(
            "SELECT COUNT(*) AS n FROM steps"
            " WHERE name = 'refund'"
            f" AND status = 'ok' AND {TODAY}"),
        "refunds_held": len(rows(WAITING)),
        "cost_today": cost_today,
        "cost_week": number("SELECT SUM(cost) AS n"
                            f" FROM steps WHERE {WEEK}"),
        "cost_per_conversation": cost_today / max(talks, 1),
        "failed_checks": sum(1 for t in tests
                             if t["problems"]),
    }
    return {
        "today": today,
        "conversations": conversations(),
        "cost_per_day": cost_per_day(),
        "tools": rows("SELECT name, COUNT(*) AS calls"
                      " FROM steps WHERE kind = 'tool'"
                      " GROUP BY name ORDER BY calls DESC"),
        "stock": load("stock.json", {}),
        "reorders": load("reorders.json", []),
        "refunds_waiting": rows(WAITING),
        "refunds": load("refunds.json", []),
        "tests": tests,
    }

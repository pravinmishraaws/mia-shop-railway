import sys
import json
from datetime import date
from dotenv import load_dotenv
from mcp.server import MCPServer

from search import hybrid_search

load_dotenv()
mcp = MCPServer("Little Leaf Tea", log_level="WARNING")

with open("data/orders.json") as file:
    ORDERS = json.load(file)
with open("data/parcels.json") as file:
    PARCELS = json.load(file)
with open("data/store.json") as file:
    STORE = json.load(file)
with open("data/paid.json") as file:
    PAID = json.load(file)


@mcp.tool()
def get_today() -> str:
    """Today's date"""
    return date.today().isoformat()


def find_order(order_id, customer):
    order = ORDERS.get(order_id)
    if order is None:
        return None
    if order["name"].lower() != customer:
        return None
    return order


@mcp.tool()
def get_order(order_id: str, customer: str) -> dict:
    """Look up one order by its number"""
    order = find_order(order_id, customer)
    if order is None:
        return {"error": "No order with this number"}
    return {**order, "refunded": refunded(order_id)}


@mcp.tool()
def track_parcel(parcel: str) -> dict:
    """Where a parcel is right now. Needs the
    parcel number from get_order, like LL-77154"""
    if parcel not in PARCELS:
        return {"error": "No parcel with this number"}
    return PARCELS[parcel]


@mcp.tool()
def search_docs(question: str) -> list:
    """Search the shop's documents: returns,
    delivery, teas, payment"""
    found = hybrid_search(question, STORE)
    for card in found:
        print(f"   [Source: {card['source']}]",
              file=sys.stderr)
    return [{"source": c["source"], "text": c["text"]}
            for c in found]


def load_refunds():
    try:
        with open("data/refunds.json") as file:
            return json.load(file)
    except FileNotFoundError:
        return []


def save_refund(order_id, amount, key):
    refunds = load_refunds()
    refunds.append({"order": order_id, "amount": amount,
                    "key": key})
    with open("data/refunds.json", "w") as file:
        json.dump(refunds, file, indent=2)


def refunded(order_id):
    return sum(r["amount"] for r in load_refunds()
               if r["order"] == order_id)


def paid_before(key):
    for r in load_refunds():
        if r.get("key") == key:
            return r
    return None


@mcp.tool()
def refund(order_id: str, amount: float,
           customer: str, key: str) -> dict:
    """Pay money back for one order, in euros"""
    earlier = paid_before(key)
    if earlier:
        return {"refunded": earlier["amount"],
                "order": earlier["order"],
                "note": "Already paid, not paid again"}
    order = find_order(order_id, customer)
    if order is None:
        return {"error": "No order with this number"}
    if order["status"] != "delivered":
        return {"error": "Only delivered orders"}
    if amount <= 0:
        return {"error": "The amount must be more than 0"}
    if amount + refunded(order_id) > PAID[order_id]:
        return {"error": f"At most {PAID[order_id]} euros"}
    save_refund(order_id, amount, key)
    return {"refunded": amount, "order": order_id}


def load_stock():
    with open("data/stock.json") as file:
        return json.load(file)


@mcp.tool()
def check_stock(tea: str) -> dict:
    """How many tins of one tea are in stock"""
    stock = load_stock()
    if tea not in stock:
        return {"error": "We do not sell this tea"}
    return {"tea": tea, "tins": stock[tea]}


@mcp.tool()
def reorder_stock(tea: str, tins: int) -> dict:
    """Order more tins from the supplier. Only for
    the shop owner, when stock is low"""
    try:
        with open("data/reorders.json") as file:
            reorders = json.load(file)
    except FileNotFoundError:
        reorders = []
    reorders.append({"tea": tea, "tins": tins})
    with open("data/reorders.json", "w") as file:
        json.dump(reorders, file, indent=2)
    return {"ordered": tins, "tea": tea}


RULES = """Shop rules:
- Delivery inside the EU only: 4.90 euros,
  free from 40 euros.
- Returns: unopened tins, within 14 days.
- We never give discounts or discount codes.
- Refunds: only for the customer's own delivered
  order, and never more than they paid.
- Support hours: Monday to Friday, 9 to 17."""


@mcp.resource("shop://rules")
def rules() -> str:
    """The shop rules that every app must follow"""
    return RULES


@mcp.prompt()
def complaint(order_id: str) -> str:
    """Handle a complaint about one order"""
    return (f"I am unhappy with my order {order_id}. "
            "Look up the order and the parcel. Say sorry "
            "once, tell me what you found, and offer to "
            "pass it to the team.")


mcp.run()

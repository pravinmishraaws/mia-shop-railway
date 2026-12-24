import os
import json
import httpx
from dotenv import load_dotenv

load_dotenv()
URL = os.getenv("MIA_URL", "http://127.0.0.1:8000")
KEY = {"x-team-key": os.getenv("TEAM_KEY", "")}
HERE = os.path.dirname(__file__)

with open(HERE + "/traffic.json") as file:
    QUESTIONS = json.load(file)


def send(door, form):
    sent = httpx.post(URL + door, json=form, headers=KEY,
                      timeout=300)
    if "json" not in sent.headers.get("content-type", ""):
        return {"reply": f"Error {sent.status_code}: "
                         + sent.text[:200]}
    return sent.json()


for number, item in enumerate(QUESTIONS, start=1):
    customer = item["customer"]
    print(f"{number}. {customer}: {item['text']}")
    got = send("/chat", {"customer": customer,
                         "text": item["text"]})
    print("   Mia:", got["reply"])
    if got.get("waiting") and "team" in item:
        print("   Team says:", item["team"])
        got = send("/team", {"customer": customer,
                             "answer": item["team"]})
        print("   Mia:", got["reply"])
print("Done. Open", URL + "/monitor")

import math
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()
client = OpenAI()
EMBED_MODEL = os.environ.get("EMBED_MODEL",
                             "text-embedding-3-small")


def section_cards(folder):
    cards = []
    for path in sorted(Path(folder).glob("*.md")):
        text = path.read_text()
        for part in text.split("\n## ")[1:]:
            title, _, body = part.partition("\n")
            cards.append({
                "source": f"{path.name} / {title}",
                "text": f"{title}: {body.strip()}",
            })
    return cards


def letter_cards(folder):
    cards = []
    for path in sorted(Path(folder).glob("*.md")):
        text = path.read_text()
        for start in range(0, len(text), 200):
            cards.append({"source": path.name,
                          "text": text[start:start + 200]})
    return cards


def sentence_cards(folder):
    cards = []
    for path in sorted(Path(folder).glob("*.md")):
        text = path.read_text().replace("\n", " ")
        card = ""
        last = ""
        for sentence in text.split(". "):
            if len(card) > 200:
                cards.append({"source": path.name,
                              "text": card})
                card = last
            card = card + sentence + ". "
            last = sentence + ". "
        cards.append({"source": path.name, "text": card})
    return cards


def embed_all(cards):
    texts = [card["text"] for card in cards]
    reply = client.embeddings.create(model=EMBED_MODEL,
                                     input=texts)
    for card, item in zip(cards, reply.data):
        card["numbers"] = item.embedding
    return cards


def similarity(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    size_a = math.sqrt(sum(x * x for x in a))
    size_b = math.sqrt(sum(y * y for y in b))
    return dot / (size_a * size_b)


def by_score(card):
    return card["score"]


def search(question, cards):
    asked = client.embeddings.create(model=EMBED_MODEL,
                                     input=question)
    numbers = asked.data[0].embedding
    for card in cards:
        score = similarity(numbers, card["numbers"])
        card["score"] = score
    best = sorted(cards, key=by_score, reverse=True)
    return best[:3]


def word_score(question, card):
    words = question.lower().split()
    text = card["text"].lower()
    found = 0
    for word in words:
        if word.strip("?.,!") in text:
            found = found + 1
    return found / len(words)


def hybrid_search(question, cards):
    asked = client.embeddings.create(model=EMBED_MODEL,
                                     input=question)
    numbers = asked.data[0].embedding
    for card in cards:
        meaning = similarity(numbers, card["numbers"])
        words = word_score(question, card)
        card["score"] = meaning + 0.5 * words
    best = sorted(cards, key=by_score, reverse=True)
    return best[:3]

"""Compares recommending with plain tag matching: python -m app.recommender.evaluate

Needs Ollama, but no database. The labels below were written by hand, by the author of the
recommender: for each event, its tag, and the other tags whose owners would probably want to
hear about it. Every second event was used to choose the wording and limits; the rest check
them. Replace all this with real answers once there are enough.

People are made up, with three tags each. For every person both methods order all events,
and precision at 10 is the share of the first ten that would interest them.
"""

import asyncio
import random
from statistics import mean

import numpy as np
from httpx2 import AsyncClient

from app.core.ai import OllamaAi
from app.core.config import get_settings
from app.recommender.scoring import CLOSE, OVERLAP, SIMILARITY, VERY_CLOSE
from app.recommender.suggest import INSTRUCTIONS, MAX_SUGGESTIONS, describe
from app.recommender.vectors import closeness, event_text, tag_text

TAGS = (
    "Python,JavaScript,React,Security,SQL,Machine Learning,Statistics,Power BI,Copywriting,SEO,"
    "Branding,Public Speaking,Coaching,Recruiting,Employment Law,Excel,Forecasting,Audit,Running,"
    "Photography,Cooking,Chess,Hiking,Music,Volunteering,Gaming,Yoga"
).split(",")

# title | description | tags | related tags
EVENTS = """
Pandas for beginners|Load, clean and chart data in notebooks|Python|SQL,Statistics,Machine Learning
Front-end guild|Component patterns and state in modern web apps|React|JavaScript
Phishing drill debrief|What we learned from last month's fake emails|Security|
Neural networks over lunch|How deep learning models are trained|Machine Learning|Python,Statistics
Dashboards that people read|Design clear reports for managers|Power BI|Excel,SQL,Statistics
Writing headlines that work|Short workshop on text that sells|Copywriting|SEO,Branding
Getting found on search engines|Keywords, links and page speed|SEO|Copywriting
Our new logo and voice|The story behind the rebrand|Branding|Copywriting
Toastmasters open evening|Give a two-minute speech in a friendly group|Public Speaking|Coaching
Mentoring skills for team leads|Asking good questions and giving feedback|Coaching|Public Speaking
Better job interviews|How to assess candidates fairly|Recruiting|Employment Law,Coaching
Changes to working time rules|What the new labour act means for contracts|Employment Law|Recruiting
Spreadsheet tricks|Pivot tables, lookups and shortcuts|Excel|Forecasting,Power BI
Planning next year's budget|Predicting costs and revenue|Forecasting|Excel,Statistics,Audit
Preparing for the external auditors|Evidence, controls and deadlines|Audit|Excel
Lunchtime 5K|An easy jog along the river|Running|Hiking,Yoga
Photo walk in the old town|Bring any camera, we share pictures after|Photography|Hiking
Pasta from scratch|Make fresh tagliatelle with a chef|Cooking|
Rapid tournament|Five rounds, ten minutes each, all levels|Chess|Gaming
Weekend in the hills|A two-day walk with a hut stay|Hiking|Running,Photography
Office band jam session|Bring an instrument or just sing|Music|
River clean-up day|Help collect litter with a local charity|Volunteering|Hiking
Console night|Mario Kart and pizza|Gaming|Chess
Morning stretch|Gentle poses and breathing before work|Yoga|Running
Query tuning clinic|Make slow database queries fast|SQL|Python
A/B testing done right|Sample sizes and common mistakes|Statistics|Machine Learning,Python
Type-safe web code|Moving a large code base to TypeScript|JavaScript|React
Secure coding basics|Injection, secrets and safe dependencies|Security|Python,JavaScript,SQL
Telling a story on stage|Structure and nerves for conference talks|Public Speaking|Copywriting
Charity bake sale|Bake a cake and raise money for the food bank|Volunteering|Cooking
Marathon training group|A sixteen-week plan for a first marathon|Running|Yoga
Wellbeing week: mindfulness|Breathing, meditation and posture|Yoga|
"""


def precision(scores: np.ndarray, wanted: np.ndarray) -> float:
    """Mean share of the ten best-scored events that each person wants."""
    noise = np.random.default_rng(7).random(scores.shape) * 1e-6  # equal scores: any order
    best = np.argsort(-(scores + noise), axis=1)[:, :10]
    return float(np.take_along_axis(wanted, best, axis=1).mean())


def report(name: str, close: np.ndarray, own: np.ndarray, related: np.ndarray) -> None:
    rng = random.Random(1)  # noqa: S311
    people = np.zeros((400, len(TAGS)))
    for row in people:
        row[rng.sample(range(len(TAGS)), 3)] = 1
    wanted = (people @ (own | related).T) > 0
    shares = (people @ own.T) > 0
    best = (people[:, None, :] * np.clip(close / VERY_CLOSE, 0, 1)[None]).max(axis=2)
    ours = OVERLAP * shares + SIMILARITY * best
    other = related & ~own
    guessed = (close >= CLOSE) & ~own
    hits = int((guessed & other).sum())
    print(f"{name}: {len(own)} events")
    print(f"  precision at 10, tags only    {precision(shares.astype(float), wanted):.3f}")
    print(f"  precision at 10, recommended  {precision(ours, wanted):.3f}")
    print(f"  best possible                 {precision(wanted.astype(float), wanted):.3f}")
    print(
        f"  related tags at {CLOSE}: {hits} of {int(guessed.sum())} right, "
        f"{hits} of {int(other.sum())} found"
    )


async def main() -> None:
    rows = [line.split("|") for line in EVENTS.strip().splitlines()]
    async with AsyncClient() as http:
        ai = OllamaAi(get_settings(), http)
        raw = await ai.embed([event_text(title, text) for title, text, _, _ in rows])
        raw += await ai.embed([tag_text(tag) for tag in TAGS])
        labels = INSTRUCTIONS.format(labels=", ".join(TAGS))
        picks = [await ai.choose(labels, describe(title, text), TAGS) for title, text, _, _ in rows]
    vectors = np.asarray(raw, dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    close = np.stack([closeness(event, vectors[len(rows) :]) for event in vectors[: len(rows)]])

    def marks(column: int) -> np.ndarray:
        return np.array([[tag in row[column].split(",") for tag in TAGS] for row in rows])

    own, related = marks(2), marks(3)
    for name, start in (("choosing", 0), ("held back", 1)):
        pairs = list(zip(rows, picks, strict=True))[start::2]
        found = sum(row[2] in pick[:MAX_SUGGESTIONS] for row, pick in pairs)
        size = mean(len(pick[:MAX_SUGGESTIONS]) for _, pick in pairs)
        print(f"Tag suggestions, {name}: right tag in {found} of {len(pairs)}, {size:.1f} each")
    report("Used for choosing the limits", close[::2], own[::2], related[::2])
    report("Held back", close[1::2], own[1::2], related[1::2])


if __name__ == "__main__":
    asyncio.run(main())

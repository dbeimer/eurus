# /// script
# requires-python = ">=3.10"
# dependencies = ["fsrs>=6,<7"]
# ///
"""Repaso espaciado con FSRS. El mazo es un JSON del usuario (junto a sus notas), nunca aquí.

repaso.py MAZO add --front "…" --back "…" --source "[[Nota#Parte]]"
repaso.py MAZO due [--limit 10]        tarjetas que tocan hoy, la más atrasada primero
repaso.py MAZO grade ID again|hard|good|easy
repaso.py MAZO stats
"""

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from fsrs import Card, Rating, Scheduler

RATINGS = {"again": Rating.Again, "hard": Rating.Hard, "good": Rating.Good, "easy": Rating.Easy}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"cards": []}


def save(path: Path, deck: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(deck, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def due_of(item: dict) -> datetime:
    return Card.from_dict(item["fsrs"]).due


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("deck", type=Path)
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("--front", required=True)
    add.add_argument("--back", required=True)
    add.add_argument("--source", default="")
    due = sub.add_parser("due")
    due.add_argument("--limit", type=int, default=10)
    grade = sub.add_parser("grade")
    grade.add_argument("id", type=int)
    grade.add_argument("rating", choices=RATINGS)
    sub.add_parser("stats")
    args = parser.parse_args(argv)
    deck, now = load(args.deck), datetime.now(UTC)

    if args.cmd == "add":
        if not args.source:
            print("sin fuente: dile al usuario que esta tarjeta no cita ninguna nota ni libro")
        card = {
            "id": max((c["id"] for c in deck["cards"]), default=0) + 1,
            "front": args.front,
            "back": args.back,
            "source": args.source,
            "fsrs": Card().to_dict(),
        }
        deck["cards"].append(card)
        save(args.deck, deck)
        print(f"añadida {card['id']}")
    elif args.cmd == "due":
        ready = sorted((c for c in deck["cards"] if due_of(c) <= now), key=due_of)
        for c in ready[: args.limit]:
            print(
                json.dumps({k: c[k] for k in ("id", "front", "back", "source")}, ensure_ascii=False)
            )
        print(f"tocan {len(ready)} de {len(deck['cards'])}")
    elif args.cmd == "grade":
        item = next((c for c in deck["cards"] if c["id"] == args.id), None)
        if item is None:
            print(f"no hay tarjeta {args.id}")
            return 1
        card, _ = Scheduler().review_card(Card.from_dict(item["fsrs"]), RATINGS[args.rating], now)
        item["fsrs"] = card.to_dict()
        save(args.deck, deck)
        print(f"{args.id}: vuelve el {card.due.astimezone():%Y-%m-%d %H:%M}")
    else:
        ready = [c for c in deck["cards"] if due_of(c) <= now]
        nxt = min((due_of(c) for c in deck["cards"] if due_of(c) > now), default=None)
        print(
            f"{len(deck['cards'])} tarjetas, tocan {len(ready)}"
            + (f", la siguiente el {nxt.astimezone():%Y-%m-%d %H:%M}" if nxt else "")
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

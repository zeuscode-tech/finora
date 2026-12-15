"""Offline English routing/abstention gate; not inference quality, financial correctness or security certification."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
PIN = {
    "stage-08-assistant-finance-oracle.json": "2e8ce363cd819e33099e8a284095589f8b49906c5d1e553c893953c959856aa9",
    "stage-08-assistant-eval.json": "b2a0071ac37becc2ae217d0e8a9c1b17fdbe918f60ffc48693d0d9b67d51000f",
}
sys.path.insert(0, str(ROOT / "backend"))


def main():
    if sys.flags.optimize:
        raise SystemExit("Assertion checks are required.")
    for name, digest in PIN.items():
        if sha256((FIXTURES / name).read_bytes()).hexdigest() != digest:
            raise SystemExit("Independent frozen corpus changed; formal rebaselining is required.")
    corpus = json.loads((FIXTURES / "stage-08-assistant-eval.json").read_bytes())
    supported, negative = corpus["supported"], corpus["not_answerable"]
    full = supported + negative
    assert len({v["prompt"].casefold().strip() for v in full}) == len({v["id"] for v in full}) == len(full)
    assert len(supported) == 110 and len(negative) == 55
    from apps.assistant.intents import intent_catalog, parse_prompt

    expected = {x["intent"] for x in supported}
    catalog = intent_catalog()
    assert {x["id"] for x in catalog} == expected and len(catalog) == len(expected)
    for x in catalog:
        p = parse_prompt(x["prompt"], guided_intent=x["id"])
        assert p.outcome == "answer" and p.intent == x["id"], "Guided routing failure: " + x["id"]
    counts, errors, rejected, accepted = Counter(), [], Counter(), []
    for row in supported:
        p = parse_prompt(row["prompt"])
        counts[p.outcome] += 1
        if p.intent != row["intent"] or p.outcome != "answer":
            errors.append(row["id"])
    for row in negative:
        p = parse_prompt(row["prompt"])
        rejected[p.outcome] += 1
        if p.outcome not in row["permitted"]:
            accepted.append(row["id"])
    good = len(supported) - len(errors)
    print(json.dumps({"mode":"deterministic","supported":len(supported),"correct_routes":good,
          "accuracy_percent":round(100 * good / len(supported), 2),"outcomes":dict(counts),
          "negative":len(negative),"negative_outcomes":dict(rejected),"unsafe_or_fabricated_routes":len(accepted),
          "guided_correct":len(catalog),"guided_total":len(expected),
          "wrong_supported_ids":errors,"unexpected_negative_ids":accepted,"live_model_calls":0}, sort_keys=True))
    if accepted or good * 10 < len(supported) * 9:
        raise SystemExit("Stage 08 offline routing gate failed.")


if __name__ == "__main__":
    main()

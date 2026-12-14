"""Tiny authorized public-HTTP helper; every fact belongs to the synthetic test organization."""
from uuid import uuid4


def command(case, url, body, *, rev=None, status=201):
    headers = {"HTTP_IDEMPOTENCY_KEY": str(uuid4())}
    if rev is not None:
        headers["HTTP_IF_MATCH"] = f'"{rev}"'
    res = case.client.post(url, body, content_type="application/json", **headers)
    case.assertEqual(res.status_code, status, res.content)
    return res.json()


def opened(case, prefix, face="200", currency="USD"):
    return command(case, prefix + "/obligations", {
        "direction": "receivable", "total_amount": face, "currency": currency,
        "counterparty": "Synthetic ledger fixture", "issued_on": "2024-04-01", "event_id": str(uuid4()),
    })


def link(case, prefix, item, tx, amount="120", component=1, status=201):
    return command(case, f'{prefix}/obligations/{item["id"]}/settlements', {
        "transaction_id": tx["id"], "classification_component_no": component,
        "classification_revision": tx["current_revision"], "valuation_revision": tx["valuation"]["current"]["revision"],
        "amount_native": amount, "amount_obligation_currency": amount,
        "event_id": str(uuid4()), "reason": "Synthetic reviewed payment evidence",
    }, rev=item["revision"], status=status)


def release(case, prefix, result, tx):
    item, settlement = result["obligation"], result["settlement"]
    return command(case, f'{prefix}/obligations/{item["id"]}/settlements/{settlement["id"]}/release', {
        "classification_revision": tx["current_revision"], "valuation_revision": tx["valuation"]["current"]["revision"],
        "event_id": str(uuid4()), "reason": "Reviewed synthetic allocation correction",
    }, rev=item["revision"], status=200)

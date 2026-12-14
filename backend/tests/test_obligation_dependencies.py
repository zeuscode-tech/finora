"""Scoped finance workflow: commitments consume eligible capacity, never additional cash."""
from uuid import uuid4
from django.test import TestCase
from tests.test_relationships import Cases
from tests.settlement_dependency_fixture import opened, link, release


class SettlementDependencies(Cases, TestCase):
    def fresh(self, tx):
        return self.client.get(self.tx + "/" + tx["id"]).json()

    def stale_fx(self, t):
        res = self.client.post(self.prefix + "/exchange-rates/resolutions", {
            "transaction_id": t["id"], "reason": "Review historical posting valuation",
        }, content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()), HTTP_IF_MATCH=t["valuation"]["etag"])
        self.assertEqual(res.status_code, 412, res.content)

    def test_protected_split_void_class_loan_transfer_fx_and_release(self):
        pieces = [self.component(1, "150", "operating_revenue"), self.component(2, "50", "operating_revenue")]
        before = self.classify(self.create_tx("200"), pieces)
        original_cash = self.balance()["amount"]
        item = opened(self, self.prefix)
        result = link(self, self.prefix, item, before)
        joined = self.fresh(before)
        self.assertEqual(self.balance()["amount"], original_cash)
        self.assertEqual((joined["current_revision"], joined["valuation"]["current"]["id"]),
                         (before["current_revision"], before["valuation"]["current"]["id"]))
        self.assertEqual(joined["revision"], before["revision"] + 1)
        self.assertTrue(joined["obligation_protected"])
        self.assertEqual(joined["obligation_links"], [{"amount_native":"120.00", "component_no":1,
                "obligation_id":item["id"], "settlement_id":result["settlement"]["id"]}])
        self.assertEqual([(r["allocated_native"],r["available_native"],r["eligible"]) for r in joined["settlement_components"]],
                         [("120.00","30.00",True),("0.00","50.00",True)])
        self.assertEqual(self.set_class(before, pieces).status_code, 412)
        self.stale_fx(before)
        loan = self.loan()
        transfer_out = self.movement("-20", "transfer", account=self.create(name="Transfer counter leg", opening_balance="0"))
        for resp in [self.set_class(joined, pieces),
                self.set_class(joined, [self.component(1,"200","loan_principal", loan_id=loan["id"])]),
                self.post(self.tx + "/" + before["id"] + "/void", {"reason":"Reviewed synthetic correction"}, rev=joined["revision"]),
                self.post(self.prefix + "/transfers", {"from_transaction_id":transfer_out["id"],"to_transaction_id":before["id"]})]:
            self.assertEqual(resp.status_code, 409, resp.content)
            self.assertEqual(resp.json()["code"], "settlement_dependency")
            self.assertEqual(resp.json()["blocking_links"], [{"transaction_id":before["id"], "obligation_id":item["id"], "settlement_id":result["settlement"]["id"]}])
        released = release(self, self.prefix, result, joined)
        self.assertEqual(released["settlement"]["state"], "released")
        end = self.fresh(before)
        self.assertFalse(end["obligation_protected"])
        self.assertEqual((end["revision"], end["current_revision"], end["settlement_components"][0]["available_native"]),
                         (joined["revision"]+1,before["current_revision"],"150.00"))
        self.stale_fx(joined)
        self.assertEqual(self.set_class(joined, pieces).status_code, 412)
        self.assertEqual(self.set_class(end, pieces).status_code, 201)

    def test_refund_and_settlement_overlap_is_component_specific_both_orders(self):
        t = self.classify(self.create_tx("200"), [self.component(1,"150","operating_revenue"),self.component(2,"50","operating_revenue")])
        item = opened(self, self.prefix)
        link(self, self.prefix, item, t, amount="20", component=1)
        movement = self.movement("-10", "refund_revenue", day="02")
        bad = self.post(self.prefix + "/refunds", self.refund_body(t,movement,c=1))
        self.assertEqual((bad.status_code,bad.json()["code"]),(409,"settlement_dependency"))
        # A refund on the other operating component remains valid and never reopens the obligation.
        self.register("refunds", self.refund_body(t,movement,c=2))
        current = self.fresh(t)
        self.assertEqual([(p["eligible"],p["reason"]) for p in current["settlement_components"]],
                         [(True,None),(False,"refund_original_component")])
        self.assertEqual([c["component_no"] for c in current["refundable_components"]], [2])
        originals = self.client.get(self.tx, {"candidate": "customer_original"}).json()["items"]
        self.assertIn(t["id"], [r["id"] for r in originals])
        other = opened(self, self.prefix, face="10")
        link(self, self.prefix, other, current, amount="5", component=2, status=409)
        self.assertEqual(self.fresh(t)["settlement_components"][1]["allocated_native"],"0.00")

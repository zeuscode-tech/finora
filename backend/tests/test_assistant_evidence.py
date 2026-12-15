"""Independent literal reads at the assistant/financial boundary on real PostgreSQL."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import json

from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.assistant.evidence import (
    SourceStale, attention, build_catalog, normalize_scope, validate_source, validate_sources,
)
from apps.finance.models import TransactionCategory
from apps.fx import services as fx
from apps.integration import rules
from apps.integration.rule_models import ClassificationSuggestion, SuggestionOutcome
from apps.reporting.models import ReportSnapshot
from tests import test_fx
from tests.test_reporting_numerical_oracles import ReportInputs

APRIL = {"from": "2024-04-01", "to_exclusive": "2024-05-01"}


def facts(rows, metric, **scope):
    return [f for f in rows["facts"] if f["metric"] == metric and all(
        f["scope"].get(k) == v for k, v in scope.items())]


@override_settings(FX_FIXTURE_MODE=True)
class AssistantEvidence(ReportInputs, TransactionTestCase):
    def query(self, intent, args=None, actor=None):
        return build_catalog(actor or self.owner, self.org.pk, intent, APRIL if args is None else args)

    def one(self, cat, metric, **filters):
        rows = facts(cat, metric, **filters)
        self.assertEqual(len(rows), 1, metric)
        return rows[0]

    def test_literally_canonical_and_no_capture_ledger_or_revision_mutation(self):
        cash, _, _ = self.canonical()
        self.attest(self.a); self.attest(cash)
        self.confirm(self.pin(self.a, "1255.00")); self.confirm(self.pin(cash, "100.00"))
        self.org.refresh_from_db()
        prior = (self.org.data_revision, self.cash_counts(), ReportSnapshot.objects.count())
        c = self.query("cash_position", actor=self.viewer)
        self.assertEqual(c["status"], "complete")
        self.assertEqual(self.one(c, "closing")["value"], "1355.00")
        self.assertEqual(self.one(c, "account.closing", account_id=self.a["id"])["value"], "1255.00")
        self.assertEqual(self.one(c, "account.closing", account_id=cash["id"])["value"], "100.00")
        for name, val in {"inflows": "610.00", "outflows": "255.00", "net": "355.00",
                          "external_inflows": "510.00", "external_outflows": "155.00",
                          "nature.financing": "250.00"}.items():
            flow = getattr(self, "_cash_flow", None) or self.query("cash_flow", {**APRIL, "display":"base_flow"})
            self._cash_flow = flow
            self.assertEqual(self.one(flow, name)["value"], val)
        result = self.query("operating_performance")
        for name, val in {"revenue": "180.00", "expense": "75.00", "surplus":"105.00", "margin_percent":"58.33"}.items():
            f = self.one(result, name)
            self.assertEqual((f["value"], f["kind"], f["unit"]), (val, "complete","percent" if name == "margin_percent" else "USD"))
        out = validate_sources(self.viewer,self.org.pk,[f["reference"] for f in c["facts"]])
        self.assertTrue(all(o["navigation"] == "open_current_view" and o["href"].startswith(f"/o/{self.org.pk}/reports/cash-flow?") for o in out))
        self.org.refresh_from_db()
        self.assertEqual(prior, (self.org.data_revision,self.cash_counts(),ReportSnapshot.objects.count()))

    def test_incomplete_unreconciled_variance_is_not_expense(self):
        cash, _, _ = self.canonical(classified=False)
        self.attest(self.a); self.attest(cash)
        self.pin(self.a, "1254.00"); self.confirm(self.pin(cash, "100.00"))
        result = self.query("operating_performance")
        self.assertEqual((self.one(result, "expense")["value"],self.one(result, "surplus")["value"]),("70.00","110.00"))
        self.assertEqual(self.one(result, "margin_percent")["kind"], "unavailable")
        self.assertEqual(self.one(result,"surplus")["kind"],"known_subtotal")
        self.assertTrue({"VARIANCE","UNCLASSIFIED"} <= set(result["reason_codes"]))
        rec = self.query("reconciliation")
        f = self.one(rec, "variance", account_id=self.a["id"])
        self.assertEqual((f["value"],f["unit"],f["kind"]),("-1.00","USD","observed"))
        self.assertIn("VARIANCE_IS_NOT_A_POSTING",rec["limitations"])
        cards = attention(self.owner,self.org.pk,APRIL)
        self.assertTrue(any(c["rule"] == "SIGNED_VARIANCE" and c["value"] == "-1.00" for c in cards["items"]))
        self.assertFalse(any(c["rule"] == "COMPARABLE_CHANGE" for c in cards["items"]))

    def test_private_frozen_fx_vs_new_values_and_no_implicit_pinning(self):
        eur = self.create(name="EUR",currency="EUR",opening_balance="0")
        fx.ingest(test_fx.quote())
        first = self.movement("100","operating_revenue",eur)
        second = self.movement("20","operating_revenue",eur,day="02")
        q = {**APRIL, "account_id":[eur["id"]], "display":"base_flow"}
        original = self.query("fx", {**q,"transaction_id":second["id"]})
        self.assertEqual(self.one(original,"fx.known_net")["value"], "110.00")
        self.assertEqual(self.one(original,"fx.missing_count")["value"], "1")
        self.assertIsNone(self.one(original,"fx.rate")["value"])
        self.assertIsNone(self.one(original,"fx.rate_date")["value"])
        snap = self.capture(self.read(ids=[eur["id"]], display="base_flow"))
        capture = {"snapshot_id":snap["id"],"transaction_id":second["id"]}
        self.must(self.changefx(second,"1.20"))
        now = self.query("fx",{**q,"transaction_id":second["id"]})
        self.assertEqual(self.one(now,"fx.known_net")["value"],"134.00")
        self.assertEqual(self.one(now,"fx.rate")["value"],"1.20000000000000")
        self.assertEqual(self.one(now,"fx.rate_method")["value"],"authorized_manual")
        self.must(self.changefx(first,"1.12"))
        self.assertEqual(self.one(self.query("fx",q),"fx.known_net")["value"],"136.00")
        old = self.query("fx",capture)
        self.assertEqual(self.one(old,"fx.known_net")["value"],"110.00")
        f=self.one(old,"posting.base_amount")
        self.assertIsNone(f["value"])
        link=validate_source(self.owner,self.org.pk,f["reference"])
        self.assertIn("?snapshot="+snap["id"], link["href"])
        self.assertEqual(link["navigation"], "immutable_capture")
        self.assertGreater(link["position"],0)
        self.assertTrue(link["evidence_href"].endswith("transaction_id="+second["id"]))
        with self.assertRaises(NotFound):
            self.query("fx",capture,self.viewer)
        with self.assertRaises(SourceStale):
            validate_source(self.owner,self.org.pk,self.one(original,"fx.known_net")["reference"])
        self.assertEqual(ReportSnapshot.objects.count(),1)

    def test_fx_samples_prefer_missing_and_use_frozen_public_reference_date_and_source(self):
        # One bound transaction citation must not imply all examples were read
        # from page one or that a real base rounding to zero was missing FX.
        for _ in range(4):
            self.movement("1","operating_revenue")
        eur=self.create(name="Euro",currency="EUR",opening_balance="0")
        fx.ingest(test_fx.quote())
        self.movement("19","operating_revenue",eur)
        unseen=self.movement("15","operating_revenue",eur,day="02")
        snap=self.capture(self.read(display="base_flow"))
        for scope in (APRIL,{"snapshot_id":snap["id"]}):
            c=self.query("fx",scope)
            samples=facts(c,"fx.rate")
            self.assertEqual(len(samples),3)
            self.assertIsNone(samples[0]["value"])
            self.assertEqual(samples[0]["scope"]["transaction_id"],unseen["id"])
            providers=facts(c,"fx.public_reference_provider")
            self.assertEqual([f["value"] for f in providers],["demo"])
            self.assertTrue(all(f["reference"]["position"] for f in samples))

    def test_private_capture_expiring_during_financial_read_does_not_publish(self):
        from unittest.mock import patch
        from apps.assistant import evidence_finance
        from apps.reporting.services import Expired, owned_snapshot
        snap=self.capture(self.read())
        cutoff=owned_snapshot(self.owner,self.org.pk,snap["id"],payload=False).expires_at
        clock=[timezone.now()]
        project=evidence_finance.cash_position
        def finish_at_deadline(cat, report):
            project(cat,report)
            clock[0]=cutoff
        with patch("django.utils.timezone.now",side_effect=lambda: clock[0]), patch.object(
                evidence_finance,"cash_position",side_effect=finish_at_deadline):
            with self.assertRaises(Expired):
                self.query("cash_position", {"snapshot_id":snap["id"]})
        self.assertEqual(ReportSnapshot.objects.count(),1)

    def test_non_applicable_accounts_exact_exponents_and_closed_scope(self):
        jpy=self.create(name="Yen",currency="JPY",opening_balance="151")
        kwd=self.create(name="Dinar",currency="KWD",opening_balance="0.306")
        late=self.create(name="Later",opening_on="2024-05-01",opening_balance="999")
        c=self.query("cash_position",{**APRIL,"account_id":[jpy["id"],kwd["id"],late["id"]],"display":"base_flow"})
        self.assertEqual({(x["unit"],x["value"]) for x in facts(c,"closing")},{("JPY","151"),("KWD","0.306")})
        self.assertIsNone(self.one(c,"account.closing",account_id=late["id"])["value"])
        self.assertIn("NATIVE_STOCK_ONLY",c["limitations"])
        with self.assertRaises(NotFound):
            self.query("cash_flow",{**APRIL, "account_id":[str(uuid4())]})
        with self.assertRaises(ValidationError):
            self.query("obligations",{**APRIL, "account_id":[self.a["id"]]})
        for q in ({"known_at":"2020-01-01"}, {"account_id":[]}, {"account_id":[self.a["id"]]*2},
                  {"snapshot_id":str(uuid4()),**APRIL},{"from":"2024-03-10"}, {"to_exclusive":[]},
                  {"from":"2023-01-01","to_exclusive":"2025-01-01"}):
            with self.assertRaises(ValidationError):
                normalize_scope(q)

    def test_commitments_do_not_book_cash_and_no_unscheduled_overdue(self):
        day=timezone.now().date()
        ob=self.commitment("120.00", due_on=(day-timedelta(days=5)).isoformat())
        self.link_payment(ob,self.movement("40","operating_revenue"),"40")
        self.link_payment(ob,self.movement("50","operating_revenue"),"50")
        self.commitment("10.00")
        c=self.query("obligations",{"as_of":day.isoformat()})
        for k,v in {"outstanding_amount":"40.00","overdue_amount":"30.00","aging.days_1_30":"30.00","aging.unscheduled":"10.00"}.items():
            self.assertEqual(self.one(c,k)["value"],v)
        self.assertEqual(c["scope"]["account_scope"],"organization")
        self.assertEqual(self.one(self.query("cash_position"),"closing")["value"],"1090.00")

    def test_typed_comparison_context_and_denial_on_missing_coverage(self):
        self.create_tx("12.34")
        for group in ("native","base_flow"):
            c=self.query("compare_periods",{**APRIL,"metric":"net","display":group})
            self.assertEqual(self.one(c,"current.net")["value"],"12.34")
            for m in ("change.net","percent_change.net"):
                self.assertIsNone(self.one(c,m)["value"])
                self.assertTrue(self.one(c,m)["reason_codes"])
            self.assertEqual(c["scope"]["comparison_scopes"][0]["from"],"2024-04-01")
            self.assertEqual(c["scope"]["comparison_scopes"][1]["from"],"2024-03-02")

    def test_source_not_a_bearer_link_and_bound_expiry_without_recomputing_projection(self):
        c=self.query("cash_position")
        ref=self.one(c,"closing")["reference"]
        with self.assertRaises(NotFound):
            validate_source(self.viewer,self.org.pk,ref)
        altered=deepcopy(ref); altered["selector"]={"metric":"expense"}
        with self.assertRaises(NotFound):
            validate_source(self.owner,self.org.pk,altered)
        fake=deepcopy(ref); fake["query"]["from"]="1900-01-01"
        with self.assertRaises(NotFound):
            validate_source(self.owner,self.org.pk,fake)
        from unittest.mock import patch
        from apps.assistant.evidence import SourceExpired
        with patch("apps.assistant.evidence.timezone.now",return_value=timezone.now()+timedelta(days=1,minutes=1)):
            with self.assertRaises(SourceExpired):
                validate_source(self.owner,self.org.pk,ref)

    def test_rule_conflict_explains_existing_pins_only_and_hides_free_text(self):
        first=TransactionCategory.objects.create(organization=self.org, kind="operating_expense",name="Office")
        second=TransactionCategory.objects.create(organization=self.org, kind="operating_expense",name="Supplies")
        m=self.create_tx("-30.00",description="private description: Office Supplies")
        for cat in (first,second):
            rules.create_rule(self.editor,self.org.pk,{"name":"PRIVATE RULE LABEL","priority":1,
                "field":"description","operator":"contains","literal":"office","sign":"negative",
                "currency":"USD","category_id":str(cat.pk),"reason":"Authorized fixture"},
                str(uuid4()),uuid4())
        suggestion=rules.preview(self.editor,self.org.pk,{"transaction_id":m["id"]},'"'+str(m["revision"])+'"',str(uuid4()),uuid4())
        before=self.cash_counts()
        q={"suggestion_id":suggestion["id"]}
        c=self.query("rule_suggestion",q,self.viewer)
        self.assertEqual(self.one(c,"rule.state")["value"],"ambiguous")
        self.assertEqual(self.one(c,"rule.top_categories")["value"],"2")
        self.assertIn("RULE_CONFLICT_REQUIRES_REVIEW",c["reason_codes"])
        for raw in ("private description: Office Supplies","PRIVATE RULE LABEL","Authorized fixture"):
            self.assertNotIn(raw,json.dumps(c))
        self.assertEqual((ClassificationSuggestion.objects.count(),SuggestionOutcome.objects.count(),self.cash_counts()),(1,0,before))
        self.assertEqual(self.one(self.query("banking_status",{}),"bank.approved_original_postings")["value"],"0")

    def test_categories_are_approved_components_not_guessed_from_sign(self):
        cat=TransactionCategory.objects.create(organization=self.org,kind="operating_expense",name="Reviewed office")
        m=self.create_tx("-25")
        self.classify(m,[self.component(1,"-25","operating_expense",category_id=str(cat.pk))])
        self.create_tx("-500")
        c=self.query("category_analysis",{**APRIL,"category_id":str(cat.pk)})
        self.assertEqual((self.one(c,"category.signed_amount")["value"],self.one(c,"category.posting_count")["value"]),("-25.00","1"))
        self.assertIn("UNCLASSIFIED",c["reason_codes"])
        self.assertIn("NO_RANK_ACROSS_CURRENCIES",c["limitations"])

    def test_complete_comparison_boundaries_and_versioned_attention_threshold(self):
        from apps.finance import rec_coverage, reconciliation
        for day, amt, kind in (("01","-10","operating_expense"),("02","100","operating_revenue"),("03","200","operating_revenue")):
            self.movement(amt,kind,day=day)
        for d, close in enumerate(("990","1090","1290"),start=1):
            scope={"account_id":self.a["id"],"period_start":f"2024-04-{d:02}T00:00:00Z",
                   "period_end":f"2024-04-{d+1:02}T00:00:00Z"}
            before=rec_coverage.coverage(self.owner,self.org.pk,scope)
            rec_coverage.declare(self.owner,self.org.pk,{**scope,"reason":"Independent full day",
                "source_type":"manual","source_reference":"Synthetic day review"},str(uuid4()),uuid4(),'"'+before["fingerprint"]+'"')
            preview=reconciliation.preview(self.owner,self.org.pk,scope)
            self.confirm(reconciliation.create(self.owner,self.org.pk,{**scope,"observed_closing":close,
                "reason":"Independent synthetic observation","boundary_claim":"before_exclusive_end"},str(uuid4()),uuid4(),
                etag='"'+preview["fingerprint"]+'"'))
        day2={"from":"2024-04-02","to_exclusive":"2024-04-03"}
        day3={"from":"2024-04-03","to_exclusive":"2024-04-04"}
        for display in ("native","base_flow"):
            r=self.query("compare_periods",{**day2,"metric":"net","display":display})
            self.assertEqual(self.one(r,"change.net")["value"],"110.00")
            self.assertIsNone(self.one(r,"percent_change.net")["value"])
            self.assertIn("NONPOSITIVE_DENOMINATOR",self.one(r,"percent_change.net")["reason_codes"])
            r=self.query("compare_periods",{**day3,"metric":"net","display":display})
            self.assertEqual([self.one(r,k)["value"] for k in ("previous.net","current.net","change.net","percent_change.net")],
                             ["100.00","200.00","100.00","100.00"])
        self.assertFalse(any(c["rule"]=="COMPARABLE_CHANGE" for c in attention(self.owner,self.org.pk,day2)["items"]))
        card,=[c for c in attention(self.owner,self.org.pk,day3)["items"] if c["rule"]=="COMPARABLE_CHANGE"]
        self.assertEqual((card["value"],card["observed_percent"],card["version"]),("100.00","100.00","assistant-attention-v1"))
        self.assertEqual((card["threshold"]["absolute_base_major"],card["threshold"]["relative_percent"]),("100","25"))
        self.assertEqual((card["comparison"]["previous"]["value"],card["comparison"]["current"]["value"]),("100.00","200.00"))

    def test_rule_proof_is_flagged_after_match_changed_without_preview_or_decision(self):
        cat=TransactionCategory.objects.create(organization=self.org,kind="operating_expense",name="Office")
        m=self.create_tx("-7",description="Pens")
        rule=rules.create_rule(self.editor,self.org.pk,{"name":"Writing supply","priority":1,"field":"description",
            "operator":"contains","literal":"pens","sign":"negative","currency":"USD","category_id":str(cat.pk),
            "reason":"Synthetic policy"},str(uuid4()),uuid4())
        sid=rules.preview(self.editor,self.org.pk,{"transaction_id":m["id"]},'"'+str(m["revision"])+'"',str(uuid4()),uuid4())["id"]
        c=self.query("rule_suggestion",{"suggestion_id":sid})
        old=self.one(c,"rule.applicability")
        self.assertEqual(old["value"],"current_proof")
        rules.update_rule(self.editor,self.org.pk,rule["id"],{"literal":"printer","reason":"Synthetic edit"},'"1"',str(uuid4()),uuid4())
        c=self.query("rule_suggestion",{"suggestion_id":sid})
        self.assertEqual(self.one(c,"rule.applicability")["value"],"stale_saved_proof")
        self.assertIn("RULE_EVIDENCE_CHANGED",c["reason_codes"])
        with self.assertRaises(SourceStale):
            validate_source(self.owner,self.org.pk,old["reference"])
        self.assertEqual((ClassificationSuggestion.objects.count(),SuggestionOutcome.objects.count()),(1,0))

    def test_nonmatching_coverage_is_not_legal_risk_or_financial_advice(self):
        self.create_tx("5")
        self.pin(self.a,"1005.00")
        r=self.query("reconciliation")
        self.assertEqual(self.one(r,"variance")["value"],"0.00")
        self.assertIn("SOURCE_GAP",r["reason_codes"])
        self.assertNotEqual(r["status"],"complete")
        cards=attention(self.owner,self.org.pk,APRIL)["items"]
        self.assertTrue(any(c["rule"]=="SOURCE_GAP" for c in cards))
        self.assertFalse(any(c["rule"]=="SIGNED_VARIANCE" for c in cards))


class AssistantBankReviewRegression(TransactionTestCase):
    def test_aggregate_uses_real_current_inbox_state_without_source_or_financial_mutation(self):
        # Run the existing synthetic Stage 07 fixture, not a mock of source
        # disposition; the nested object supplies fixture helpers only.
        from tests.test_banking_finance import BankMoney
        from django.test import Client
        helper = BankMoney(methodName="runTest")
        helper.client = Client()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        a = helper.change("approved",raw="19.00")
        b = helper.change("excluded",raw="20.00")
        c = helper.change("pending",raw="21.00",pending=True)
        d = helper.change("eligible",raw="22.00")
        e = helper.change("eligible-again",raw="23.00")
        self.assertEqual(helper.seal(a,b,c,d,e,e),5)
        self.assertEqual(helper.seal(a,b,c,d,e),0)
        helper.move(a); helper.move(b,action="exclude")
        before = helper.balance()["amount"]
        result = build_catalog(helper.viewer,helper.org.pk,"banking_status",{})
        def values(c):
            return {f["metric"]:f["value"] for f in c["facts"]}
        all_values = values(result)
        self.assertIsNone(result["scope"]["from"])
        self.assertEqual(result["scope"]["period_basis"],"all_recorded_as_known_at")
        self.assertEqual(all_values["bank.approved_original_postings"],"1")
        self.assertEqual(all_values["bank.sources.identities"],"5")
        self.assertEqual({k:v for k,v in all_values.items() if k.startswith("bank.inbox.")},
                         {"bank.inbox.posted":"1","bank.inbox.excluded":"1","bank.inbox.pending":"1","bank.inbox.eligible":"2"})
        self.assertEqual(helper.balance()["amount"],before)
        self.assertEqual(before,"1019.00")
        self.assertNotIn("Synthetic receipt",json.dumps(result))
        self.assertNotIn("external_transaction_id",json.dumps(result))
        old = next(f["reference"] for f in result["facts"] if f["metric"] == "bank.connections")
        helper.move(d,action="exclude")
        with self.assertRaises(SourceStale):
            validate_source(helper.viewer,helper.org.pk,old)
        self.assertEqual(helper.balance()["amount"],before)

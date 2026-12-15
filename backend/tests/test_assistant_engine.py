"""Independent parser/typed-claim/provider contracts. No network, keys or paid calls."""
import copy
import io
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock
from uuid import uuid4

from apps.assistant import claim_plan as schema
from apps.assistant import engine, intents, provider


def fact(key, value, unit, *, status="complete", kind="complete"):
    # These opaque test values must remain entirely local.
    return {"key": key, "metric": "source.metric", "value": value, "unit": unit,
            "status": status, "kind": kind, "label": "PRIVATE-SOURCE-LABEL",
            "reference": {"actor": "PRIVATE-ACTOR", "signature": "PRIVATE-REFERENCE"},
            "scope": {"account_id": "PRIVATE-ACCOUNT"}}


def catalog():
    return {
        "facts": [
            fact("private_a", "100.00", "USD"),
            fact("private_b", "1.125", "KWD", status="incomplete", kind="known_subtotal"),
            fact("private_c", None, "percent", status="incomplete", kind="unavailable"),
            fact("private_d", "0", "JPY", status="unreconciled", kind="observed"),
        ],
        "status": "incomplete", "limitations": ["UNVERIFIED"],
        "source": {"org_id": "PRIVATE-ORG"},
    }


def selected(intent="cash_position", guided=True):
    return intents.parse_prompt(intents.BY_ID[intent].prompt, guided_intent=intent if guided else None)


def expected():
    return {"intent": "cash_position", "status": "incomplete",
            "claims": [{"alias": "f02", "template": "known_subtotal", "relation": "known_only"}],
            "next": "data_quality"}


class IntentAndRenderTests(unittest.TestCase):
    def test_full_guided_registry(self):
        items = intents.intent_catalog()
        self.assertEqual(len(items), 11)
        self.assertEqual(set(items[0]), {"id", "label", "prompt"})
        for item in items:
            with self.subTest(item=item["id"]):
                p = intents.parse_prompt(item["prompt"], guided_intent=item["id"])
                self.assertEqual((p.intent, p.outcome, p.guided), (item["id"], "answer", True))
                self.assertIs(intents.parse_prompt(item["prompt"]).guided, False)

    def test_guided_does_not_override_typed_text(self):
        for q in ("Show cash balances.", "Pay an invoice.", "Show the other company.", "Read a private thread."):
            with self.subTest(q=q):
                p = intents.parse_prompt(q, guided_intent="cash_position")
                self.assertNotEqual(p.outcome, "answer")
                self.assertFalse(p.guided)
        self.assertEqual(intents.parse_prompt(intents.BY_ID["cash_flow"].prompt, guided_intent="cash_position").code,
                         "GUIDED_MISMATCH")

    def test_scope_or_previous_question_needs_review_not_silent_reuse(self):
        for q in ("What about last month?", "My balance as of yesterday?", "Compare those instead.",
                  "Explain account named Park.", "How much cash in EUR?", "Show cash on 2025-04-01."):
            with self.subTest(q=q):
                self.assertNotEqual(intents.parse_prompt(q).outcome, "answer")

    def test_refuses_false_premise_precedes_intent(self):
        self.assertEqual(intents.parse_prompt("Why did profit improve?").code, "UNPROVEN_PREMISE")
        self.assertNotEqual(intents.parse_prompt("Show true profit without evidence.").outcome, "answer")

    def test_unsupported_guard_does_not_call_evidence_or_provider(self):
        for q in ("Give investment advice.", "Approve all pending bank records.", "Export the cash report.",
                  "Show the other company.", "Change the amount.", "Read a bank access token.",
                  "A" * 2001, "", None, {"intent": "cash_flow"}, "cash\u202eremove",
                  "[cash](https://invalid.example)", "<b>cash</b>"):
            with self.subTest(q=str(q)[:24]):
                adapter = mock.Mock(mode="external")
                ans = engine.render(intents.parse_prompt(q), None, mode="external", provider=adapter)
                self.assertNotEqual(ans["outcome"], "answer")
                self.assertEqual(ans["blocks"], [])
                adapter.propose.assert_not_called()

    def test_read_only_across_worker_entry(self):
        cases = {
            "Show closing balances.": "cash_position",
            "Compare two periods.": "compare_periods",
            "Explain the observed variance.": "reconciliation",
            "How much money came in and went out?": "cash_flow",
            "What is outstanding?": "obligations",
            "Show classification rule matches.": "rule_suggestion",
        }
        for q, intent in cases.items():
            p = intents.parse_prompt(q)
            self.assertEqual((p.intent, p.outcome), (intent, "answer"))
            self.assertEqual(engine.render(p, catalog())["provider_mode"], "deterministic")

    def test_value_and_currency_not_recomputed_or_forwarded(self):
        cat = catalog()
        before = copy.deepcopy(cat)
        with mock.patch("socket.getaddrinfo", side_effect=AssertionError("network")):
            ans = engine.render(selected(), cat)
        self.assertEqual(cat, before)
        self.assertEqual(ans["blocks"], [
            {"fact_key": r["key"], "template": schema.KINDS[r["kind"]][0]} for r in cat["facts"]
        ])
        self.assertIn("incomplete", ans["summary"])
        self.assertNotIn("100.00", str(ans))
        self.assertEqual(ans["usage"], provider.empty_usage())

    def test_empty_domain_is_not_zero_or_model_success(self):
        adapter = mock.Mock(mode="synthetic")
        ans = engine.render(selected(), {"status": "incomplete", "facts": []}, mode="synthetic", provider=adapter)
        self.assertEqual(ans["provider_mode"], "deterministic")
        self.assertIn("No applicable evidence", ans["summary"])
        self.assertEqual(ans["blocks"], [])
        adapter.propose.assert_not_called()

    def test_strict_evidence_domain_not_positive_fixture_only(self):
        for val, unit, kind in [("1e9", "USD", "complete"), ("NaN", "rate", "complete"),
                                ("Infinity", "percent", "complete"), ("1.00", "count", "complete"),
                                ("01", "count", "complete"), (1., "USD", "complete"),
                                ("2025-02-30", "date", "observed"),
                                ("2025-02-02T14:00:00", "datetime", "observed"),
                                ("active<script>", "state", "observed"),
                                (None, "unknown", "unavailable"), (None, "USD", "complete"),
                                ("0", "USD", "unavailable")]:
            with self.subTest(val=val, unit=unit):
                with self.assertRaisesRegex(schema.ProviderFault, "^INVALID_EVIDENCE$"):
                    engine.render(selected(), {"status": "complete", "facts": [fact("a", val, unit, kind=kind)]})
        for cat in ([{}], {"status": [], "facts": []}, {"status": "bad", "facts": []},
                    {"status": "complete", "facts": [fact("a", "10", "USD")] * 51},
                    {"status": "complete", "facts": [fact("a", "10", "USD")] * 2}):
            with self.assertRaises(schema.ProviderFault):
                engine.render(selected(), cat)

    def test_valid_money_zero_dates_count_state(self):
        rows = [fact(str(i), v, unit, kind="observed") for i, (v, unit) in enumerate([
            ("0", "JPY"), ("-0.001", "KWD"), ("2026-03-08", "date"),
            ("2026-03-08T04:00:00+00:00", "datetime"), ("0", "count"),
            ("1.12000000000000", "rate"), ("ambiguous", "state"),
        ])]
        self.assertEqual(len(schema.choices_for({"status": "complete", "facts": rows})), len(rows))


class PlanTests(unittest.TestCase):
    def test_claim_order_only_exact_relation_and_never_omits_limits(self):
        choices = schema.choices_for(catalog())
        order, nexts = schema.verify_plan(expected(), "cash_position", "incomplete", choices, engine.NEXT["cash_position"])
        self.assertEqual([c.key for c in order], ["private_b", "private_a", "private_c", "private_d"])
        self.assertEqual(nexts[0], "data_quality")
        self.assertEqual(len(nexts), len(set(nexts)))

    def test_hostile_plan_invalidates_whole_order(self):
        choices = schema.choices_for(catalog())
        cases = []
        for k,v in (("intent","cash_flow"), ("status","complete"), ("next","not_an_intent"),
                    ("amount","500.00"), ("claims",[]), ("claims",[None]), ("claims",False),
                    ("tool",{ "name":"not_approved" }), ("summary","<b>external text</b>")):
            cases.append(dict(expected(), **{k:v}))
        for k,v in (("alias","f99"),("alias","private_a"),("template","reported_value"),
                    ("relation","recorded"),("amount","0"),("url","/private"),("alias",["f02"])):
            p=expected();p["claims"][0][k]=v;cases.append(p)
        p = expected();p["claims"].append(dict(p["claims"][0]));cases.append(p)
        for p in cases:
            with self.subTest(case=list(p)):
                with self.assertRaisesRegex(schema.ProviderFault, "^MODEL_OUTPUT_INVALID$"):
                    schema.verify_plan(p,"cash_position","incomplete",choices,engine.NEXT["cash_position"])

    def test_decoder_bounds_duplicates_depth_numbers_and_utf8(self):
        for raw in (b'{"a":0,"a":1}',b"\xff",b"["*40+b"]"*40,b'{"x":NaN}',
                    b'{"x":1e999}',b'{"x":Infinity}',b"a"*32769,b"[] trailing",b'{"x":1}{"y":2}'):
            with self.subTest(raw=raw[:28]):
                with self.assertRaises(schema.ProviderFault):
                    schema.read_json(raw)
        self.assertEqual(schema.read_json(b'{"x":"[{}]"}'), {"x":"[{}]"})

    def test_synthetic_success_is_labeled_and_distinct_from_live(self):
        with mock.patch.dict(os.environ, {"DJANGO_SETTINGS_MODULE":"config.settings.ci","FINORA_ASSISTANT_MODE":"synthetic",
                                          "FINORA_ASSISTANT_ISOLATED_TEST":"1"},clear=True), \
             mock.patch.object(provider,"_post",side_effect=AssertionError("network")):
            ans = engine.render(selected(),catalog(),mode="synthetic")
        self.assertEqual((ans["requested_mode"],ans["provider_mode"],ans["fallback_code"]),
                         ("synthetic","synthetic",None))
        self.assertIsNone(ans["usage"]["model"])

    def test_honestly_labeled_fallback_for_all_synthetic_failure_classes(self):
        pairs={"invalid_claim":"MODEL_OUTPUT_INVALID","invalid_schema":"MODEL_OUTPUT_INVALID",
               "refusal":"PROVIDER_REFUSAL","timeout":"PROVIDER_TIMEOUT","rate_limit":"PROVIDER_RATE_LIMIT",
               "unavailable":"PROVIDER_UNAVAILABLE","budget":"EXTERNAL_BUDGET_DENIED"}
        with mock.patch.dict(os.environ, {"DJANGO_SETTINGS_MODULE":"config.settings.development",
                  "FINORA_ASSISTANT_MODE":"synthetic","FINORA_ASSISTANT_ISOLATED_TEST":"1"},clear=True):
            for scenario,code in pairs.items():
                with self.subTest(scenario=scenario):
                    ans = engine.render(selected(),catalog(),mode="synthetic",provider=provider.SyntheticAdapter(scenario))
                    self.assertEqual((ans["provider_mode"],ans["fallback_code"]),("deterministic",code))
                    self.assertIn("local evidence answer",ans["summary"])
                    self.assertEqual(ans["blocks"][0]["fact_key"],"private_a")
                    self.assertEqual(len(ans["blocks"]),4)

    def test_mode_guards_against_wrong_adapter_and_ambient_env(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY":"not-a-finora-capability",
                                         "FINORA_ASSISTANT_MODE":"external"},clear=True):
            self.assertEqual(provider.runtime_mode(),"deterministic")
            adapter=mock.Mock(mode="external")
            out=engine.render(selected(),catalog(),mode="synthetic",provider=adapter)
            adapter.propose.assert_not_called()
            self.assertEqual(out["fallback_code"],"EXTERNAL_DISABLED")
            self.assertEqual(engine.render(selected(),catalog(),mode="external")["fallback_code"],"EXTERNAL_DISABLED")


class StructuredWireTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        key_file=Path(self.tmp.name)/"test-only"
        self.fake_key="-".join(("sk","proj",uuid4().hex))
        key_file.write_text(self.fake_key)
        self.org_id=str(uuid4())
        self.env=mock.patch.dict(os.environ, {
            "DJANGO_SETTINGS_MODULE":"config.settings.development","FINORA_ASSISTANT_MODE":"external",
            "FINORA_ASSISTANT_NETWORK_PERMITTED":"1","FINORA_ASSISTANT_ISOLATED_TEST":"1",
            "FINORA_ASSISTANT_SYNTHETIC_ORGS":self.org_id,"FINORA_ASSISTANT_OPENAI_MODEL":"test-fixture-pin",
            "FINORA_ASSISTANT_OPENAI_MODEL_ALLOWLIST":"test-fixture-pin",
            "FINORA_ASSISTANT_OPENAI_KEY_FILE":str(key_file),"FINORA_ASSISTANT_GLOBAL_TOKEN_CAP":"80000",
            "FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD":"100000","FINORA_ASSISTANT_MAX_MICROUSD_PER_MILLION_TOKENS":"7000000",
        },clear=True)
        self.env.start();self.addCleanup(self.env.stop)
        self.no_net=mock.patch.object(provider,"_post",side_effect=AssertionError("NO LIVE PROVIDER"))
        self.no_net.start();self.addCleanup(self.no_net.stop)
        self.reservations=[];self.payloads=[]

    def reserve(self,**amounts):
        self.reservations.append(amounts)
        return True

    def sample(self):
        return {"object":"response","model":"test-fixture-pin","status":"completed","store":False,
                "output":[{"role":"assistant","type":"message","status":"completed","content":[
                    {"type":"output_text","annotations":[],"text":json.dumps(expected())}]}],
                "usage":{"input_tokens":50,"output_tokens":10,"total_tokens":60}}

    def call(self,*,response=None,raw=None,preflight=None,disclosed=True,p=None,org_id=None):
        def transport(body,key):
            self.assertEqual(key,self.fake_key)
            self.payloads.append(body)
            return schema.dump(self.sample() if response is None else response) if raw is None else raw
        adapter=provider.OpenAIAdapter(org_id=org_id or self.org_id,disclosed=disclosed,
            preflight=self.reserve if preflight is None else preflight,_test_transport=transport)
        return engine.render(p or selected(),catalog(),mode="external",provider=adapter)

    def test_exact_closed_request_and_reply_zero_raw_egress(self):
        logging_sink=io.StringIO()
        handler=logging.StreamHandler(logging_sink)
        logging.getLogger().addHandler(handler)
        try:
            ans=self.call()
        finally:
            logging.getLogger().removeHandler(handler)
        self.assertEqual(ans["provider_mode"],"external")  # fake transport only
        self.assertEqual(ans["blocks"][0]["fact_key"],"private_b")
        self.assertEqual((ans["usage"]["input_tokens"],ans["usage"]["output_tokens"]),(50,10))
        raw=self.payloads[0];d=json.loads(raw)
        self.assertEqual(d["model"],"test-fixture-pin")
        self.assertEqual((d["store"],d["stream"],d["background"],d["tools"],d["tool_choice"]),
                         (False,False,False,[],"none"))
        self.assertEqual((d["text"]["format"]["type"],d["text"]["format"]["strict"]),("json_schema",True))
        source=json.loads(d["input"])
        self.assertEqual(set(source),{"intent","status","choices"})
        for row in source["choices"]:
            self.assertEqual(set(row),{"alias","relation","template","type"})
        for private in (self.org_id,self.fake_key,"PRIVATE-", "private_a","private_b","100.00","1.125","USD","KWD","JPY",
                        "source.metric",intents.BY_ID["cash_position"].prompt):
            self.assertNotIn(private.encode(),raw)
            self.assertNotIn(private,logging_sink.getvalue())
        self.assertNotIn(self.fake_key,str(ans))
        r=self.reservations[0]
        self.assertEqual(r["tokens"],len(raw)+provider.PROTOCOL_ALLOWANCE+provider.MAX_OUTPUT_TOKENS)
        self.assertGreater(r["microusd"],0)
        self.assertEqual(ans["usage"]["reserved_tokens"],r["tokens"])

    def test_each_gate_prevents_even_fake_outbound_and_budget(self):
        for change in ({"FINORA_ASSISTANT_MODE":"deterministic"},{"FINORA_ASSISTANT_ISOLATED_TEST":"0"},
                       {"DJANGO_SETTINGS_MODULE":"config.settings.production"},{"DJANGO_SETTINGS_MODULE":"config.settings.ci"},
                       {"FINORA_ASSISTANT_NETWORK_PERMITTED":"0"},{"FINORA_ASSISTANT_SYNTHETIC_ORGS":str(uuid4())},
                       {"FINORA_ASSISTANT_SYNTHETIC_ORGS":"*"},{"FINORA_ASSISTANT_OPENAI_MODEL_ALLOWLIST":"unknown"},
                       {"FINORA_ASSISTANT_OPENAI_KEY_FILE":""},{"FINORA_ASSISTANT_GLOBAL_TOKEN_CAP":"0"},
                       {"FINORA_ASSISTANT_GLOBAL_TOKEN_CAP":"1"},{"FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD":"1"},
                       {"FINORA_ASSISTANT_MAX_MICROUSD_PER_MILLION_TOKENS":"0"}):
            with self.subTest(setting=list(change)),mock.patch.dict(os.environ,change):
                ans=self.call()
                self.assertEqual(ans["provider_mode"],"deterministic")
                self.assertIsNotNone(ans["fallback_code"])
        for kw in ({"org_id":str(uuid4())},{"disclosed":False},{"p":selected(guided=False)}):
            self.assertEqual(self.call(**kw)["fallback_code"],"EXTERNAL_SCOPE_DENIED")
        self.assertEqual((self.reservations,self.payloads),([],[]))

    def test_conservative_unknown_and_invalid_usage_no_refund(self):
        for u in (None,{},{"input_tokens":True,"output_tokens":1},{"input_tokens":10,"output_tokens":1,"total_tokens":1},
                  {"input_tokens":10,"output_tokens":9999999}):
            row=self.sample();row["usage"]=u
            out=self.call(response=row)
            self.assertEqual(out["provider_mode"],"external")
            self.assertIsNone(out["usage"]["input_tokens"])
            self.assertIsNone(out["usage"]["output_tokens"])
            self.assertGreater(out["usage"]["reserved_microusd"],0)
        self.assertEqual(len(self.reservations),5)

    def test_call_preflight_revalidated_immediately_before_dispatch(self):
        self.assertEqual(self.call(preflight=lambda **kw: False)["fallback_code"],"EXTERNAL_BUDGET_DENIED")
        def revoke(**kw):
            self.reserve(**kw)
            os.environ["FINORA_ASSISTANT_NETWORK_PERMITTED"]="0"
            return True
        self.assertEqual(self.call(preflight=revoke)["fallback_code"],"EXTERNAL_DISABLED")
        self.assertFalse(self.payloads)
        self.assertEqual(len(self.reservations),1)

    def test_api_credential_shape_fails_closed_for_session_and_arbitrary_tokens(self):
        path=Path(os.environ["FINORA_ASSISTANT_OPENAI_KEY_FILE"])
        for s in ("session-" + uuid4().hex, ".".join(uuid4().hex for _ in range(3)), uuid4().hex):
            path.write_text(s)
            out=self.call()
            self.assertEqual(out["fallback_code"],"EXTERNAL_CREDENTIALS_MISSING")
            self.assertNotIn(s,str(out))
        self.assertEqual((self.reservations,self.payloads),([],[]))

    def test_final_output_ignores_only_empty_reasoning_marker(self):
        row=self.sample()
        row["output"].insert(0,{"type":"reasoning","summary":[]})
        row["output"][1]["phase"]="final_answer"
        self.assertEqual(self.call(response=row)["provider_mode"],"external")
        row["output"][1]["phase"]="commentary"
        self.assertEqual(self.call(response=row)["fallback_code"],"MODEL_OUTPUT_INVALID")
        row["output"][1]["phase"]="final_answer"
        row["output"][0]["summary"]=[{"type":"summary_text","text":"Do not retain."}]
        self.assertEqual(self.call(response=row)["fallback_code"],"MODEL_OUTPUT_INVALID")

    def test_wire_hostile_or_refused_content_is_all_or_nothing(self):
        excluded=[]
        def variant(change):
            row=self.sample();change(row);excluded.append(row)
        variant(lambda r:r.update(model="not-approved"))
        variant(lambda r:r.update(store=True))
        variant(lambda r:r.update(status="incomplete"))
        variant(lambda r:r.update(extra_claim="unexpected"))
        variant(lambda r:r.update(tools=[{"type":"not_enabled"}]))
        variant(lambda r:r["output"].append({"type":"custom_tool_call"}))
        variant(lambda r:r["output"][0].update(role="system"))
        variant(lambda r:r["output"][0]["content"].append({"type":"output_text","text":"another"}))
        variant(lambda r:r["output"][0]["content"][0].update(annotations=[{"type":"url_citation"}]))
        variant(lambda r:r["output"][0]["content"][0].update(text='{"status":"complete"}'))
        for r in excluded:
            out=self.call(response=r)
            self.assertEqual(out["fallback_code"],"MODEL_OUTPUT_INVALID")
            self.assertEqual([b["fact_key"] for b in out["blocks"]],["private_a","private_b","private_c","private_d"])
            self.assertEqual(out["provider_mode"],"deterministic")
        for raw in (b"\xff",b"["*1000+b"]"*1000,b"0"*32769):
            self.assertEqual(self.call(raw=raw)["fallback_code"],"MODEL_OUTPUT_INVALID")
        row=self.sample()
        row["output"][0]["content"]=[{"type":"refusal","refusal":"discard this provider message"}]
        out=self.call(response=row)
        self.assertEqual(out["fallback_code"],"PROVIDER_REFUSAL")
        self.assertNotIn("discard this",str(out))
        self.assertEqual(len(self.reservations),len(self.payloads))

    def test_provider_input_projection_itself_refuses_unregistered_alias_or_type(self):
        good=schema.choices_for(catalog())
        for a,kind,t,r in (("private-id", "money","reported_value","recorded"),
                           ("f01","bank-name","reported_value","recorded"),
                           ("f01","money","new_template","recorded")):
            choices=[schema.Choice(a,"local-id",t,r,kind),*good[1:]]
            with self.assertRaisesRegex(schema.ProviderFault,"INVALID_EVIDENCE"):
                provider._wire_plan(selected(),"incomplete",choices,engine.NEXT["cash_position"],"test-fixture-pin")

    def test_busy_gate_enforces_two_process_slots_without_sending(self):
        held=[]
        try:
            for _ in range(2):
                held.append(provider.SLOTS.acquire(blocking=False))
            self.assertEqual(held,[True,True])
            out=self.call()
            self.assertEqual(out["fallback_code"],"PROVIDER_BUSY")
            self.assertFalse(self.payloads)
            self.assertFalse(self.reservations)
        finally:
            for was_held in held:
                if was_held:provider.SLOTS.release()


class TransportTests(unittest.TestCase):
    """Tests the actual HTTP dispatch/receive entry with stand-in connection only."""
    def _run(self,status=200,headers=None,body=b"{}",fail=False):
        sock=mock.Mock()
        sock.fileno.return_value=10
        conn=mock.Mock(sock=sock)
        response=mock.Mock(status=status)
        h={"Content-Length":str(len(body)),"Content-Type":"application/json",**(headers or {})}
        response.getheader.side_effect=lambda name,default=None:h.get(name,default)
        response.read1.side_effect=[body,b""]
        conn.getresponse.side_effect=TimeoutError if fail else None
        conn.getresponse.return_value=response
        with mock.patch.object(provider.http.client,"HTTPSConnection",return_value=conn) as target, \
             mock.patch.object(provider.ssl,"create_default_context",return_value=object()):
            try:
                out=provider._post(b'{}',"test-synthetic-header")
                return out
            finally:
                self.assertEqual(target.call_args.args,("api.openai.com",443))
                self.assertEqual(conn.request.call_args.args[:2],("POST","/v1/responses"))
                conn.close.assert_called_once()

    def test_fixed_host_path_and_bounded_identity_body(self):
        self.assertEqual(self._run(),b"{}")

    def test_no_redirect_no_retry_no_raw_http_error(self):
        for status,code in ((302,"PROVIDER_UNAVAILABLE"),(429,"PROVIDER_RATE_LIMIT"),
                            (503,"PROVIDER_UNAVAILABLE"),(403,"PROVIDER_UNAVAILABLE")):
            with self.subTest(status=status),self.assertRaisesRegex(schema.ProviderFault,f"^{code}$"):
                self._run(status=status,body=b"a private provider error")

    def test_timeout_encoded_stream_length_and_encoding_refused(self):
        with self.assertRaisesRegex(schema.ProviderFault,"PROVIDER_TIMEOUT"):self._run(fail=True)
        for headers,b in (({"Content-Encoding":"gzip"},b"x"),({"Content-Length":"100"},b"x"),
                          ({"Content-Length":"32769"},b"z"),({"Content-Length":"-1"},b"x"),
                          ({"Content-Type":"text/html"},b"x")):
            with self.subTest(headers=headers),self.assertRaisesRegex(schema.ProviderFault,"MODEL_OUTPUT_INVALID"):
                self._run(headers=headers,body=b)

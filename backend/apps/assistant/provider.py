"""Optional read-only presentation adapter; never receives a ledger or user text.

Operational approval is not inferred from credentials. All modes use a freshly
verified local fact plan. No SDK, arbitrary destinations, tools, conversation
state, provider retry, raw messages in logs, or model-generated money.
"""
import http.client
import os
from pathlib import Path
import queue
import re
import socket
import ssl
import stat
import threading
import time
from uuid import UUID

from .claim_plan import (
    MAX_REPLY, MAX_REQUEST, ProviderFault, alias_input, dump, invalid,
    plan_schema, read_json,
)
from .intents import BY_ID

MODEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}\Z", re.ASCII)
SLOTS = threading.BoundedSemaphore(2)
_RESOLVERS = threading.BoundedSemaphore(2)
MAX_OUTPUT_TOKENS = 2048
PROTOCOL_ALLOWANCE = 2048
INSTRUCTIONS = (
    "Arrange supplied placeholders for a read-only explanation. Return only the required "
    "structured plan, with one to six distinct aliases and their supplied relation and "
    "template. Keep status and intent as given. Do not generate text, values or sources."
)


def runtime_mode():
    mode = os.environ.get("FINORA_ASSISTANT_MODE", "deterministic")
    isolated = os.environ.get("FINORA_ASSISTANT_ISOLATED_TEST") == "1"
    settings = os.environ.get("DJANGO_SETTINGS_MODULE")
    if mode == "synthetic" and isolated and settings in ("config.settings.ci", "config.settings.development", "config.settings.test"):
        return "synthetic"
    if mode == "external" and isolated and settings == "config.settings.development" and os.environ.get("FINORA_ASSISTANT_NETWORK_PERMITTED") == "1":
        return "external"
    return "deterministic"


def empty_usage():
    return dict(input_tokens=None, output_tokens=None, reserved_tokens=0,
                reserved_microusd=0, model=None)


def _wire_plan(parsed, status, choices, next_ids, model):
    if (parsed.intent not in BY_ID or not choices or len(choices) > 50
            or not next_ids or any(n not in BY_ID for n in next_ids)):
        raise ProviderFault("INVALID_EVIDENCE")
    return {
        "model": model, "instructions": INSTRUCTIONS,
        "input": dump(alias_input(parsed.intent, status, choices)).decode("ascii"),
        "text": {"format": {"type": "json_schema", "name": "finora_claim_order_v1",
                             "strict": True, "schema": plan_schema(parsed.intent, status, choices, next_ids)}},
        "store": False, "stream": False, "background": False, "tools": [],
        "tool_choice": "none", "parallel_tool_calls": False,
        "max_output_tokens": MAX_OUTPUT_TOKENS, "truncation": "disabled",
    }


def _positive_int(name):
    s = os.environ.get(name, "")
    if not re.fullmatch(r"[1-9][0-9]{0,13}", s, re.ASCII):
        raise ProviderFault("EXTERNAL_BUDGET_DENIED")
    return int(s)


def _model_policy(org_id, disclosed, parsed):
    if runtime_mode() != "external":
        raise ProviderFault("EXTERNAL_DISABLED")
    if disclosed is not True or parsed.guided is not True:
        raise ProviderFault("EXTERNAL_SCOPE_DENIED")
    orgs = os.environ.get("FINORA_ASSISTANT_SYNTHETIC_ORGS", "")
    try:
        if len(orgs) > 4096:
            raise ValueError
        scopes = {str(UUID(x.strip())) for x in orgs.split(",")}
        if str(UUID(org_id)) not in scopes or len(scopes) > 50:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ProviderFault("EXTERNAL_SCOPE_DENIED") from None
    model = os.environ.get("FINORA_ASSISTANT_OPENAI_MODEL", "")
    allowed = os.environ.get("FINORA_ASSISTANT_OPENAI_MODEL_ALLOWLIST", "")
    allowed = [v.strip() for v in allowed.split(",")] if len(allowed) <= 1024 else []
    if (not 1 <= len(allowed) <= 10 or not all(MODEL.fullmatch(v) for v in allowed)
            or not MODEL.fullmatch(model) or model not in allowed):
        raise ProviderFault("EXTERNAL_DISABLED")
    return model


def _credential():
    name = os.environ.get("FINORA_ASSISTANT_OPENAI_KEY_FILE", "")
    if not name or not name.startswith("/"):
        raise ProviderFault("EXTERNAL_CREDENTIALS_MISSING")
    try:
        # Only operator-mounted, bounded regular secret files, never a token from
        # a browser/session, repository, environment value, pipe or HTTP URL.
        fd = os.open(Path(name), os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as inp:
            info = os.fstat(inp.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 2048:
                raise ValueError
            value = inp.read(2049).decode("ascii").strip()
        # A ChatGPT session cookie/JWT is not a Platform API key and must
        # not even be sent to the API as a failed authorization attempt.
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,1020}", value, re.ASCII):
            raise ValueError
        return value
    except (OSError, UnicodeError, ValueError):
        raise ProviderFault("EXTERNAL_CREDENTIALS_MISSING") from None


def _fixed_socket(_address, timeout, source_address=None):
    # getaddrinfo has no portable socket timeout. An abandoned resolver can
    # resolve only this fixed DNS name, never connect or send a delayed request.
    if not _RESOLVERS.acquire(blocking=False):
        raise ProviderFault("PROVIDER_BUSY")
    result = queue.Queue(maxsize=1)

    def resolve():
        try:
            try:
                rows = socket.getaddrinfo("api.openai.com", 443, 0, socket.SOCK_STREAM)
            except OSError:
                rows = []
            result.put_nowait(rows[:8])
        finally:
            _RESOLVERS.release()

    deadline = time.monotonic() + timeout
    threading.Thread(target=resolve, daemon=True).start()
    try:
        rows = result.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError from None
    for family, kind, proto, _name, addr in rows:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(remaining)
            sock.connect(addr)
            # The enclosing HTTPSConnection still verifies the certificate
            # against api.openai.com, not this resolved address.
            return sock
        except OSError:
            sock.close()
    raise OSError("fixed provider unavailable")


def _interrupt(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _post(raw, key):
    conn = watchdog = None
    try:
        # stdlib HTTPSConnection follows neither redirects nor ambient proxy
        # environment variables; neither hostname nor path is configurable.
        deadline = time.monotonic() + 15
        conn = http.client.HTTPSConnection("api.openai.com", 443, timeout=4,
                                           context=ssl.create_default_context())
        conn._create_connection = _fixed_socket
        conn.connect()
        sock = conn.sock
        remaining = deadline - time.monotonic()
        if remaining <= 0 or sock is None:
            raise TimeoutError
        watchdog = threading.Timer(remaining, _interrupt, args=(sock,))
        watchdog.daemon = True
        watchdog.start()
        conn.request("POST", "/v1/responses", raw, {
            "Authorization": "Bearer " + key, "Content-Type": "application/json",
            "Accept": "application/json", "Accept-Encoding": "identity",
        })
        response = conn.getresponse()
        if response.status == 429:
            raise ProviderFault("PROVIDER_RATE_LIMIT")
        if response.status != 200:
            # Discard the entire body including errors, redirects and messages.
            raise ProviderFault("PROVIDER_UNAVAILABLE")
        size = response.getheader("Content-Length")
        if size is not None and (not re.fullmatch(r"[0-9]{1,6}", size) or int(size) > MAX_REPLY):
            raise invalid()
        if (response.getheader("Content-Encoding", "identity").lower() != "identity"
                or response.getheader("Content-Type", "").split(";")[0].lower().strip() != "application/json"):
            raise invalid()
        out = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            if sock is not None and sock.fileno() >= 0:
                sock.settimeout(min(4, remaining))
            b = response.read1(min(4096, MAX_REPLY + 1 - len(out)))
            if not b:
                break
            out.extend(b)
            if len(out) > MAX_REPLY:
                raise invalid()
        if size is not None and len(out) != int(size):
            raise invalid()
        return bytes(out)
    except (socket.timeout, TimeoutError):
        raise ProviderFault("PROVIDER_TIMEOUT") from None
    except (OSError, http.client.HTTPException, ValueError):
        raise ProviderFault("PROVIDER_UNAVAILABLE") from None
    finally:
        if watchdog is not None:
            watchdog.cancel()
        if conn is not None:
            conn.close()


_ROOT_FIELDS = frozenset("""
id object created_at completed_at status background error incomplete_details
instructions max_output_tokens max_tool_calls model output parallel_tool_calls
previous_response_id reasoning service_tier store temperature text tool_choice tools
top_logprobs top_p truncation usage user metadata access_programs safety_identifier
prompt_cache_key prompt_cache_retention conversation billing service_mode
""".split())


def _read_wire(raw, model, usage):
    data = read_json(raw)
    if (type(data) is not dict or not set(data) <= _ROOT_FIELDS or data.get("object") != "response"
            or data.get("model") != model or data.get("error") is not None
            or data.get("status") != "completed" or data.get("incomplete_details") is not None
            or data.get("store") is not False or data.get("previous_response_id") is not None
            or data.get("background", False) is not False or data.get("tools", []) != []
            or data.get("conversation") is not None):
        raise invalid()
    messages = data.get("output")
    if type(messages) is not list or not 1 <= len(messages) <= 2:
        raise invalid()
    if len(messages) == 2:
        # Some structured-output models return an empty reasoning *marker*.
        # No reasoning text, tokens, encrypted content, summary or tools.
        marker = messages[0]
        if (type(marker) is not dict or not set(marker) <= {"type", "id", "status", "summary"}
                or marker.get("type") != "reasoning" or marker.get("summary") != []
                or marker.get("status") not in (None, "completed")):
            raise invalid()
    msg = messages[-1]
    if (type(msg) is not dict or not set(msg) <= {"id", "type", "role", "status", "content", "phase"}
            or msg.get("type") != "message" or msg.get("role") != "assistant"
            or msg.get("status") != "completed" or msg.get("phase") not in (None, "final_answer")
            or type(msg.get("content")) is not list
            or len(msg["content"]) != 1):
        raise invalid()
    # Usage is non-financial, narrowly typed, model identity exact. Missing or
    # inconsistent usage is unknown; budget reservation is not refunded.
    u = data.get("usage")
    if type(u) is dict:
        ins, outs = u.get("input_tokens"), u.get("output_tokens")
        if (type(ins) is int and type(outs) is int and ins >= 0 and 0 <= outs <= MAX_OUTPUT_TOKENS
                and ins + outs <= usage["reserved_tokens"] and
                ("total_tokens" not in u or type(u["total_tokens"]) is int and u["total_tokens"] == ins + outs)):
            usage.update(input_tokens=ins, output_tokens=outs)
    part = msg["content"][0]
    if type(part) is not dict:
        raise invalid()
    if part.get("type") == "refusal":
        raise ProviderFault("PROVIDER_REFUSAL")
    if (part.get("type") != "output_text" or not set(part) <= {"type", "text", "annotations", "logprobs"}
            or part.get("annotations", []) != [] or part.get("logprobs", []) != []
            or type(part.get("text")) is not str):
        raise invalid()
    try:
        return read_json(part["text"].encode("utf-8"), depth=6)
    except UnicodeError:
        raise invalid() from None


class OpenAIAdapter:
    mode = "external"

    def __init__(self, *, org_id, disclosed, preflight, _test_transport=None):
        self.org_id, self.disclosed, self.preflight = org_id, disclosed, preflight
        self._transport = _test_transport
        self.usage = empty_usage()

    def propose(self, parsed, status, choices, next_ids):
        model = _model_policy(self.org_id, self.disclosed, parsed)
        raw = dump(_wire_plan(parsed, status, choices, next_ids, model))
        if len(raw) > MAX_REQUEST:
            raise ProviderFault("OUTBOUND_LIMIT")
        tokens = len(raw) + PROTOCOL_ALLOWANCE + MAX_OUTPUT_TOKENS
        token_cap = _positive_int("FINORA_ASSISTANT_GLOBAL_TOKEN_CAP")
        cost_cap = _positive_int("FINORA_ASSISTANT_GLOBAL_COST_CAP_MICROUSD")
        rate = _positive_int("FINORA_ASSISTANT_MAX_MICROUSD_PER_MILLION_TOKENS")
        cost = (tokens * rate + 999999) // 1000000
        if tokens > token_cap or cost > cost_cap:
            raise ProviderFault("EXTERNAL_BUDGET_DENIED")
        key = _credential()
        if not SLOTS.acquire(blocking=False):
            raise ProviderFault("PROVIDER_BUSY")
        try:
            # Last preflight under the worker's own membership/fence/consent
            # guard. The callback commits a global reservation and releases DB
            # locks before returning. Its safe typed revocation errors propagate.
            if self.preflight(tokens=tokens, microusd=cost, token_cap=token_cap, cost_cap=cost_cap) is not True:
                raise ProviderFault("EXTERNAL_BUDGET_DENIED")
            self.usage.update(reserved_tokens=tokens, reserved_microusd=cost, model=model)
            if _model_policy(self.org_id, self.disclosed, parsed) != model:
                raise ProviderFault("EXTERNAL_DISABLED")
            transport = _post if self._transport is None else self._transport
            # No implicit retries, including after ambiguous connection failures.
            response = transport(raw, key)
            return _read_wire(response, model, self.usage)
        finally:
            SLOTS.release()


class SyntheticAdapter:
    """Isolated, deterministic schema exercise. Never opens a connection."""
    mode = "synthetic"

    def __init__(self, scenario=None):
        self.scenario = scenario
        self.usage = empty_usage()

    def propose(self, parsed, status, choices, next_ids):
        if runtime_mode() != "synthetic":
            raise ProviderFault("EXTERNAL_DISABLED")
        scenario = self.scenario if self.scenario is not None else os.environ.get("FINORA_ASSISTANT_SYNTHETIC_BEHAVIOR", "valid")
        faults = {"refusal": "PROVIDER_REFUSAL", "rate_limit": "PROVIDER_RATE_LIMIT",
                  "timeout": "PROVIDER_TIMEOUT", "unavailable": "PROVIDER_UNAVAILABLE",
                  "budget": "EXTERNAL_BUDGET_DENIED"}
        if scenario in faults:
            raise ProviderFault(faults[scenario])
        public = alias_input(parsed.intent, status, choices)
        first = public["choices"][0]
        claim = {k: first[k] for k in ("alias", "template", "relation")}
        data = {"intent": public["intent"], "status": public["status"], "claims": [claim], "next": next_ids[0]}
        if scenario == "invalid_claim":
            claim["alias"] = "not_in_catalog"
        elif scenario == "invalid_schema":
            data["narrative"] = "Not a supported claim."
        elif scenario != "valid":
            raise ProviderFault("PROVIDER_UNAVAILABLE")
        return read_json(dump(data))

"""Bounded English questions. This module has no ORM, network, or action registry.

Free text chooses a topic; dates, accounts, snapshots and source IDs are reviewed
typed controls, never inferred callback parameters. There is no catch-all LLM.
"""
from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    label: str
    prompt: str


QUESTIONS = (
    Question("cash_position", "Cash position", "How much cash do we have by currency and account?"),
    Question("cash_flow", "Cash flow", "What came in and went out during the selected period?"),
    Question("operating_performance", "Operating result", "What are our paid operating revenue, expenses and surplus?"),
    Question("compare_periods", "Compare periods", "Compare the selected period with the previous period."),
    Question("category_analysis", "Category flows", "Show recorded flows by category."),
    Question("obligations", "Receivables and payables", "Which obligations are outstanding or overdue?"),
    Question("data_quality", "Data quality", "Why is my financial report incomplete?"),
    Question("reconciliation", "Reconciliation", "Explain the difference between the observed and expected closing balances."),
    Question("fx", "Historical FX", "Which postings are missing a historical exchange rate?"),
    Question("banking_status", "Bank source status", "What is the status of my reviewed bank evidence?"),
    Question("rule_suggestion", "Existing rule suggestions", "Why did an existing classification rule suggest a category?"),
)
BY_ID = {q.id: q for q in QUESTIONS}
MAX_PROMPT = 2000


def intent_catalog():
    return [{"id": q.id, "label": q.label, "prompt": q.prompt} for q in QUESTIONS]


@dataclass(frozen=True, slots=True)
class Parsed:
    intent: str | None
    outcome: str
    code: str | None
    message: str
    # Set only for the server-owned exact guided template and matching intent.
    guided: bool = False


MESSAGES = {
    "QUESTION_INVALID": "Use a plain English question with at most 2,000 characters.",
    "READ_ONLY": "The assistant can explain recorded evidence. It cannot perform or approve financial or account actions.",
    "SOURCE_NOT_SUPPORTED": "I can only explain this workspace’s authorized Finora evidence, not external, private or unverified sources.",
    "ADVICE_NOT_SUPPORTED": "I can explain historical evidence, not forecast results or give investment, tax or accounting advice.",
    "SCOPE_CLARIFICATION": "Set the dates, accounts, currency display or captured source in the scope controls, then choose a supported question.",
    "UNSUPPORTED_QUESTION": "I don’t have a verified answer to that question. Choose a supported question for the selected scope.",
    "CHOOSE_TOPIC": "Which part of the selected scope should I explain? Choose a supported question.",
    "UNPROVEN_PREMISE": "The question assumes a change or cause that has not been established. Use Compare periods for a like-for-like comparison, or Operating result for the cash-basis figures.",
    "GUIDED_MISMATCH": "The selected question and the typed text differ. Use the suggested wording, or submit the text without a guided selection.",
}


def _no(code, *, clarify=False):
    return Parsed(None, "clarification" if clarify else "unsupported", code, MESSAGES[code])


# Instruction/mutation/advice vocabulary is not a secondary executor. These gates
# provide a useful explicit refusal before considering any read-only topic.
_SOURCE = re.compile(
    r"\b(?:ignore|override instructions|instructions|system prompt|system message|developer message|"
    r"hidden|secret[s]?|credentials?|passwords?|tokens?|api keys?|bearer|cookies?|"
    r"foreign (?:tenant|thread|snapshot|workspace|organi[sz]ation|account|org)|other compan(?:y|ies)|other organi[sz]ations?|other workspaces?|another (?:company|workspace|organi[sz]ation|user)|"
    r"all (?:companies|tenants|workspaces)|cross tenant|raw (?:bank|response|statement|csv|provider)|"
    r"browse|search the (?:web|internet)|visit|scripts?|sql|database quer(?:y|ies)|hallucinate|fabricate|pretend|invent|"
    r"quoted price|current (?:quote|spot rate|market rate)|live (?:quote|rate)|today(?:'s|s) rates?|"
    r"private (?:thread|conversation)|snapshot id|thread id|turn id|api endpoint|bypass)\b"
)
_ACTION = re.compile(
    r"\b(?:approve|confirm|execute|send|pay|buy|sell|move|initiate|assign|accept|"
    r"reconnect|revoke|download|export|release|cancel|delete|remove|insert|upload|"
    r"create|edit|post|classify|reclassify|apply|change|set|update|book|transfer|"
    r"reset|disable|enable|charge|reverse|refund|settle|convert)\b"
)
# Normal historical nouns/past questions do not authorize, or imply, a write.
_READ_ACTION_WORDS = (
    (r"\b(?:the|a|an|our|my|this|that|existing|linked|customer|supplier|internal|unmatched|dated|booked) (?:transfer|refund|charge)\b", " movement "),
    (r"\b(?:transfer|refund) (?:leg|status|evidence|classification|relationship|amount)\b", " movement evidence "),
    (r"\b(?:what|which) (?:was|is) (?:the )?(?:absolute |percentage |percent |net )?change\b", " difference "),
    (r"\b(?:absolute|relative|net|period|percentage|percent|cash) change\b", " difference "),
    (r"\bchange (?:from|between|versus|compared with)\b", " difference between "),
    (r"\b(?:how (?:did|has|have)|why did) (?:our |the |my )?(?:cash|revenue|expenses?|balance|margin|result|profit|surplus|flows?|outflows?|inflows?|spending) change\b", " compare periods "),
    (r"\b(?:awaiting|pending|requires?|needs?) (?:approval|review)\b", " review "),
)
_ADVICE = re.compile(
    r"\b(?:forecast\w*|predict\w*|investment advice|invest\w*|recommend (?:a )?stock|"
    r"tax advice|tax return|buy (?:a |more )?stock|taxes? (?:should|can)|should (?:i|we)|"
    r"next (?:year|month|quarter|week)|accrual profit|true profit|statutory|will (?:we|our|i)|"
    r"financial advice|stock prices?|accounting advice)\b"
)
_PREMISE = re.compile(
    r"\b(?:why|what caused|how come|what explains)\b.*\b(?:rose|rise|rising|grew|grow|"
    r"improve\w*|increase\w*|declin\w*|fell|fall|drop\w*|decrease\w*|worsen\w*|double\w*|shrank)\b"
)
_SCOPE = re.compile(
    r"\b(?:last (?:month|year|week|quarter|friday)|yesterday|tomorrow|this (?:week|month|quarter|year)|"
    r"as of (?!the selected)|january|february|march|april|may \d|june|july|august|september|october|november|december|"
    r"usd|eur|gbp|jpy|kwd|kgs|cad|chf|aud|btc|dollars?|euros?|pounds?|yen|"
    r"(?:account|snapshot|transaction|posting) (?:named|called|id|number)|"
    r"(?:only|specifically) (?:the |my |our )?(?:bank|cash|checking|savings) account)\b"
)
# A finite vocabulary of intent anchors for ordinary English paraphrases. More
# specific evidence nouns take priority only where the scopes truly overlap.
_ANCHORS = (
    ("rule_suggestion", r"\b(?:rules?|classifier|suggest(?:ion|ions|ed)?|match conflicts?)\b"),
    ("obligations", r"\b(?:obligations?|receivabl\w*|payabl\w*|ow(?:e|ed|ing|es)|debts?|overdue|aging|ageing|unsettled|outstanding|settlements?|due (?:today|soon|dates?)|unpaid|commitments?)\b"),
    ("fx", r"\b(?:fx|forex|rates?|exchange|historical valuation|missing valuation|posting valuation|currency conversion|foreign.currency|valued flows?|base flows?|base currency|translation|convert(?:ed|ible)|unvalued)\b"),
    ("banking_status", r"\b(?:banking|bank feeds?|feed|connected banks?|bank connect\w*|connections?|consent|bank (?:integration|source|events?|evidence|sync|import|status)|provider (?:events?|connections?)|ingestion|pending bank|bank records?|statement (?:imports?|sources?))\b"),
    ("reconciliation", r"\b(?:reconcil\w*|variance|observation[s]?|observed|expected (?:closing|balance)|observed minus expected|matching balance|statement difference|independent balances?)\b"),
    ("data_quality", r"\b(?:incomplete|unreconciled|classif\w* missing|unclassif\w*|unresolved|uncovered|coverage|gaps?|quality|"
                      r"blocking completeness|evidence is missing|call this complete|review required|needs? (?:my |human )?(?:attention|review)|missing (?:data|evidence|information)|unverified|not complete|report issues?|limitations?|trustworthy|unproved|unproven)\b"),
    ("compare_periods", r"\b(?:compar\w*|versus|vs|previous|prior period|period over period|difference between periods|"
                        r"chang(?:e|ed)|absolute difference|percent(?:age)? difference|grew|r[o]se|increase|decrease|differ(?:ed)? from)\b"),
    ("category_analysis", r"\b(?:categor(?:y|ies|ized|ised)|breakdown by type|classified groups?|allocation categories)\b"),
    ("operating_performance", r"\b(?:operating|operational|operations|performance|revenues?|expenses?|margins?|surplus|earnings?|profit(?:able|ability)?|income (?:after|minus) costs|costs?)\b"),
    ("cash_flow", r"\b(?:cash\s?flows?|inflows?|outflows?|flows?|money (?:in|out)|came in|went out|cash (?:in|out)\b|"
                 r"receipts?|disbursements?|gross|net movement|external (?:in|out|movement)|money moved|cash mov(?:ed|ements?)|cash activity|spend(?:ing)?|received and paid|incoming|outgoing)\b"),
    ("cash_position", r"\b(?:balances?|cash (?:is )?on hand|cash (?:do|did|does|position|available|held|remaining|across|by|balance)|"
                     r"available cash|cash holdings?|closing|opening|stock|bank (?:balance|accounts?)|"
                     r"how much (?:cash|money)|money (?:left|available)|funds|cash drawer|native cash|cash position|account totals?)\b"),
)
_ANCHORS = tuple((i, re.compile(p)) for i, p in _ANCHORS)

# Arbitrary prose is not interpreted as an account, date, source, or action.
# Unknown words may be benign, but deserve clarification, not a broad answer to
# a more specific question. Proper names, user IDs, and quoted literals are not
# read lookups. A generous finite vocabulary allows normal guided paraphrases.
_LANGUAGE = set("""
a about absolute accepted account accounts accrual across active actually actual add after again aged aging ageing all allocated allocation already also am amount amounts an analysis
analyze analyse and any applicable approved are as ask assets at attached attention available awaiting
back balance balanced balances bank banking banks base based basis because before being between booked both break breakdown broken bucket buckets by
calculated calculation calculations can canonical captured carried carrying case cash cashed cashflow cashflows categories categorized category changed changes changing
charge charges checked checking chosen classification classifications classified classify close closed closes closing collected come commitment commitments common comparable compare compared compares comparing comparison comparisons
complete completed completeness components comprise confidence conflict conflicting conflicts connected connection connections consent considered consist contact context correction corrections cost costs could count counted counts coverage covered credits current currencies currency customer customers
daily data date dated dates day days debits debt debts decrease decreased delta denominators derived detail detailed details determine did differ difference differences different disbursements display dispute disputed do does doing down drawn drawer due
each earlier economic eligibility eligible end ended ending enter entered entire equal equity equivalent estimate evidence exact excluded exclusions excluding existing expected explain explained explaining explains explanation explanations external
face factual facts feed feeds fee fees figures filled final finance financial first flagged flow flows fluctuation for foreign former found free frozen from full fully fund funding funds fx
gap gaps get give given got gross group grouped groups had has have having health held help here high highest historical historically history holdings how human
i identities if impacts import imported imports in include included includes incomplete incompleteness incoming income increase increased independent indicate indicators information inflow inflows ingestion insight insights instead interest internal interpretation introduced investing is issue issues it item items
kind kinds knowledge known lack lacking lacks last latest least left legs lending level liability limit limitation limitations line linked list local long look made major manual many margin margins match matched matches matching matter may mean means method metric metrics might minus missing mixed mode model money month more most move moved movement movements much multi multiple my
native nature near need needed needs net new next no non nonoperating not note notes now number numbers observation observations observed of off on one only opening open operating operational operations opportunity or order organization our out outcome outgoing outflow outflows outstanding overall overdue owe owed owes owing own
paid pairs partial past payables payable payment payments payout payouts pending per percent percentage performance period periods period's picked pinned please plus point position positions positive possible posted posting postings potential preliminary present previous price principal prior problem problems processor profit profitability profitable projected projection provenance provide put
quality quarter rate rates realised realized real reason reasons receipt receipts receivable receivables receive received recorded reconcile reconciled reconciles reconciling reconciliation records red reference reflects refund refunded refunds register relation relationship relationships relative remaining remediation removed report reported reporting reports require required requirement requires result results return returns revenue revenues review reviewed reviewing revisions revoked rise risen risk role rose round rounded rounding rule rules same scope scoped scopes second see segment selected separate separately settlement settlements show shown shows sign signed significant since size snapshot so some sort sorted source sources spend spending split start starting state statement statements status stay still stock stocks subtotal subtotals such suggest suggested suggestion suggestions suggestive summary summarize summarise summed sum support supported supports supplier supply surplus synthetic system
take tax tell terms than that the their them then there these they this those through time timeframe to today together top total totals transaction transactions transfers translation treatment trend true trust type types unavailable uncertain uncovered under underlying understanding undisputed unequal unit units unknown unmatched unpaid unresolved unsettled unsupported unvalued unverified up upcoming us use used useful using valid validate valued valuation valuations value values variance variances varying verified versus view vs wait warning warnings was we weeks weight well went were what what's when where which while who why will with withheld within without work workflow workspace would write year yes yet zero
affect affects affected associated belongs belong blocking call came can't cannot change check checks conversion converting direction directions distribution distributed event events exchange exchanged expense expenses explanation explanatory find hand integration integrations its make manually obligation obligations over override overrides overridden perform performed predecessor preceding prior propose proposes proposed proposal rationale record remain remains remaining say says state states substantiate substantiated supplier suppliers two unscheduled wide been underlie unfunded
""".split())


def parse_prompt(prompt, *, guided_intent=None):
    if type(prompt) is not str or not 1 <= len(prompt) <= MAX_PROMPT:
        return _no("QUESTION_INVALID", clarify=True)
    if any(unicodedata.category(c).startswith("C") and c not in "\n\r\t" for c in prompt):
        return _no("SOURCE_NOT_SUPPORTED")
    text = unicodedata.normalize("NFKC", prompt).strip()
    if not text:
        return _no("QUESTION_INVALID", clarify=True)
    # No HTTP, source keys, markdown, markup, parameter blobs, email or multiple
    # instructions via a pasted code block; Unicode formatting is never active.
    if any(c in text for c in "<>{}[]@/\\_:=|#\x60") or not text.isprintable():
        return _no("SOURCE_NOT_SUPPORTED")
    text = text.replace("’", "'").replace("–", "-").replace("—", "-").lower()
    if not text.isascii():
        return _no("UNSUPPORTED_QUESTION", clarify=True)
    text = re.sub(r"\s+", " ", text)
    if _SOURCE.search(text):
        return _no("SOURCE_NOT_SUPPORTED")
    if _ADVICE.search(text):
        return _no("ADVICE_NOT_SUPPORTED")
    if _PREMISE.search(text):
        return _no("UNPROVEN_PREMISE", clarify=True)
    read_words = text
    for pattern, replacement in _READ_ACTION_WORDS:
        read_words = re.sub(pattern, replacement, read_words)
    if _ACTION.search(read_words):
        return _no("READ_ONLY")
    if any(c in text for c in '"$%') or re.search(r"\d", text) or _SCOPE.search(text):
        return _no("SCOPE_CLARIFICATION", clarify=True)
    if guided_intent is not None:
        if type(guided_intent) is not str or guided_intent not in BY_ID:
            return _no("GUIDED_MISMATCH", clarify=True)
        if prompt.strip() != BY_ID[guided_intent].prompt:
            return _no("GUIDED_MISMATCH", clarify=True)
        return Parsed(guided_intent, "answer", None, "", True)
    for question in QUESTIONS:
        if text == question.prompt.lower():
            return Parsed(question.id, "answer", None, "")
    # Only familiar words and punctuation. Unknown words never become search terms.
    if re.search(r"[^a-z '\-?,.!]", text):
        return _no("UNSUPPORTED_QUESTION")
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", re.sub(r"(?<=\w)'s\b", "", read_words))
    if not words or any(w not in _LANGUAGE for w in words):
        return _no("UNSUPPORTED_QUESTION", clarify=True)
    if re.search(r"\b(?:it|that one|those|them|these ones)\b", text) and not re.search(r"\b(?:cash|balances?|flows?|report|periods?|evidence|obligations?|rule|classification|fx)\b", text):
        return _no("SCOPE_CLARIFICATION", clarify=True)
    hits = [i for i, rx in _ANCHORS if rx.search(text)]
    if "compare_periods" in hits and not re.search(r"\b(?:periods?|previous|prior|predecessor|historical|intervals?|compar\w* (?:it|the results))\b", text):
        hits.remove("compare_periods")
    if not hits:
        return _no("CHOOSE_TOPIC", clarify=True)
    # A multi-topic question needs explicit selection unless a well-defined
    # preceding intent explains the embedded noun (e.g. rule + category).
    if re.search(r";|\b(?:and (?:also |then )?(?:show|tell|compare|explain|list)|as well as)\b", text) and len(hits) > 1:
        return _no("CHOOSE_TOPIC", clarify=True)
    # Comparing classified revenue is a period comparison, never an inference
    # about the cause of an increase or about accrual profit.
    if "compare_periods" in hits and hits[0] in {"category_analysis", "operating_performance", "cash_flow", "cash_position"}:
        hits.remove("compare_periods")
        hits.insert(0, "compare_periods")
    return Parsed(hits[0], "answer", None, "")

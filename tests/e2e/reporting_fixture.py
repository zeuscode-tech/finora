"""Small, independent inputs for the real browser; ordinary authenticated actions only."""
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import uuid4

from foundation_support import BASE
from relationship_flows import acct, api, record

DATE = {"from":"2024-04-01","to_exclusive":"2024-05-01"}
Q = urlencode(DATE)


def get(p,org,kind,params=None):
    path="dashboard" if kind=="dashboard" else "reports/"+kind
    return api(p,org,path+"?"+urlencode(DATE if params is None else params,doseq=True))


def seed(p,org):
    bank=acct(p,org,"Northstar operating bank",opening="1000")
    till=acct(p,org,"Northstar cash drawer",kind="cash")
    loan=api(p,org,"loans",{"name":"Synthetic bridge loan","direction":"borrowed","currency":"USD",
        "opening_principal":"0","opening_date":"2024-01-01"})
    revenue=record(p,org,bank,"200","Consulting receipt","operating_revenue")
    cost=record(p,org,bank,"-80","Office supplies","operating_expense")
    borrowed=record(p,org,bank,"300","Loan disbursement")
    outgoing=record(p,org,bank,"-100","Bank to drawer","transfer")
    incoming=record(p,org,till,"100","Drawer from bank","transfer")
    api(p,org,"transfers",{"from_transaction_id":outgoing["id"],"to_transaction_id":incoming["id"]})
    repayment=record(p,org,bank,"-55","Loan repayment")
    def allocate(t,values):
        return api(p,org,"transactions/"+t["id"]+"/classifications",{"expected_revision":1,
            "reason":"Reviewed synthetic allocation","allocations":values},revision=1)["transaction"]
    allocate(borrowed,[{"component_no":1,"kind":"loan_principal","amount":"300","loan_id":loan["id"]}])
    allocate(repayment,[{"component_no":1,"kind":"loan_principal","amount":"-50","loan_id":loan["id"]},
                        {"component_no":2,"kind":"operating_expense","amount":"-5"}])
    for original,value,kind,party in ((revenue,"-20","refund_revenue","customer"),(cost,"10","refund_expense","supplier")):
        ref=record(p,org,bank,value,"Refund adjustment",kind,day="02")
        api(p,org,"refunds",{"original_transaction_id":original["id"],"refund_transaction_id":ref["id"],
             "original_revision":original["current_revision"],"original_component_no":1,
             "amount_original_currency":value.lstrip("-"),"kind":party})
    return bank,till,revenue


def attest(p,org,a,amount):
    scope={"account_id":a["id"],"period_start":DATE["from"],"period_end":DATE["to_exclusive"]}
    fp=api(p,org,"reconciliations/coverage?"+urlencode(scope))["fingerprint"]
    api(p,org,"reconciliations/coverage",scope|{"reason":"All synthetic source days reviewed",
        "source_reference":"Synthetic reviewed April register","source_type":"manual"},revision=fp)
    row=observe(p,org,scope,amount)
    final=api(p,org,"reconciliations/"+row["id"]+"/review",{"reason":"Independent source and balance review."},revision=row["fingerprint"])
    assert final["status"]=="reconciled" and final["reviewed"]
    return final


def observe(p,org,scope,amount,corrects=None):
    preview=api(p,org,"reconciliations/preview?"+urlencode(scope))
    data=scope|{"observed_closing":amount,"reason":"Independent synthetic closing observation",
                "boundary_claim":"before_exclusive_end"}
    if corrects:
        data["corrects_snapshot_id"]=corrects
    return api(p,org,"reconciliations",data,revision=preview["fingerprint"])


def capture(p,org,r):
    return api(p,org,"reports/snapshots",{"type":r["report_type"],"query":r["query"],
        "expected_fingerprint":r["fingerprint"],"expected_data_revision":r["scope"]["data_revision"],"report_token":r["report_token"]})


def commitment(p,org,amount,due=None,who="Synthetic buyer"):
    return api(p,org,"obligations",{"direction":"receivable","counterparty":who,"currency":"USD",
        "total_amount":amount,"issued_on":"2024-01-01",**({"due_on":due} if due else {})})


def allocate(p,org,ob,tx,amount):
    row=api(p,org,"transactions/"+tx["id"])
    return api(p,org,"obligations/"+ob["id"]+"/settlements",{"transaction_id":tx["id"],
        "classification_revision":row["current_revision"],"classification_component_no":1,
        "valuation_revision":row["valuation"]["current"]["revision"],"amount_native":amount,
        "amount_obligation_currency":amount},revision=ob["revision"])


def snapshot_href(org,kind,sid):
    return f"{BASE}/o/{org}/reports/{kind}?"+urlencode({"snapshot":sid})


def as_of():
    return datetime.now(UTC).date()


def scope(a):
    return {"account_id":a["id"],"period_start":DATE["from"],"period_end":DATE["to_exclusive"]}

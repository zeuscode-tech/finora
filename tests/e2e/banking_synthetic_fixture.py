"""Private CI-only setup in the actual API container. Never an HTTP endpoint.

Append deterministic *provider* data to an isolated synthetic provider item, not to
the database ledger/inbox or to a fake response. The real sync must fetch/seal it.
"""
import os
import sys
from uuid import UUID

if os.getenv("FINORA_DISPOSABLE_BANKING_TEST") != "1" or os.getenv("FINORA_BANK_MODE") != "synthetic_test" or os.getenv("FINORA_BANK_ISOLATED_TEST") != "1":
    raise SystemExit("Isolated synthetic-only fixture required")
if sys.flags.optimize:
    raise SystemExit("Assertions required")
import django
django.setup()
from apps.integration.models import ExternalAccount, IntegrationConnection
from apps.integration import lifecycle, sync
from apps.integration.providers import get_provider

org_id,cid=map(UUID,sys.argv[1:3])
action=sys.argv[3]
cx=IntegrationConnection.objects.get(pk=cid,organization_id=org_id,provider_mode="synthetic_test")
assert cx.organization.name.startswith("Synthetic banking"), "Only named E2E workspaces"
if action=="abandon":
    assert len(sys.argv)==5
    lease=sync.claim(org_id,UUID(sys.argv[4]))
    assert lease
    os._exit(73)  # emulate loss after actual SQL claim; no manual status edit or accelerated lease
if len(sys.argv)!=4:
    raise SystemExit("Unexpected arguments")
adapter=get_provider("synthetic_test")
item=lifecycle.item_identity(cx)
accounts={r.currency:lifecycle.external_identity(r) for r in ExternalAccount.objects.filter(
                   organization_id=org_id,connection=cx,supported=True)}
def ev(handle,amount,desc,day="2025-01-15",currency="USD",pending=False,kind="added",related=None):
    return dict(change=kind,account_id=accounts[currency],transaction_id=handle,amount=amount,
                currency=currency,date=day,description=desc,pending=pending,pending_transaction_id=related)
fixtures={
    "pending":[ev("fin07-hold","-19.00","Synthetic unposted hold",pending=True)],
    "overlap":[ev("fin07-match","-25.00","Synthetic possible overlap","2024-04-01"),
               ev("fin07-separate","-25.00","Synthetic separate receipt","2024-04-01")],
    "stale":[ev("fin07-edited","-11.00","Synthetic revision")],
    "modify":[ev("fin07-edited","-14.00","Synthetic revised amount",kind="modified")],
    "protected":[ev("fin07-protected","-200.00","Synthetic protected sale","2024-04-01")],
    "remove":[dict(change="removed",account_id=accounts["USD"],transaction_id="fin07-protected")],
    "replacement":[ev("fin07-replacement","-180.00","Synthetic reviewed replacement","2025-01-16")],
    "foreign":[ev("fin07-foreign-known","-100.00","Synthetic EUR original","2025-01-20","EUR"),
               ev("fin07-foreign","-20.00","Synthetic EUR source with no FX","2025-01-21","EUR")],
}
if action not in fixtures:raise SystemExit("Unknown synthetic fixture")
adapter.append_fixture(item,fixtures[action])

"""Rewrap retained bank envelopes with a purpose-separated mounted keyring; no network, no plaintext output."""
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.organizations.services import locked_org
from apps.integration.common import ctx, mode
from apps.integration.models import (IntegrationConnection, ExternalAccount, ConnectionCredential, CleanupCredential, ConsentAttempt, SyncPage)
from apps.integration.providers import ProviderError, check_mode
from apps.integration.providers.vault import _ring, seal, unseal


def record_context(row,column):
    if isinstance(row,IntegrationConnection):
        if column=="item_envelope":return ctx(row.organization_id,row.provider_mode,row.pk,"item")
        return ctx(row.organization_id,row.provider_mode,row.pk,"cursor",generation=row.generation)
    if isinstance(row,ExternalAccount):
        return ctx(row.organization_id,row.connection.provider_mode,row.pk,"external-account")
    if isinstance(row,ConnectionCredential):
        return ctx(row.organization_id,row.connection.provider_mode,row.connection_id,"credential",generation=row.generation)
    if isinstance(row,CleanupCredential):
        if row.credential_context=="detached":
            return ctx(row.organization_id,row.provider_mode,row.target_id,"credential",generation=row.generation-1)
        return ctx(row.organization_id,row.provider_mode,row.pk,"revoke-only")
    if isinstance(row,ConsentAttempt):
        return ctx(row.organization_id,row.provider_mode,row.pk,"link")
    if isinstance(row,SyncPage):
        return ctx(row.organization_id,row.connection.provider_mode,row.pk,"staged-page",round=row.round_id,generation=row.round.generation)
    raise CommandError("Unknown bank envelope kind.")


class Command(BaseCommand):
    help="Identify envelopes using older wrapping keys. Dry-run by default; isolated installations only."
    def add_arguments(self,p):
        p.add_argument("--apply",action="store_true")
        p.add_argument("--limit",type=int,default=50)
    def handle(self,*args,**opts):
        import json
        n=opts["limit"]
        if not 1<=n<=100:raise CommandError("Use --limit between 1 and 100.")
        try:
            check_mode(mode());active,_,_=_ring()
        except ProviderError:raise CommandError("An isolated installation with a mounted versioned keyring is required.") from None
        candidates=processed=0
        for model,field in ((IntegrationConnection,"item_envelope"),(IntegrationConnection,"cursor_envelope"),
                            (ExternalAccount,"identity_envelope"),(ConnectionCredential,"envelope"),
                            (CleanupCredential,"envelope"),(ConsentAttempt,"link_envelope"),(SyncPage,"envelope")):
            rows=model.objects.filter(**{field+"__isnull":False}).exclude(**{field+"__kid":active})
            candidates+=rows.count()
            if not opts["apply"] or processed>=n:continue
            for pk,org_id in list(rows.order_by("id").values_list("id","organization_id")[:n-processed]):
                with transaction.atomic():
                    locked_org(org_id)
                    row=rows.select_for_update().filter(pk=pk,organization_id=org_id).first()
                    if row is None:continue
                    try:
                        context=record_context(row,field)
                        box=seal(unseal(getattr(row,field),context),context)
                        if box["kid"]!=active:raise CommandError("The active key changed during this pass.")
                    except ProviderError:raise CommandError("Unable to open a retained envelope. Do not retire old wrapping keys.") from None
                    setattr(row,field,box);row.save(update_fields=[field]);processed+=1
        self.stdout.write(json.dumps({"dry_run":not opts["apply"],"candidate_count":candidates,"rewrapped":processed},sort_keys=True))

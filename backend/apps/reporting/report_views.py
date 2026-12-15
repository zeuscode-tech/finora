"""Shared public read boundary. The reporting service owns all financial decisions."""
from uuid import UUID

from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.accounts.views import PrivateView

from .report_token import issue

CHOICES = {
    "display": {"native", "base_flow"},
    "bucket": {"day", "week", "month"},
    "comparison": {"none", "previous"},
}
COMMON = {"from", "to_exclusive", *CHOICES}


def report_parameters(query, report_type):
    allowed = COMMON | ({"as_of"} if report_type == "obligations" else {"account_id"})
    if set(query) - allowed:
        raise ValidationError({"query": "Unsupported report filter."})
    result = {}
    for name in sorted(set(query) - {"account_id"}):
        values = query.getlist(name)
        if len(values) != 1 or not values[0] or len(values[0]) > 32:
            raise ValidationError({name: "Supply exactly one non-empty value."})
        if name in CHOICES and values[0] not in CHOICES[name]:
            raise ValidationError({name: "Unsupported report option."})
        result[name] = values[0]
    if ("from" in result) != ("to_exclusive" in result):
        raise ValidationError({"from": "Supply both period boundaries or neither."})
    if "account_id" in query:
        values = query.getlist("account_id")
        if not 1 <= len(values) <= 50:
            raise ValidationError({"account_id": "Select 1–50 distinct accounts."})
        try:
            ids = [str(UUID(v)) for v in values]
        except ValueError:
            raise ValidationError({"account_id": "Supply canonical UUIDs."}) from None
        if [v.lower() for v in values] != ids or len(ids) != len(set(ids)):
            raise ValidationError({"account_id": "Supply distinct canonical UUIDs."})
        result["account_id"] = sorted(ids)
    return result


class CurrentReport(PrivateView):
    report_type = None

    def get(self, request, org_id):
        from apps.finance.reporting import project

        query = report_parameters(request.query_params, self.report_type)
        result = project(request.user, org_id, self.report_type, query)
        result["query"] = query
        result["report_token"] = issue(request.user, org_id, self.report_type, query, result)
        return Response(result)

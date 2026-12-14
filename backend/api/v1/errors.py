from rest_framework.views import exception_handler

def handler(exc, context):
    response = exception_handler(exc, context)
    if response is not None:
        request = context.get("request")
        source = response.data
        code = str(getattr(exc, "default_code", "error"))
        if isinstance(source, dict):
            details = [{"field": str(field), "code": str(items[0].code if isinstance(items, list) and items and hasattr(items[0], "code") else "invalid")} for field, items in source.items()]
            message = "Validation failed." if code == "invalid" else str(getattr(exc, "detail", "Request failed."))
        else:
            details = []
            message = str(source[0] if isinstance(source, list) and source else source)
        response.data = {"code": code, "message": message, "request_id": str(getattr(request, "request_id", "")), "details": details}
        # Only domain-produced, organization-scoped UUIDs; never echo request data or raw rows.
        from apps.finance.obligation_dependencies import SettlementDependency
        if isinstance(exc, SettlementDependency):
            response.data["blocking_links"] = exc.blocking_links
            response.data["blocking_links_meta"] = exc.blocking_links_meta
            if exc.blocking_links_next:
                response.data["blocking_links_next"] = exc.blocking_links_next
    return response

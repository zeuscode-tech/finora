from rest_framework.views import exception_handler

def handler(exc, context):
    response = exception_handler(exc, context)
    if response is not None:
        request = context.get("request")
        response.data = {"error": {"code": getattr(exc, "default_code", "error"), "detail": response.data, "request_id": getattr(request, "request_id", None)}}
    return response

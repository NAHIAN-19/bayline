"""JSON versions of Django's own 404/500 pages: an API never answers with HTML."""

from django.http import JsonResponse


def not_found(request, exception=None):
    return JsonResponse({"success": False, "message": "No such endpoint.", "error": {"code": "NOT_FOUND"}}, status=404)


def server_error(request):
    return JsonResponse(
        {
            "success": False,
            "message": "Unexpected server error. Quote the request id when reporting it.",
            "error": {"code": "INTERNAL_ERROR", "extra": {"request_id": getattr(request, "request_id", None)}},
        },
        status=500,
    )

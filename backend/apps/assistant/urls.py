from django.urls import path

from . import api

ORG = "organizations/<uuid:org_id>/assistant/"
THREAD = ORG + "threads/<uuid:thread_id>"
TURN = THREAD + "/turns/<uuid:turn_id>"

urlpatterns = [
    path(ORG + "capabilities", api.Capabilities.as_view(), name="assistant-capabilities"),
    path(ORG + "threads", api.Threads.as_view(), name="assistant-threads"),
    path(THREAD, api.Thread.as_view(), name="assistant-thread"),
    path(THREAD + "/turns", api.Turns.as_view(), name="assistant-turns"),
    path(TURN, api.Turn.as_view(), name="assistant-turn"),
    path(TURN + "/cancel", api.Cancel.as_view(), name="assistant-cancel"),
    path(TURN + "/evidence", api.Evidence.as_view(), name="assistant-evidence"),
    path(ORG + "attention", api.Attention.as_view(), name="assistant-attention"),
]

from django.urls import path
from . import connection_api as v

urlpatterns=[
    path("capabilities",v.Capabilities.as_view()),
    path("connections",v.Connections.as_view()),
    path("connections/<uuid:pk>",v.Connection.as_view()),
    path("consent/start",v.Start.as_view()),
    path("consent/complete",v.Complete.as_view()),
    path("consent/<uuid:pk>/cancel",v.Cancel.as_view()),
    path("connections/<uuid:pk>/accounts",v.Accounts.as_view()),
    path("connections/<uuid:pk>/account-mappings",v.Mapping.as_view()),
    path("connections/<uuid:pk>/disconnect",v.Disconnect.as_view()),
    path("connections/<uuid:pk>/sync",v.Sync.as_view()),
    path("connections/<uuid:pk>/sync-jobs",v.Jobs.as_view()),
    path("connections/<uuid:pk>/sync-jobs/<uuid:job_id>",v.Job.as_view()),
]

from django.urls import include, path

from . import review_api
from .connection_api import Webhook
from .reauth import BankReauthenticate

ORG = "organizations/<uuid:org_id>/"
BANK = ORG + "integrations/"
CONNECTION = BANK + "connections/<uuid:connection_id>/"
AUTO = ORG + "automation/"

urlpatterns = [
    path(BANK + "reauthenticate", BankReauthenticate.as_view(), name="bank-reauthenticate"),
    path(CONNECTION + "inbox", review_api.Inbox.as_view(), name="bank-inbox"),
    path(CONNECTION + "inbox/<uuid:event_id>", review_api.SourceDetail.as_view(), name="bank-source"),
    path(CONNECTION + "inbox/<uuid:event_id>/history", review_api.SourceHistory.as_view(), name="bank-source-history"),
    path(CONNECTION + "inbox/<uuid:event_id>/decisions", review_api.SourceDecision.as_view(), name="bank-source-decision"),
    path(CONNECTION + "schedule", review_api.Schedule.as_view(), name="bank-schedule"),
    path(AUTO + "rules", review_api.RuleCollection.as_view(), name="bank-rule-collection"),
    path(AUTO + "rules/<uuid:pk>", review_api.Rule.as_view(), name="bank-rule"),
    path(AUTO + "rules/<uuid:pk>/versions", review_api.RuleVersions.as_view(), name="bank-rule-versions"),
    path(AUTO + "suggestions", review_api.Suggestions.as_view(), name="bank-suggestions"),
    path(AUTO + "suggestions/preview", review_api.SuggestionPreview.as_view(), name="bank-suggestion-preview"),
    path(AUTO + "suggestions/<uuid:pk>", review_api.Suggestion.as_view(), name="bank-suggestion"),
    path(AUTO + "suggestions/<uuid:pk>/decision", review_api.SuggestionDecision.as_view(), name="bank-suggestion-decision"),
    path(BANK, include("apps.integration.connection_urls")),
    path("banking/webhooks/<str:mode>", Webhook.as_view(), name="bank-webhook"),
]

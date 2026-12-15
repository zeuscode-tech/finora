from django.urls import include, path
from django.http import JsonResponse
from django.db import connection
from apps.identity import views as i
from apps.organizations import views as o
from apps.ingestion import views as imp
from apps.fx import views as fx
from apps.accounts import views as accounts
from apps.finance import views as finance
from apps.finance import relationship_views as rel
from apps.finance import obligation_views as ob
from apps.finance import rec_views as rec
from apps.reporting.report_views import CurrentReport
from apps.reporting import views as reports
from apps.billing import views as billing, checkout
from apps.billing.callback import local_webhook

def health(request): return JsonResponse({"status":"ok"})
def ready(request):
    with connection.cursor() as cursor: cursor.execute("SELECT 1")
    return JsonResponse({"status":"ready"})

urlpatterns = [
    path("api/v1/billing/plans", billing.PlanCatalog.as_view()),
    path("api/v1/billing/webhooks/local-test", local_webhook),
    path("api/v1/organizations/<uuid:org_id>/billing", billing.BillingDashboard.as_view()),
    path("api/v1/organizations/<uuid:org_id>/billing/changes", billing.BillingChanges.as_view()),
    path("api/v1/organizations/<uuid:org_id>/billing/checkout/preview", checkout.CheckoutPreview.as_view()),
    path("api/v1/organizations/<uuid:org_id>/billing/checkout", checkout.CheckoutConfirm.as_view()),
    path("api/v1/organizations/<uuid:org_id>/billing/checkout/<uuid:intent_id>", checkout.CheckoutStatus.as_view()),
    path("api/v1/", include("apps.integration.urls")),
    path("api/v1/", include("apps.assistant.urls")),
    path("api/v1/organizations/<uuid:org_id>/reports/exports", reports.ExportCollection.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reports/exports/<uuid:pk>", reports.ExportDetail.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reports/exports/<uuid:pk>/download", reports.ExportDownload.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reports/snapshots", reports.SnapshotCollection.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reports/snapshots/<uuid:pk>", reports.SnapshotDetail.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reports/snapshots/<uuid:pk>/evidence", reports.SnapshotEvidence.as_view()),
    path("api/v1/organizations/<uuid:org_id>/dashboard", CurrentReport.as_view(report_type="dashboard")),
    path("api/v1/organizations/<uuid:org_id>/reports/cash-flow", CurrentReport.as_view(report_type="cash-flow")),
    path("api/v1/organizations/<uuid:org_id>/reports/operating-result", CurrentReport.as_view(report_type="operating-result")),
    path("api/v1/organizations/<uuid:org_id>/reports/obligations", CurrentReport.as_view(report_type="obligations")),
    path("api/v1/organizations/<uuid:org_id>/reconciliations", rec.Register.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reconciliations/preview", rec.Preview.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reconciliations/coverage", rec.Coverage.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reconciliations/<uuid:pk>", rec.Detail.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reconciliations/<uuid:pk>/evidence", rec.Evidence.as_view()),
    path("api/v1/organizations/<uuid:org_id>/reconciliations/<uuid:pk>/review", rec.Review.as_view()),
    path("api/v1/organizations/<uuid:org_id>/imports",imp.Imports.as_view()),
    path("api/v1/organizations/<uuid:org_id>/import-mappings",imp.Templates.as_view()),
    path("api/v1/organizations/<uuid:org_id>/imports/<uuid:pk>",imp.Import.as_view()),
    path("api/v1/organizations/<uuid:org_id>/imports/<uuid:pk>/preview",imp.Preview.as_view()),
    path("api/v1/organizations/<uuid:org_id>/imports/<uuid:pk>/confirm",imp.ImportAction.as_view(verb="confirm")),
    path("api/v1/organizations/<uuid:org_id>/imports/<uuid:pk>/retry",imp.ImportAction.as_view(verb="retry")),
    path("api/v1/organizations/<uuid:org_id>/imports/<uuid:pk>/rollback",imp.ImportAction.as_view(verb="rollback")),
    path("api/v1/organizations/<uuid:org_id>/exchange-rates",fx.Rates.as_view()),
    path("api/v1/organizations/<uuid:org_id>/exchange-rates/overrides",fx.Modify.as_view()),
    path("api/v1/organizations/<uuid:org_id>/exchange-rates/resolutions",fx.Modify.as_view(manual=False)),
    path("api/v1/organizations/<uuid:org_id>/transactions/<uuid:pk>/valuations/<int:rev>",fx.Pinned.as_view()),
    path("api/v1/organizations/<uuid:org_id>/transfers",rel.Register.as_view(which="transfers")),
    path("api/v1/organizations/<uuid:org_id>/refunds",rel.Register.as_view(which="refunds")),
    path("api/v1/organizations/<uuid:org_id>/loans",rel.Register.as_view(which="loans")),
    path("api/v1/organizations/<uuid:org_id>/transfers/<uuid:pk>",rel.LinkCorrection.as_view(which="transfers")),
    path("api/v1/organizations/<uuid:org_id>/refunds/<uuid:pk>",rel.LinkCorrection.as_view(which="refunds")),
    path("api/v1/organizations/<uuid:org_id>/loans/<uuid:pk>",rel.LoanDetails.as_view()),

    path("api/v1/organizations/<uuid:org_id>/obligations", ob.Obligations.as_view()),
    path("api/v1/organizations/<uuid:org_id>/obligations/<uuid:pk>", ob.Obligation.as_view()),
    path("api/v1/organizations/<uuid:org_id>/obligations/<uuid:pk>/settlements", ob.Settlements.as_view()),
    path("api/v1/organizations/<uuid:org_id>/obligations/<uuid:pk>/settlements/<uuid:sid>/release", ob.Release.as_view()),
    path("api/v1/organizations/<uuid:org_id>/transactions", finance.Transactions.as_view()),
    path("api/v1/organizations/<uuid:org_id>/transactions/<uuid:pk>", finance.Transaction.as_view()),
    path("api/v1/organizations/<uuid:org_id>/transactions/<uuid:pk>/classifications", finance.Classify.as_view()),
    path("api/v1/organizations/<uuid:org_id>/transactions/<uuid:pk>/void", finance.Void.as_view()),
    path("api/v1/organizations/<uuid:org_id>/categories", finance.Categories.as_view()),
    path("api/v1/organizations/<uuid:org_id>/categories/<uuid:pk>", finance.Category.as_view()),

    path("api/v1/organizations/<uuid:org_id>/accounts",accounts.Accounts.as_view()),
    path("api/v1/organizations/<uuid:org_id>/accounts/<uuid:pk>",accounts.Account.as_view()),
    path("api/v1/organizations/<uuid:org_id>/accounts/<uuid:pk>/balance-snapshots",accounts.Snapshots.as_view()),
    path("health/live",health),path("health/ready",ready),
    path("api/v1/auth/csrf",i.CSRF.as_view()),
    path("api/v1/auth/register",i.Register.as_view()),path("api/v1/auth/verify-email",i.Verify.as_view()),path("api/v1/auth/verify-email/resend",i.Resend.as_view()),
    path("api/v1/auth/login",i.Login.as_view()),path("api/v1/auth/logout",i.Logout.as_view()),path("api/v1/auth/me",i.Me.as_view()),
    path("api/v1/auth/password/request",i.PasswordRequest.as_view()),path("api/v1/auth/password/reset",i.PasswordReset.as_view()),
    path("api/v1/me",i.Me.as_view()),
    path("api/v1/organizations",o.Organizations.as_view()),path("api/v1/organizations/<uuid:org_id>",o.OrganizationDetail.as_view()),
    path("api/v1/organizations/<uuid:org_id>/my-membership",o.MyMembership.as_view()),
    path("api/v1/organizations/<uuid:org_id>/settings",o.Settings.as_view()),
    path("api/v1/organizations/<uuid:org_id>/memberships",o.Members.as_view()),path("api/v1/organizations/<uuid:org_id>/memberships/<uuid:member_id>",o.MemberDetail.as_view()),
    path("api/v1/organizations/<uuid:org_id>/invitations",o.Invitations.as_view()),path("api/v1/organizations/<uuid:org_id>/invitations/<uuid:invitation_id>",o.InvitationDetail.as_view()),
    path("api/v1/invitations/accept",o.InvitationAccept.as_view()),path("api/v1/organizations/<uuid:org_id>/ownership-transfer",o.OwnershipTransfer.as_view()),
    path("api/v1/organizations/<uuid:org_id>/audit-events",o.AuditEvents.as_view()),
]

"""Real invitation, role changes and queued-job access termination on a disposable stack."""
from playwright.sync_api import expect

import assistant_flows as assistant
from foundation_support import BASE, accept, company, invite, register
from import_flows import stopped_worker, upload
from relationship_flows import acct, api
from reporting_flows import queue, route
from transaction_flows import button, loc


def role_change(owner, org, email, value):
    loc(owner, org, "team")
    # The accepted invite remains in the separate Invitations table with its original role.
    # Assert the current role on the member row, not the historical invite row.
    members = owner.get_by_role("table").filter(
        has=owner.get_by_role("columnheader", name="Member", exact=True)
    )
    row = members.get_by_role("row").filter(
        has=owner.get_by_role("cell", name=email, exact=True)
    )
    button(row, "Change role").click()
    dialog = owner.get_by_role("dialog", name="Change role")
    dialog.get_by_label("Role", exact=True).select_option(value)
    button(dialog, "Confirm").click()
    expect(dialog).to_have_count(0)
    expect(row.get_by_role("cell", name=value, exact=True)).to_be_visible()
    return row


def denied(page, org, suffix):
    assert page.request.get(f"{BASE}/api/v1/organizations/{org}/{suffix}").status in (403, 404)


def queued_role_boundary(browser):
    _, owner, owner_email = register(browser, "stage10-role-owner")
    org = company(owner, "Stage 10 Team Queued Boundaries")
    bank = acct(owner, org, "Role test account", opening="1000")
    _, editor, editor_email = register(browser, "stage10-role-editor")
    _, viewer, viewer_email = register(browser, "stage10-role-viewer")
    accept(editor, invite(owner, org, editor_email, "editor"))
    accept(viewer, invite(owner, org, viewer_email, "viewer"))

    loc(viewer, org, "transactions")
    expect(viewer.get_by_role("heading", name="Transactions", exact=True)).to_be_visible()
    expect(viewer.get_by_role("link", name="Add transaction", exact=True)).to_have_count(0)
    denied(viewer, org, "memberships")
    role_change(owner, org, viewer_email, "editor")
    loc(viewer, org, "transactions")
    expect(viewer.get_by_role("link", name="Add transaction", exact=True)).to_be_visible()
    role_change(owner, org, viewer_email, "viewer")
    loc(viewer, org, "transactions")
    expect(viewer.get_by_role("heading", name="Transactions", exact=True)).to_be_visible()
    expect(viewer.get_by_role("link", name="Add transaction", exact=True)).to_have_count(0)

    team = owner.get_by_role("row").filter(has=owner.get_by_role("cell", name=owner_email))
    expect(team.get_by_role("cell", name="owner", exact=True)).to_be_visible()
    expect(button(team, "Revoke")).to_have_count(0)
    expect(button(team, "Change role")).to_have_count(0)
    assert not any(m["role"] == "owner" and m["state"] == "active" and
                   m["email"] != owner_email for m in api(owner, org, "memberships")["items"])

    route(editor, org, "cash-flow")
    with stopped_worker():
        export = queue(editor, "csv")
        export_path = "reports/exports/" + export["id"]
        assert api(editor, org, export_path)["status"] == "queued"
        batch = upload(editor, org, bank, b"Date,Description,Amount\n2024-04-01,Role fixture,13\n", wait=False)
        import_path = "imports/" + batch
        assert api(editor, org, import_path)["job"]["phase"] == "queued"
        assistant.visit(editor, org)
        assistant.setscope(editor)
        turn = assistant.queue(editor, "Show my cash balances.")
        turn_path = assistant.path(turn)
        assert turn["state"] == "queued"

        loc(owner, org, "team")
        row = owner.get_by_role("row").filter(has=owner.get_by_role("cell", name=editor_email))
        button(row, "Revoke").click()
        button(owner.get_by_role("dialog", name="Revoke access"), "Confirm").click()
        expect(row.get_by_role("cell", name="revoked", exact=True)).to_be_visible()
        for path in (export_path, import_path, turn_path, turn_path + "/evidence"):
            denied(editor, org, path)
    for path in (export_path, import_path, turn_path, turn_path + "/evidence"):
        denied(editor, org, path)
    loc(editor, org, "overview")
    editor.wait_for_url("**/organizations")
    assert api(owner, org, "accounts/" + bank["id"])["ledger_balance"]["amount"] == "1000.00"
    return {"invited_roles": True, "promotion_demotion_visible": True,
            "sole_owner_controls_absent": True, "revoked_queued_export": True,
            "revoked_queued_import": True, "revoked_queued_assistant": True}

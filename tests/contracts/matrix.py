import yaml
from pathlib import Path
root=Path(__file__).parents[2]
spec=yaml.safe_load((root/'docs/architecture/10_API_Specification.yaml').read_text())
implemented={
'POST /auth/register','POST /auth/verify-email','POST /auth/login','POST /auth/logout','POST /auth/password/request','POST /auth/password/reset',
'GET /organizations','POST /organizations','GET /organizations/{orgId}','PATCH /organizations/{orgId}',
'GET /organizations/{orgId}/memberships','PATCH /organizations/{orgId}/memberships/{id}',
'GET /organizations/{orgId}/invitations','POST /organizations/{orgId}/invitations','DELETE /organizations/{orgId}/invitations/{id}',
'POST /invitations/accept','POST /organizations/{orgId}/ownership-transfer','GET /organizations/{orgId}/audit-events',
'GET /organizations/{orgId}/settings','PATCH /organizations/{orgId}/settings',
}
notes={
'POST /auth/verify-email':'Response 200; spec expects 201.',
'POST /auth/login':'Response 200; spec expects 201; implementation omits timezone.',
'POST /auth/logout':'Response 200; spec expects 201.',
'POST /auth/password/request':'Response 200; spec expects 201.',
'POST /auth/password/reset':'Request password vs spec new_password; response 200 vs 201.',
'GET /organizations':'Bare list vs Page schema.',
'POST /organizations/{orgId}/ownership-transfer':'Reauthentication password/member_id vs spec confirmation/target_membership_id; Stage 02 requires reauth.',
'GET /organizations/{orgId}/memberships':'Includes email; spec Membership has user_id, no email.',
}
lines=['# 28 — API implementation matrix','', 'Generated from Stage 02 10_API_Specification.yaml. Status **implemented, not fully contract-conformant** where noted. Local Django smoke tests cover a subset only. Financial routes are planned for Stage 05, no fabricated responses.','', '| Method / path | Status | Contract note |','|---|---|---|']
for path,methods in spec['paths'].items():
 for method in methods:
  key=f'{method.upper()} {path}'
  status='Implemented, partially tested' if key in implemented else ('Planned Stage 05' if '/organizations/' in path and any(t in path for t in ['accounts','transactions','categories','transfers','refunds','loans','obligations','imports','reconciliations','dashboard','reports','exchange-rates']) else 'Deferred / unimplemented')
  lines.append(f'| `{key}` | {status} | {notes.get(key,"Schema compatibility unverified." if key in implemented else "—")} |')
lines+=['','Additional Stage 04 endpoints `/auth/csrf`, `/auth/me`, `/auth/verify-email/resend`, `/organizations/{orgId}/my-membership`, health/live and health/ready are implementation extensions pending reviewed OpenAPI changes. Avoid generating an incompatible typed client until the contract is reconciled.']
(root/'docs/28_API_Implementation_Matrix.md').write_text('\n'.join(lines)+'\n')
print(f'{len(implemented)} implemented entries of {sum(len(m) for m in spec["paths"].values())}')

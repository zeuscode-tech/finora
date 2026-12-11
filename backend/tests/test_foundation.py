import re
from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TransactionTestCase, Client
from django.utils import timezone
from apps.fx.models import Currency
from apps.organizations.models import OrganizationMembership, Invitation
from apps.identity.models import IdentityToken

User = get_user_model()

class FoundationTests(TransactionTestCase):
    def setUp(self):
        Currency.objects.create(code="USD", name="US Dollar", minor_units=2)
        self.client = Client(enforce_csrf_checks=True)
        self.csrf()

    def csrf(self):
        self.client.get('/api/v1/auth/csrf')
        self.token = self.client.cookies['csrftoken'].value

    def post(self, path, data):
        return self.client.post('/api/v1'+path, data, content_type='application/json', HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)

    def create_verified(self, email, password='Safe long passphrase #927'):
        u=User.objects.create_user(email,password,verified_at=timezone.now())
        return u

    def login(self, email, password='Safe long passphrase #927'):
        r=self.post('/auth/login', {'email':email,'password':password})
        self.assertEqual(r.status_code,200,r.content)
        return r

    def org(self, name='Alpha'):
        r=self.post('/organizations',{'name':name,'base_currency':'USD','timezone':'UTC','reporting_start':'2026-01-01'})
        self.assertEqual(r.status_code,201,r.content)
        return r.json()['id']

    def test_registration_verification_and_single_use(self):
        r=self.post('/auth/register',{'email':'new@example.test','password':'Safe long passphrase #927'})
        self.assertEqual(r.status_code,201,r.content)
        self.assertEqual(self.post('/auth/login',{'email':'new@example.test','password':'Safe long passphrase #927'}).status_code,400)
        self.assertEqual(len(mail.outbox),1)
        token=re.search(r'token=([^\s]+)',mail.outbox[0].body).group(1)
        self.assertEqual(self.post('/auth/verify-email',{'token':token}).status_code,200)
        self.assertEqual(self.post('/auth/verify-email',{'token':token}).status_code,400)
        self.login('new@example.test')

    def test_weak_duplicate_and_expired_verification(self):
        self.assertEqual(self.post('/auth/register',{'email':'a@example.test','password':'123'}).status_code,400)
        self.assertEqual(self.post('/auth/register',{'email':'a@example.test','password':'Safe long passphrase #927'}).status_code,201)
        self.assertEqual(self.post('/auth/register',{'email':'a@example.test','password':'Safe long passphrase #927'}).status_code,400)
        token=re.search(r'token=([^\s]+)',mail.outbox[0].body).group(1)
        IdentityToken.objects.update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.post('/auth/verify-email',{'token':token}).status_code,400)

    def test_csrf_and_logout(self):
        u=self.create_verified('a@example.test')
        self.assertEqual(self.client.post('/api/v1/auth/login',{'email':u.email,'password':'Safe long passphrase #927'},content_type='application/json').status_code,403)
        self.login(u.email)
        self.assertEqual(self.client.get('/api/v1/auth/me').status_code,200)
        self.assertEqual(self.post('/auth/logout',{}).status_code,200)
        self.assertEqual(self.client.get('/api/v1/auth/me').status_code,403)

    def test_reset_revokes_session_and_is_single_use(self):
        u=self.create_verified('a@example.test')
        self.login(u.email)
        self.assertEqual(self.post('/auth/password/request',{'email':u.email}).status_code,200)
        token=re.search(r'token=([^\s]+)',mail.outbox[-1].body).group(1)
        r=self.post('/auth/password/reset',{'token':token,'new_password':'Another strong passphrase #382'}); self.assertEqual(r.status_code,200,r.content)
        self.assertEqual(self.client.get('/api/v1/auth/me').status_code,403)
        self.assertEqual(self.post('/auth/password/reset',{'token':token,'new_password':'Another strong passphrase #382'}).status_code,400)
        self.assertEqual(self.post('/auth/login',{'email':u.email,'password':'Safe long passphrase #927'}).status_code,400)
        self.assertEqual(self.post('/auth/login',{'email':u.email,'password':'Another strong passphrase #382'}).status_code,200)

    def test_cross_tenant_owner_editor_viewer_and_revocation(self):
        a=self.create_verified('owner-a@example.test');b=self.create_verified('owner-b@example.test');ed=self.create_verified('editor@example.test');view=self.create_verified('viewer@example.test')
        self.login(a.email);oa=self.org('Alpha')
        self.post('/auth/logout',{});self.login(b.email);ob=self.org('Beta')
        self.assertEqual(self.client.get('/api/v1/organizations/'+oa).status_code,404)
        self.post('/auth/logout',{});self.login(a.email)
        for user,role in [(ed,'editor'),(view,'viewer')]:
            OrganizationMembership.objects.create(organization_id=oa,user=user,role=role)
        self.post('/auth/logout',{});self.login(ed.email)
        self.assertEqual(self.client.get('/api/v1/organizations/'+ob).status_code,404)
        self.assertEqual(self.post(f'/organizations/{oa}/invitations',{'email':'new@example.test','role':'viewer'}).status_code,403)
        self.post('/auth/logout',{});self.login(view.email)
        self.assertEqual(self.client.get('/api/v1/organizations/'+oa).status_code,200)
        self.assertEqual(self.client.get('/api/v1/organizations/'+ob).status_code,404)
        self.assertEqual(self.client.get(f'/api/v1/organizations/{oa}/audit-events').status_code,403)
        self.assertEqual(self.client.patch(f'/api/v1/organizations/{oa}',{'name':'Bad'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value).status_code,403)
        self.post('/auth/logout',{});self.login(a.email)
        m=OrganizationMembership.objects.get(organization_id=oa,user=view)
        self.assertEqual(self.client.patch(f'/api/v1/organizations/{oa}/memberships/{m.id}',{'revoke':True},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value).status_code,200)
        self.post('/auth/logout',{});self.login(view.email)
        self.assertEqual(self.client.get('/api/v1/organizations/'+oa).status_code,404)

    def test_invitation_email_scope_expiry_reuse_and_owner_invariant(self):
        owner=self.create_verified('owner@example.test');receiver=self.create_verified('receiver@example.test');wrong=self.create_verified('wrong@example.test')
        self.login(owner.email);org=self.org()
        invite=self.post(f'/organizations/{org}/invitations',{'email':receiver.email,'role':'editor'})
        self.assertEqual(invite.status_code,201,invite.content)
        token=re.search(r'token=([^\s]+)',mail.outbox[-1].body).group(1)
        self.post('/auth/logout',{});self.login(wrong.email)
        self.assertEqual(self.post('/invitations/accept',{'token':token}).status_code,403)
        self.post('/auth/logout',{});self.login(receiver.email)
        self.assertEqual(self.post('/invitations/accept',{'token':token}).status_code,201)
        self.assertEqual(self.post('/invitations/accept',{'token':token}).status_code,400)
        self.post('/auth/logout',{});self.login(owner.email)
        me=OrganizationMembership.objects.get(organization_id=org,user=owner)
        r=self.client.patch(f'/api/v1/organizations/{org}/memberships/{me.id}',{'revoke':True},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(r.status_code,400)
        invite2=self.post(f'/organizations/{org}/invitations',{'email':'later@example.test','role':'viewer'})
        raw=re.search(r'token=([^\s]+)',mail.outbox[-1].body).group(1)
        Invitation.objects.filter(pk=invite2.json()['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        later=self.create_verified('later@example.test');self.post('/auth/logout',{});self.login(later.email)
        self.assertEqual(self.post('/invitations/accept',{'token':raw}).status_code,400)

    def test_audit_chain_created_with_org(self):
        a=self.create_verified('a@example.test');self.login(a.email);org=self.org()
        events=self.client.get(f'/api/v1/organizations/{org}/audit-events').json()['items']
        self.assertEqual(events[0]['action'],'organization.created')
        self.assertEqual(len(events[0]['event_hash']),64)

    def test_invalid_reporting_date_and_missing_org_return_client_errors(self):
        from uuid import uuid4
        a=self.create_verified('dates@example.test');self.login(a.email)
        bad=self.post('/organizations',{'name':'Bad','base_currency':'USD','timezone':'UTC','reporting_start':'2026-02-30'})
        self.assertEqual(bad.status_code,400,bad.content)
        org=self.org()
        response=self.client.patch(f'/api/v1/organizations/{org}',{'reporting_start':'nonsense'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(response.status_code,400,response.content)
        missing=str(uuid4())
        self.assertEqual(self.post(f'/organizations/{missing}/invitations',{'email':'test@example.test','role':'viewer'}).status_code,404)
        self.assertEqual(self.client.patch(f'/api/v1/organizations/{missing}',{'name':'Missing'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value).status_code,404)

    def test_revoked_employee_loses_access_in_existing_session(self):
        owner=self.create_verified('owner-revoke@example.test')
        employee=self.create_verified('employee-revoke@example.test')
        self.login(owner.email); org=self.org()
        member=OrganizationMembership.objects.create(organization_id=org,user=employee,role='editor')
        employee_client=Client(enforce_csrf_checks=True)
        employee_client.get('/api/v1/auth/csrf')
        logged_in=employee_client.post('/api/v1/auth/login',{'email':employee.email,'password':'Safe long passphrase #927'},content_type='application/json',HTTP_X_CSRFTOKEN=employee_client.cookies['csrftoken'].value)
        self.assertEqual(logged_in.status_code,200,logged_in.content)
        self.assertEqual(employee_client.get(f'/api/v1/organizations/{org}').status_code,200)
        revoked=self.client.patch(f'/api/v1/organizations/{org}/memberships/{member.id}',{'revoke':True},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(revoked.status_code,200,revoked.content)
        self.assertEqual(employee_client.get(f'/api/v1/organizations/{org}').status_code,404)
        self.assertEqual(employee_client.get(f'/api/v1/organizations/{org}/my-membership').status_code,404)

    def test_forged_member_id_and_revoked_invitation_are_rejected(self):
        from uuid import uuid4
        a=self.create_verified('owner-one@example.test'); b=self.create_verified('owner-two@example.test'); recipient=self.create_verified('recipient@example.test')
        self.login(a.email); first=self.org('First')
        invitation=self.post(f'/organizations/{first}/invitations',{'email':recipient.email,'role':'viewer'})
        token=re.search(r'token=([^\s]+)',mail.outbox[-1].body).group(1)
        self.assertEqual(self.client.delete(f'/api/v1/organizations/{first}/invitations/{invitation.json()["id"]}',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value).status_code,204)
        self.post('/auth/logout',{});self.login(b.email);second=self.org('Second')
        foreign=OrganizationMembership.objects.get(organization_id=first,user=a)
        forged=self.client.patch(f'/api/v1/organizations/{second}/memberships/{foreign.id}',{'revoke':True},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(forged.status_code,404,forged.content)
        self.assertEqual(self.client.patch(f'/api/v1/organizations/{second}/memberships/{uuid4()}',{'role':'viewer'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value).status_code,404)
        self.post('/auth/logout',{});self.login(recipient.email)
        self.assertEqual(self.post('/invitations/accept',{'token':token}).status_code,400)

    def test_reset_expiry_and_non_enumerating_recovery(self):
        user=self.create_verified('expire-reset@example.test')
        known=self.post('/auth/password/request',{'email':user.email})
        unknown=self.post('/auth/password/request',{'email':'missing-reset@example.test'})
        self.assertEqual(known.status_code,200)
        self.assertEqual(known.json(),unknown.json())
        raw=re.search(r'token=([^\s]+)',mail.outbox[-1].body).group(1)
        IdentityToken.objects.filter(purpose=IdentityToken.RESET,user=user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.post('/auth/password/reset',{'token':raw,'new_password':'Another strong passphrase #382'}).status_code,400)

    def test_session_age_and_untrusted_origin(self):
        user=self.create_verified('session-age@example.test')
        denied=self.client.post('/api/v1/auth/login',{'email':user.email,'password':'Safe long passphrase #927'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value,HTTP_ORIGIN='https://evil.example')
        self.assertEqual(denied.status_code,403)
        self.login(user.email)
        active=self.client.session
        active['finora_created_at']=timezone.now().timestamp()-8*86400
        active.save()
        self.assertEqual(self.client.get('/api/v1/me').status_code,403)

    def test_rate_limit_uses_cache_and_fails_closed(self):
        from unittest.mock import patch
        user=self.create_verified('throttled@example.test')
        for _ in range(6):
            self.assertEqual(self.post('/auth/login',{'email':user.email,'password':'wrong'}).status_code,400)
        self.assertEqual(self.post('/auth/login',{'email':user.email,'password':'wrong'}).status_code,429)
        for _ in range(6):
            self.assertEqual(self.post('/auth/password/request',{'email':user.email}).status_code,200)
        self.assertEqual(self.post('/auth/password/request',{'email':user.email}).status_code,429)
        with patch('apps.identity.services.cache.add',side_effect=ConnectionError('private test failure')):
            self.assertEqual(self.post('/auth/password/request',{'email':'failure-test@example.test'}).status_code,503)

    def test_profile_timezone_and_secure_cookie_settings(self):
        from django.conf import settings
        from django.test import override_settings
        self.assertEqual(settings.PASSWORD_HASHERS[0],'django.contrib.auth.hashers.Argon2PasswordHasher')
        user=self.create_verified('profile-secure@example.test')
        self.login(user.email)
        self.assertEqual(self.client.get('/api/v1/me').json()['timezone'],'UTC')
        changed=self.client.patch('/api/v1/me',{'timezone':'Asia/Bishkek'},content_type='application/json',HTTP_X_CSRFTOKEN=self.client.cookies['csrftoken'].value)
        self.assertEqual(changed.status_code,200,changed.content)
        self.assertEqual(changed.json()['timezone'],'Asia/Bishkek')
        with override_settings(SESSION_COOKIE_SECURE=True,CSRF_COOKIE_SECURE=True):
            fresh=Client(enforce_csrf_checks=True)
            fresh.get('/api/v1/auth/csrf')
            self.assertTrue(fresh.cookies['csrftoken']['secure'])
            auth=fresh.post('/api/v1/auth/login',{'email':user.email,'password':'Safe long passphrase #927'},content_type='application/json',HTTP_X_CSRFTOKEN=fresh.cookies['csrftoken'].value)
            self.assertEqual(auth.status_code,200,auth.content)
            self.assertTrue(fresh.cookies[settings.SESSION_COOKIE_NAME]['secure'])
            self.assertTrue(fresh.cookies[settings.SESSION_COOKIE_NAME]['httponly'])

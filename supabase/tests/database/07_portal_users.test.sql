-- Portal line in alert texts: claim_notifications flags recipients who have signed in to
-- the portal with Google (portal_user); text-only members are not flagged.
begin;
\ir _setup.sql.inc
select plan(4);

insert into auth.identities (provider_id, user_id, identity_data, provider) values
  ('google-sub-a1', '00000000-0000-0000-0000-0000000000a1', '{"sub": "google-sub-a1"}', 'google'),
  ('fam1@example.test', '00000000-0000-0000-0000-0000000000f1', '{"sub": "f1"}', 'email');

insert into public.notifications (household_id, contact_id, to_e164, kind, dedup_key, not_before)
select '11111111-0000-0000-0000-000000000001', c.id, c.phone_e164, 'device_offline',
       'portal-test:' || c.id, '2026-11-20 16:00:00+00'
  from public.notification_contacts c
 where c.id in ('33333333-0000-0000-0000-0000000000a1', '33333333-0000-0000-0000-0000000000f1',
                '33333333-0000-0000-0000-0000000000f2');

create temp table claimed as
  select * from private.claim_notifications('2026-11-20 16:01:00+00', 10);

select is((select portal_user from claimed where to_e164 = '+15555550101'), true,
  'a member with a Google sign-in is a portal user');
select is((select portal_user from claimed where to_e164 = '+15555550102'), false,
  'an email-only identity does not count');
select is((select portal_user from claimed where to_e164 = '+15555550103'), false,
  'a member who never signed in is not a portal user');

update public.memberships set active = false where id = '22222222-0000-0000-0000-0000000000a1';
update public.notifications set status = 'pending', not_before = '2026-11-20 16:00:00+00'
 where to_e164 = '+15555550101';
select is((select portal_user from private.claim_notifications('2026-11-20 16:05:00+00', 10)
            where to_e164 = '+15555550101'), false,
  'an inactive member is not told about the portal');

select * from finish();

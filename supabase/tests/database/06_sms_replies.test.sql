-- Acknowledge by text: only a known phone, only alerts texted to it, only two actions.
begin;
\ir _setup.sql.inc
select plan(31);

create function pg_temp.sid(n integer) returns text language sql as $$
  select 'SM' || lpad(to_hex(n), 32, '0')
$$;
create function pg_temp.reply(n integer, p_from text, p_action text, p_at timestamptz) returns jsonb
language sql as $$ select private.ingest_sms_reply(pg_temp.sid(n), p_from, p_action, p_at) $$;
-- an urgent incident whose alert was texted to everyone
create function pg_temp.alert(p_incident uuid, p_at timestamptz) returns void language plpgsql as $$
begin
  perform private.ingest_incident_event('44444444-0000-0000-0000-000000000001',
    pg_temp.ev(gen_random_uuid(), p_incident, 'incident_opened', p_at), p_at);
  update public.notifications set status = 'sent'
   where incident_id = p_incident and kind = 'incident_alert';
end $$;
create function pg_temp.st(p_incident uuid) returns text language sql as $$
  select status::text from public.incidents where id = p_incident
$$;

-- no alert yet
select is(pg_temp.reply(1, '+15555550102', 'acknowledged', '2026-11-20 11:59:00+00') ->> 'status', 'no_alert',
  'nothing to acknowledge yet');
select is(pg_temp.reply(2, '+15555550102', null, '2026-11-20 11:59:01+00') ->> 'status', 'not_understood',
  'an unclear reply changes nothing');
select throws_ok($$ select pg_temp.reply(90, '+15555550102', 'resolved', '2026-11-20 11:59:02+00') $$, '22023', null,
  'only the two reply actions are accepted');

-- 1 = checking
select pg_temp.alert('c0000000-0000-0000-0000-000000000001', '2026-11-20 12:00:00+00');
select is(pg_temp.reply(3, '+19995550000', 'acknowledged', '2026-11-20 12:01:00+00') ->> 'status', 'unknown_sender',
  'an unknown number is ignored');
select is(pg_temp.reply(4, '+15555550201', 'acknowledged', '2026-11-20 12:01:00+00') ->> 'status', 'no_alert',
  'another household cannot acknowledge it');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000001'), 'open', 'still open after both');
select is((select count(*)::int from public.sms_replies where message_sid = pg_temp.sid(3)), 0,
  'unknown numbers are not recorded');
select is(private.schedule_reminders('2026-11-20 12:05:01+00'), 3, 'a reminder is queued for everyone');
select is(pg_temp.reply(5, '+15555550102', 'acknowledged', '2026-11-20 12:05:02+00') ->> 'status', 'done',
  'a family member acknowledges by text');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000001'), 'acknowledged', 'the incident is acknowledged');
select is((select status_changed_by from public.incidents where id = 'c0000000-0000-0000-0000-000000000001'),
  '00000000-0000-0000-0000-0000000000f1'::uuid, 'credited to the person who replied');
select is((select count(*)::int from public.notifications where kind = 'incident_reminder' and status = 'pending'), 0,
  'queued reminders are cancelled for everyone');
select is(private.schedule_reminders('2026-11-20 12:30:00+00'), 0, 'no later reminders either');
select is(pg_temp.reply(5, '+15555550102', 'acknowledged', '2026-11-20 12:05:09+00') ->> 'status', 'done',
  'a redelivered reply gets the same answer');
select is((select count(*)::int from public.incident_actions
            where incident_id = 'c0000000-0000-0000-0000-000000000001' and note = 'By text reply'), 1,
  'and is logged only once');
select is(pg_temp.reply(6, '+15555550101', 'acknowledged', '2026-11-20 12:06:00+00') ->> 'status', 'already',
  'a second person hears it is already handled');

-- 2 = false alarm
select is(pg_temp.reply(7, '+15555550101', 'false_positive', '2026-11-20 12:07:00+00') ->> 'status', 'done',
  'after checking, it can be marked a false alarm');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000001'), 'false_positive', 'marked false positive');
select is(pg_temp.reply(8, '+15555550102', 'acknowledged', '2026-11-20 12:08:00+00') ->> 'incident_status', 'false_positive',
  'a late 1 does not undo a false alarm');

-- several open alerts
select pg_temp.alert('c0000000-0000-0000-0000-000000000002', '2026-11-20 14:00:00+00');
select pg_temp.alert('c0000000-0000-0000-0000-000000000003', '2026-11-20 14:03:00+00');
select is(pg_temp.reply(9, '+15555550102', 'false_positive', '2026-11-20 14:04:00+00') ->> 'still_open', '1',
  'a false alarm covers the last alert only, and reports the other');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000003'), 'false_positive', 'the last one is closed');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000002'), 'open', 'the earlier one stays open');
select pg_temp.alert('c0000000-0000-0000-0000-000000000004', '2026-11-20 14:06:00+00');
select is(pg_temp.reply(10, '+15555550102', 'acknowledged', '2026-11-20 14:07:00+00') ->> 'changed', '2',
  'checking covers every open alert');

-- limits
select pg_temp.alert('c0000000-0000-0000-0000-000000000005', '2026-11-20 16:00:00+00');
select is(pg_temp.reply(11, '+15555550102', 'acknowledged', '2026-11-21 16:00:01+00') ->> 'status', 'no_alert',
  'alerts older than a day cannot be changed by text');
update public.notification_contacts set enabled = false where phone_e164 = '+15555550102';
select is(pg_temp.reply(12, '+15555550102', 'acknowledged', '2026-11-20 16:01:00+00') ->> 'status', 'unknown_sender',
  'a disabled number is ignored');
select is(pg_temp.st('c0000000-0000-0000-0000-000000000005'), 'open', 'so the alert stays open');
do $$ begin
  for i in 100..119 loop
    perform pg_temp.reply(i, '+15555550103', null, '2026-11-20 16:02:00+00');
  end loop;
end $$;
select is(pg_temp.reply(120, '+15555550103', 'acknowledged', '2026-11-20 16:03:00+00') ->> 'status', 'limited',
  'a flood of replies from one phone is cut off');

-- who may see or call it
select pg_temp.login('00000000-0000-0000-0000-0000000000a1');
select ok((select count(*) > 0 from public.sms_replies), 'the administrator can see replies');
select throws_ok($$ select private.ingest_sms_reply('x', '+15555550101', 'acknowledged', now()) $$, '42501', null,
  'a signed-in user cannot impersonate a phone');
reset role;
select pg_temp.login('00000000-0000-0000-0000-0000000000f2');
select is((select count(*)::int from public.sms_replies), 0, 'family members cannot read the reply log');
select is(public.incident_action('c0000000-0000-0000-0000-000000000005', 'checked')::text, 'checked',
  'the dashboard action still works');
reset role;

select * from finish();
rollback;

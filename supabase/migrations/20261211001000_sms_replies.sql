-- Acknowledge by text (ADR-024). A household member replies to an alert:
--   1 = acknowledged ("checking"), 2 = false_positive ("false alarm").
-- The `sms-reply` Edge Function verifies Twilio's signature, parses the text, and
-- calls private.ingest_sms_reply. The sender is identified only by an enabled
-- contact's phone number, so a reply can do nothing except these two actions, on
-- incidents that were texted to that phone in the last 24 hours.

-- One row per reply: idempotency (Twilio may deliver twice), rate limit, audit.
-- The text itself is not stored, only what it was understood to mean.
create table public.sms_replies (
  message_sid text primary key check (message_sid ~ '^(SM|MM)[0-9a-fA-F]{32}$'),
  household_id uuid not null references public.households on delete cascade,
  contact_id uuid references public.notification_contacts on delete set null,
  incident_id uuid references public.incidents on delete set null,
  action text check (action in ('acknowledged', 'false_positive')),  -- null: not understood
  result jsonb not null,
  received_at timestamptz not null
);
create index sms_replies_contact_time_idx on public.sms_replies (contact_id, received_at desc);

alter table public.sms_replies enable row level security;
revoke all on public.sms_replies from anon, authenticated;
grant select on public.sms_replies to authenticated;
create policy sms_replies_select on public.sms_replies for select to authenticated
  using ((select private.is_admin(household_id)));

-- The core of incident_action, shared by the dashboard RPC and text replies.
-- Callers must have checked that p_actor may act on this incident.
create function private.apply_incident_action(
  p_incident uuid, p_action text, p_note text, p_actor uuid, p_now timestamptz
) returns public.incident_status
language plpgsql security definer set search_path = '' as $$
declare
  v_inc public.incidents;
  v_status public.incident_status;
begin
  select * into strict v_inc from public.incidents where id = p_incident for update;
  insert into public.incident_actions (incident_id, household_id, actor_id, action, note,
                                       created_at)
  values (p_incident, v_inc.household_id, p_actor, p_action, nullif(trim(p_note), ''), p_now);

  v_status := v_inc.status;
  if p_action <> 'note' then
    v_status := p_action::public.incident_status;
    update public.incidents
       set status = v_status, status_changed_at = p_now, status_changed_by = p_actor,
           updated_at = p_now
     where id = p_incident;
    if v_status <> 'open' then
      update public.notifications
         set status = 'cancelled', last_error = 'incident ' || v_status::text
       where incident_id = p_incident and kind = 'incident_reminder' and status = 'pending';
    end if;
  end if;
  return v_status;
end;
$$;

-- Same checks and behaviour as before; only the shared part moved.
create or replace function public.incident_action(
  p_incident uuid, p_action text, p_note text default null
) returns public.incident_status
language plpgsql security definer set search_path = '' as $$
declare
  v_inc public.incidents;
begin
  select * into v_inc from public.incidents where id = p_incident for update;
  if not found or not private.is_member(v_inc.household_id) then
    raise exception 'incident not found' using errcode = 'P0002';
  end if;
  if p_action is null or p_action not in ('acknowledged', 'responding', 'checked', 'resolved',
                                          'false_positive', 'needs_review', 'note') then
    raise exception 'invalid action %', p_action using errcode = '22023';
  end if;
  if p_action = 'note' and coalesce(length(trim(p_note)), 0) = 0 then
    raise exception 'a note needs text' using errcode = '22023';
  end if;
  return private.apply_incident_action(p_incident, p_action, p_note, auth.uid(), now());
end;
$$;

-- Incidents texted to a phone in the last 24 h, with the member who owns that
-- contact. Newest text first: the first row is the alert being answered.
create function private.texted_incidents(p_phone text, p_now timestamptz)
returns table (incident_id uuid, contact_id uuid, household_id uuid, user_id uuid,
               status public.incident_status, last_text bigint)
language sql stable security definer set search_path = '' as $$
  select distinct on (n.incident_id)
         n.incident_id, c.id, m.household_id, m.user_id, i.status, n.id
    from public.notifications n
    join public.incidents i on i.id = n.incident_id
    join public.notification_contacts c on c.id = n.contact_id
    join public.memberships m on m.id = c.membership_id and m.household_id = n.household_id
   where n.to_e164 = p_phone and c.phone_e164 = p_phone and c.enabled and m.active
     and n.kind in ('incident_alert', 'incident_reminder') and n.status in ('sending', 'sent')
     and n.created_at between p_now - interval '24 hours' and p_now
   order by n.incident_id, n.id desc
$$;

-- p_action: 'acknowledged', 'false_positive', or null when the text was not understood.
-- Result `status`: unknown_sender | limited (both: send nothing back) | not_understood |
-- no_alert | done | already.
create function private.ingest_sms_reply(
  p_sid text, p_from text, p_action text, p_now timestamptz
) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_result jsonb;
  v_contact uuid;
  v_household uuid;
  t record;  -- the alert being answered
  r record;
  v_inc public.incidents;
  v_changed integer := 0;
begin
  if p_action is not null and p_action not in ('acknowledged', 'false_positive') then
    raise exception 'invalid reply action %', p_action using errcode = '22023';
  end if;

  select s.result into v_result from public.sms_replies s where s.message_sid = p_sid;
  if found then
    return v_result;
  end if;

  -- A known sender: an enabled contact of an active member.
  select c.id, m.household_id into v_contact, v_household
    from public.notification_contacts c
    join public.memberships m on m.id = c.membership_id
   where c.phone_e164 = p_from and c.enabled and m.active
   order by c.created_at, c.id limit 1;
  if not found then
    return jsonb_build_object('status', 'unknown_sender');
  end if;
  -- Stops a loop with an auto-responder.
  if (select count(*) from public.sms_replies s
        join public.notification_contacts c on c.id = s.contact_id
       where c.phone_e164 = p_from and s.received_at > p_now - interval '1 hour') >= 20 then
    return jsonb_build_object('status', 'limited');
  end if;

  select * into t from private.texted_incidents(p_from, p_now) x order by x.last_text desc limit 1;
  if found then
    v_contact := t.contact_id;
    v_household := t.household_id;
  end if;

  if p_action is null then
    v_result := jsonb_build_object('status', 'not_understood');
  elsif t.incident_id is null then
    v_result := jsonb_build_object('status', 'no_alert');
  else
    if p_action = 'acknowledged' then
      -- "I'm checking" covers every open alert: they are looking at the same room.
      for r in select x.incident_id, x.user_id from private.texted_incidents(p_from, p_now) x
                where x.household_id = t.household_id and x.status = 'open' loop
        perform private.apply_incident_action(r.incident_id, 'acknowledged', 'By text reply',
                                              r.user_id, p_now);
        v_changed := v_changed + 1;
      end loop;
    elsif t.status in ('open', 'acknowledged', 'responding', 'needs_review') then
      -- "False alarm" covers only the last alert, so it cannot hide another one.
      perform private.apply_incident_action(t.incident_id, 'false_positive', 'By text reply',
                                            t.user_id, p_now);
      v_changed := 1;
    end if;

    select * into v_inc from public.incidents where id = t.incident_id;
    v_result := jsonb_build_object(
      'status', case when v_changed > 0 then 'done' else 'already' end,
      'action', p_action,
      'incident_status', v_inc.status,
      'started_at', v_inc.started_at,
      'timezone', coalesce((select h.timezone from public.household_settings h
                             where h.household_id = t.household_id), 'UTC'),
      'changed', v_changed,
      'still_open', (select count(*) from private.texted_incidents(p_from, p_now) x
                      where x.household_id = t.household_id and x.status = 'open'));
  end if;

  insert into public.sms_replies (message_sid, household_id, contact_id, incident_id, action,
                                  result, received_at)
  values (p_sid, v_household, v_contact, t.incident_id, p_action, v_result, p_now)
  on conflict (message_sid) do nothing;
  return v_result;
end;
$$;

revoke all on function private.apply_incident_action(uuid, text, text, uuid, timestamptz),
  private.texted_incidents(text, timestamptz),
  private.ingest_sms_reply(text, text, text, timestamptz) from public, anon, authenticated;

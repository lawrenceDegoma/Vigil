-- Portal (Phase 4): alert texts point people to the portal instead of carrying a link.
-- Only members who have signed in to the portal with Google are told about it; anyone
-- who only uses texts (and replies 1/2) gets the text without the portal line.
-- claim_notifications gains one column, portal_user, so it is recreated.

drop function private.claim_notifications(timestamptz, integer, integer);

create function private.claim_notifications(p_now timestamptz, p_limit integer,
                                            p_lease_seconds integer default 120)
returns table (
  id bigint, kind public.notification_kind, round smallint, to_e164 text, attempts smallint,
  incident_id uuid, signal_type public.signal_type, severity public.severity,
  started_at timestamptz, incident_status public.incident_status, device_name text,
  subject_name text, timezone text, reminder_rounds smallint, offline_since timestamptz,
  last_heartbeat_at timestamptz, portal_user boolean
)
language plpgsql security definer set search_path = '' as $$
#variable_conflict use_column
begin
  update public.notifications n
     set status = 'cancelled', last_error = 'incident no longer open'
    from public.incidents i
   where n.incident_id = i.id and n.kind = 'incident_reminder'
     and n.status in ('pending', 'sending') and i.status <> 'open' and n.not_before <= p_now;

  update public.notifications n
     set status = 'cancelled', last_error = 'contact disabled'
    from public.notification_contacts c
   where n.contact_id = c.id and not c.enabled and n.status = 'pending';

  update public.notifications n
     set status = 'failed', last_error = coalesce(n.last_error, 'max attempts')
   where n.status in ('pending', 'sending') and n.attempts >= 5 and n.not_before <= p_now;

  return query
  with due as (
    select n.id from public.notifications n
     where n.status in ('pending', 'sending') and n.not_before <= p_now
     order by n.not_before, n.id
     limit p_limit
     for update skip locked
  ), claimed as (
    update public.notifications n
       set status = 'sending', attempts = n.attempts + 1,
           not_before = p_now + make_interval(secs => p_lease_seconds)
      from due where n.id = due.id
    returning n.*
  )
  select c.id, c.kind, c.round, c.to_e164, c.attempts, i.id, i.signal_type, i.severity,
         i.started_at, i.status, d.name, d.subject_name, s.timezone, s.reminder_rounds,
         d.offline_since, d.last_heartbeat_at,
         exists (
           select 1
             from public.notification_contacts nc
             join public.memberships m on m.id = nc.membership_id and m.active
             join auth.identities ai on ai.user_id = m.user_id and ai.provider = 'google'
            where nc.id = c.contact_id
         )
    from claimed c
    left join public.incidents i on i.id = c.incident_id
    left join public.devices d on d.id = coalesce(c.device_id, i.device_id)
    join public.household_settings s on s.household_id = c.household_id
   order by c.id;
end;
$$;

revoke all on function private.claim_notifications(timestamptz, integer, integer)
  from public, anon, authenticated;

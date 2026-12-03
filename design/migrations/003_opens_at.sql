-- 003 예약 오픈 시각: null이면 등록 즉시 예약 가능. 오픈 전 예약은 NOT_OPEN_YET.
alter table classes
  add column opens_at timestamptz,
  add constraint opens_before_start check (opens_at is null or opens_at < starts_at);

create or replace function reserve_class(p_member uuid, p_class uuid, p_idem text default null)
returns table (reservation_id uuid, status text, waitlist_position int)
language plpgsql as $$
declare
  c classes%rowtype;
  m members%rowtype;
  r reservations%rowtype;
  v_pass uuid;
  v_seq bigint;
begin
  select * into c from classes where id = p_class for update;
  if not found then raise exception 'CLASS_NOT_FOUND'; end if;

  select * into m from members where id = p_member;
  if c.canceled_at is not null then raise exception 'CLASS_CANCELED'; end if;
  if not found or m.studio_id <> c.studio_id then raise exception 'WRONG_STUDIO'; end if;

  -- 같은 요청이 이미 처리됐으면 그 결과를 다시 돌려준다.
  if p_idem is not null then
    select * into r from reservations
      where member_id = p_member and idem_key = p_idem;
    if found then
      return query select r.id, r.status,
        case when r.status = 'WAITLISTED' then (select count(*)::int from reservations w
          where w.class_id = r.class_id and w.status = 'WAITLISTED' and w.waitlist_seq <= r.waitlist_seq) end;
      return;
    end if;
  end if;

  if c.opens_at is not null and now() < c.opens_at then raise exception 'NOT_OPEN_YET'; end if;
  if c.starts_at <= now() then raise exception 'CLASS_STARTED'; end if;
  if exists (select 1 from reservations x
             where x.class_id = p_class and x.member_id = p_member
               and x.status in ('CONFIRMED', 'WAITLISTED')) then
    raise exception 'ALREADY_RESERVED';
  end if;

  v_pass := lock_usable_pass(p_member);
  if v_pass is null then raise exception 'NO_PASS'; end if;

  if c.confirmed_count < c.capacity then
    insert into reservations (class_id, member_id, status, pass_id, idem_key)
      values (p_class, p_member, 'CONFIRMED', v_pass, p_idem) returning * into r;
    insert into pass_ledger (pass_id, type, delta, reservation_id) values (v_pass, 'USE', -1, r.id);
    update classes set confirmed_count = confirmed_count + 1 where id = p_class;
    return query select r.id, r.status, null::int;
  else
    -- 대기는 횟수를 차감하지 않는다. 승급될 때 차감한다.
    select coalesce(max(w.waitlist_seq), 0) + 1 into v_seq
      from reservations w where w.class_id = p_class and w.status = 'WAITLISTED';
    insert into reservations (class_id, member_id, status, waitlist_seq, idem_key)
      values (p_class, p_member, 'WAITLISTED', v_seq, p_idem) returning * into r;
    return query select r.id, r.status,
      (select count(*)::int from reservations w
        where w.class_id = p_class and w.status = 'WAITLISTED' and w.waitlist_seq <= v_seq);
  end if;
end $$;

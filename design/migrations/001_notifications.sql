-- 001 앱 안 알림: 대기 확정, 폐강, 시간 변경, 관리자 취소. 알림 행은 예약 변경과 같은 트랜잭션에서 만든다.
create table notifications (
  id             bigserial primary key,
  member_id      uuid not null references members(id),
  type           text not null check (type in ('PROMOTED', 'CLASS_CANCELED', 'CLASS_CHANGED', 'ADMIN_CANCELED')),
  class_id       uuid not null references classes(id),
  reservation_id uuid references reservations(id),
  data           jsonb not null default '{}',
  created_at     timestamptz not null default now(),
  read_at        timestamptz,
  sent_at        timestamptz          -- 문자 등 외부 발송 시각(발송함). 그 전에는 null
);
create index notifications_member on notifications (member_id, id desc);
create index notifications_unsent on notifications (id) where sent_at is null;

create or replace function cancel_reservation(p_member uuid, p_reservation uuid, p_force boolean default false)
returns table (status text, refunded boolean, promoted_reservation uuid)
language plpgsql as $$
declare
  r reservations%rowtype;
  c classes%rowtype;
  w reservations%rowtype;
  v_pass uuid;
  v_refund boolean := false;
  v_promoted uuid := null;
begin
  select class_id into r.class_id from reservations where id = p_reservation;
  if not found then raise exception 'RESERVATION_NOT_FOUND'; end if;

  select * into c from classes where id = r.class_id for update;
  select * into r from reservations where id = p_reservation for update;

  if r.member_id <> p_member and not p_force then raise exception 'NOT_OWNER'; end if;
  if r.status = 'CANCELED' then
    return query select r.status, false, null::uuid; return;   -- 이미 취소됨(다시 눌러도 같은 결과)
  end if;
  if c.starts_at <= now() and not p_force then raise exception 'CLASS_STARTED'; end if;

  update reservations set status = 'CANCELED', waitlist_seq = null, canceled_at = now()
    where id = r.id;
  if p_force then   -- 관리자 취소(p_force)만. 회원 본인 취소는 알림 없음
    insert into notifications (member_id, type, class_id, reservation_id, data)
      values (r.member_id, 'ADMIN_CANCELED', c.id, r.id,
              jsonb_build_object('refunded', r.status = 'CONFIRMED'));   -- 관리자 취소는 항상 환급
  end if;

  if r.status = 'CONFIRMED' then
    update classes set confirmed_count = confirmed_count - 1 where id = c.id;
    if p_force or now() <= c.starts_at - make_interval(mins => c.cancel_cutoff_minutes) then
      insert into pass_ledger (pass_id, type, delta, reservation_id, note)
        values (r.pass_id, 'REFUND', 1, r.id, case when p_force then '관리자 취소' end);
      v_refund := true;
    end if;

    -- 빈자리 하나에 대기자 한 명 승급
    for w in select * from reservations x
             where x.class_id = c.id and x.status = 'WAITLISTED' order by x.waitlist_seq
    loop
      v_pass := lock_usable_pass(w.member_id);
      if v_pass is not null then
        update reservations set status = 'CONFIRMED', waitlist_seq = null, pass_id = v_pass
          where id = w.id;
        insert into pass_ledger (pass_id, type, delta, reservation_id) values (v_pass, 'USE', -1, w.id);
        update classes set confirmed_count = confirmed_count + 1 where id = c.id;
        insert into notifications (member_id, type, class_id, reservation_id) values (w.member_id, 'PROMOTED', c.id, w.id);
        v_promoted := w.id;
        exit;
      end if;
    end loop;
  end if;

  return query select 'CANCELED'::text, v_refund, v_promoted;
end $$;

create or replace function fill_open_seats(p_class uuid) returns int
language plpgsql as $$
declare
  c classes%rowtype;
  w reservations%rowtype;
  v_pass uuid;
  n int := 0;
begin
  select * into c from classes where id = p_class for update;
  if not found then raise exception 'CLASS_NOT_FOUND'; end if;
  if c.canceled_at is not null then return 0; end if;
  for w in select * from reservations x
           where x.class_id = c.id and x.status = 'WAITLISTED' order by x.waitlist_seq
  loop
    exit when c.confirmed_count + n >= c.capacity;
    v_pass := lock_usable_pass(w.member_id);
    if v_pass is not null then
      update reservations set status = 'CONFIRMED', waitlist_seq = null, pass_id = v_pass
        where id = w.id;
      insert into pass_ledger (pass_id, type, delta, reservation_id) values (v_pass, 'USE', -1, w.id);
      insert into notifications (member_id, type, class_id, reservation_id) values (w.member_id, 'PROMOTED', c.id, w.id);
      n := n + 1;
    end if;
  end loop;
  update classes set confirmed_count = confirmed_count + n where id = c.id;
  return n;
end $$;

create or replace function cancel_class(p_class uuid)
returns table (refunded int, waitlist_canceled int)
language plpgsql as $$
declare
  c classes%rowtype;
  v_ref int := 0;
  v_wait int := 0;
begin
  select * into c from classes where id = p_class for update;
  if not found then raise exception 'CLASS_NOT_FOUND'; end if;
  if c.canceled_at is not null then return query select 0, 0; return; end if;

  insert into pass_ledger (pass_id, type, delta, reservation_id, note)
    select r.pass_id, 'REFUND', 1, r.id, '폐강'
    from reservations r where r.class_id = c.id and r.status = 'CONFIRMED';
  get diagnostics v_ref = row_count;
  select count(*) into v_wait from reservations r where r.class_id = c.id and r.status = 'WAITLISTED';
  insert into notifications (member_id, type, class_id, reservation_id, data)
    select r.member_id, 'CLASS_CANCELED', c.id, r.id, jsonb_build_object('refunded', r.status = 'CONFIRMED')
    from reservations r where r.class_id = c.id and r.status in ('CONFIRMED', 'WAITLISTED');

  update reservations set status = 'CANCELED', waitlist_seq = null, canceled_at = now()
    where class_id = c.id and status in ('CONFIRMED', 'WAITLISTED');
  update classes set confirmed_count = 0, canceled_at = now() where id = c.id;
  return query select v_ref, v_wait;
end $$;

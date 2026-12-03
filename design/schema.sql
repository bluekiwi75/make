-- 스튜디오메이트 MVP 스키마 (PostgreSQL 13+)
-- 범위: 예약, 취소, 대기, 수강권 횟수 차감
-- 예약 상태 5가지 중 PENDING과 FAILED는 화면에서만 쓰는 상태라 DB에는 저장하지 않는다.

create table studios (
  id         uuid primary key default gen_random_uuid(),
  name       text not null,
  created_at timestamptz not null default now()
);

create table members (
  id         uuid primary key default gen_random_uuid(),
  studio_id  uuid not null references studios(id),
  name       text not null,
  phone      text not null,
  role       text not null default 'member' check (role in ('member', 'admin')),
  token_epoch   int not null default 0,      -- 올리면 이 회원의 기존 로그인(토큰)이 모두 끊긴다
  last_login_at timestamptz,
  created_at timestamptz not null default now(),
  unique (studio_id, phone)
);

-- 로그인 인증번호. 관리자가 발급(channel='admin')하거나, 나중에 문자 업체로 발송(channel='sms').
-- 평문은 저장하지 않는다: code_hash = HMAC-SHA256(SECRET, member_id || ':' || code)
-- 행은 지우지 않아 발급·사용 이력이 된다.
create table login_codes (
  id              uuid primary key default gen_random_uuid(),
  member_id       uuid not null references members(id),
  code_hash       text not null,
  channel         text not null check (channel in ('admin', 'sms')),
  -- code: 6자리, 한 번만 / link: 개인 링크의 긴 토큰, 기간 안에 여러 번 사용 가능
  kind            text not null default 'code' check (kind in ('code', 'link')),
  issued_by       uuid references members(id),
  expires_at      timestamptz not null,
  failed_attempts int not null default 0,
  used_at         timestamptz,
  revoked_at      timestamptz,
  created_at      timestamptz not null default now()
);
-- 회원당 종류별로 살아 있는 것은 하나
create unique index login_codes_one_active on login_codes (member_id, kind)
  where used_at is null and revoked_at is null;

create table classes (
  id                    uuid primary key default gen_random_uuid(),
  studio_id             uuid not null references studios(id),
  name                  text not null,
  instructor            text not null,
  starts_at             timestamptz not null,
  ends_at               timestamptz not null,
  capacity              int  not null check (capacity > 0),
  confirmed_count       int  not null default 0 check (confirmed_count >= 0),
  cancel_cutoff_minutes int  not null default 120 check (cancel_cutoff_minutes >= 0),
  canceled_at           timestamptz,          -- 폐강. 수업은 지우지 않는다(예약·차감 기록 보존)
  created_at            timestamptz not null default now(),
  check (ends_at > starts_at)
);
create index classes_studio_starts on classes (studio_id, starts_at);

-- 회원이 가진 수강권. 남은 횟수는 pass_ledger 합계로만 계산한다.
create table passes (
  id         uuid primary key default gen_random_uuid(),
  member_id  uuid not null references members(id),
  name       text not null,
  starts_on  date not null default current_date,
  expires_on date not null,
  created_at timestamptz not null default now(),
  check (expires_on >= starts_on)
);
create index passes_member on passes (member_id);

create table reservations (
  id            uuid primary key default gen_random_uuid(),
  class_id      uuid not null references classes(id),
  member_id     uuid not null references members(id),
  status        text not null check (status in ('CONFIRMED', 'WAITLISTED', 'CANCELED')),
  waitlist_seq  bigint,
  pass_id       uuid references passes(id),
  idem_key      text,
  requested_at  timestamptz not null default now(),
  canceled_at   timestamptz,
  check ((status = 'WAITLISTED') = (waitlist_seq is not null))
);
-- 같은 수업에 같은 회원의 유효한 예약은 하나만
create unique index reservations_one_active
  on reservations (class_id, member_id) where status in ('CONFIRMED', 'WAITLISTED');
-- 같은 요청을 두 번 보내도(중복 탭) 예약이 한 번만 생기게
create unique index reservations_idem
  on reservations (member_id, idem_key) where idem_key is not null;
create index reservations_class_status on reservations (class_id, status, waitlist_seq);
create index reservations_member on reservations (member_id, requested_at desc);

-- REFUND의 note '폐강', '관리자 취소'는 수강권 내역 화면(server.js passHistory)이 읽는다. 문구를 바꾸지 말 것.
create table pass_ledger (
  id             bigserial primary key,
  pass_id        uuid not null references passes(id),
  type           text not null check (type in ('GRANT', 'USE', 'REFUND', 'ADJUST')),
  delta          int  not null,
  reservation_id uuid references reservations(id),
  note           text,
  created_at     timestamptz not null default now(),
  check ((type = 'GRANT' and delta > 0)
      or (type = 'USE' and delta = -1)
      or (type = 'REFUND' and delta = 1)
      or (type = 'ADJUST' and delta <> 0))
);
create index pass_ledger_pass on pass_ledger (pass_id);
-- 한 예약에 차감 1번, 환급 1번만
create unique index ledger_one_use    on pass_ledger (reservation_id) where type = 'USE';
create unique index ledger_one_refund on pass_ledger (reservation_id) where type = 'REFUND';

create view pass_balance as
  select p.id as pass_id, p.member_id, p.name, p.starts_on, p.expires_on,
         coalesce(sum(l.delta), 0)::int as remaining
  from passes p left join pass_ledger l on l.pass_id = p.id
  group by p.id;

-- 수강권 지급: 수강권 한 장과 GRANT 기록을 함께 만든다.
create function grant_pass(p_member uuid, p_name text, p_count int, p_expires date)
returns uuid language plpgsql as $$
declare v_id uuid;
begin
  insert into passes (member_id, name, expires_on) values (p_member, p_name, p_expires)
    returning id into v_id;
  insert into pass_ledger (pass_id, type, delta, note) values (v_id, 'GRANT', p_count, p_name);
  return v_id;
end $$;

-- 사용할 수 있는 수강권 한 장을 돌려준다. 만료가 가까운 것부터. 없으면 null.
-- 먼저 회원의 수강권 행을 모두 잠근 뒤(기다리던 요청은 앞 요청이 끝난 다음에 이어짐),
-- 별도 문장으로 잔여를 계산한다. 잠금과 계산을 한 문장에 쓰면 기다린 쪽이 예전 잔액을 봐서
-- 같은 회원이 마지막 1회로 두 수업을 동시에 예약할 수 있다.
create function lock_usable_pass(p_member uuid) returns uuid
language plpgsql as $$
declare v uuid;
begin
  perform 1 from passes where member_id = p_member order by id for update;
  select p.id into v from passes p
  where p.member_id = p_member
    and p.starts_on <= current_date and p.expires_on >= current_date
    and (select coalesce(sum(delta), 0) from pass_ledger l where l.pass_id = p.id) > 0
  order by p.expires_on, p.created_at
  limit 1;
  return v;
end $$;

-- 예약. 수업 행을 잠가서 정원 판정을 한 줄로 세운다.
-- 오류는 예외 메시지로 돌려준다: CLASS_NOT_FOUND, CLASS_STARTED, ALREADY_RESERVED, NO_PASS, WRONG_STUDIO
create function reserve_class(p_member uuid, p_class uuid, p_idem text default null)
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

-- 취소. 확정 예약이 취소되면 대기 1번부터 순서대로 승급한다(수강권이 없는 사람은 건너뜀).
-- p_force = true 이면 관리자 취소: 마감 시간과 상관없이 환급한다.
-- 오류: RESERVATION_NOT_FOUND, NOT_OWNER, CLASS_STARTED
create function cancel_reservation(p_member uuid, p_reservation uuid, p_force boolean default false)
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
        v_promoted := w.id;
        exit;
      end if;
    end loop;
  end if;

  return query select 'CANCELED'::text, v_refund, v_promoted;
end $$;

-- 정원을 늘렸을 때처럼 빈자리가 생기면 대기자를 순서대로 승급한다. 승급한 인원을 돌려준다.
-- 수강권이 없는 대기자는 건너뛴다.
create function fill_open_seats(p_class uuid) returns int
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
      n := n + 1;
    end if;
  end loop;
  update classes set confirmed_count = confirmed_count + n where id = c.id;
  return n;
end $$;

-- 폐강. 확정·대기 예약을 모두 취소하고, 확정 예약은 횟수를 돌려준다(시간과 상관없이).
-- 이미 폐강된 수업이면 아무것도 하지 않는다. 돌려준 인원과 취소한 대기 인원을 돌려준다.
create function cancel_class(p_class uuid)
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

  update reservations set status = 'CANCELED', waitlist_seq = null, canceled_at = now()
    where class_id = c.id and status in ('CONFIRMED', 'WAITLISTED');
  update classes set confirmed_count = 0, canceled_at = now() where id = c.id;
  return query select v_ref, v_wait;
end $$;

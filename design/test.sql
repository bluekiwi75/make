-- 예약 로직 시나리오 검증. 어긋나면 예외로 멈춘다.
\set ON_ERROR_STOP on
do $$
declare
  s uuid; a uuid; b uuid; c uuid; d uuid;
  cl uuid; cl2 uuid;
  ra record; rb record; rc record; rd record; x record;
  bal int;
  v_err text;
begin
  insert into studios(name) values ('서교점') returning id into s;
  insert into members(studio_id,name,phone) values (s,'A','01011110001') returning id into a;
  insert into members(studio_id,name,phone) values (s,'B','01011110002') returning id into b;
  insert into members(studio_id,name,phone) values (s,'C','01011110003') returning id into c;
  insert into members(studio_id,name,phone) values (s,'D-무수강권','01011110004') returning id into d;
  perform grant_pass(a,'10회권',10,current_date+90);
  perform grant_pass(b,'10회권',10,current_date+90);
  perform grant_pass(c,'1회권',1,current_date+90);

  -- 정원 2명 수업(시작 5시간 뒤, 취소 마감 120분)
  insert into classes(studio_id,name,instructor,starts_at,ends_at,capacity)
    values (s,'매트','지윤',now()+interval '5 hours',now()+interval '6 hours',2) returning id into cl;

  -- 1) A, B 확정, 횟수 차감
  select * into ra from reserve_class(a,cl,'k-a');
  select * into rb from reserve_class(b,cl,'k-b');
  assert ra.status='CONFIRMED' and rb.status='CONFIRMED', '확정 실패';
  select remaining into bal from pass_balance where member_id=a;
  assert bal=9, 'A 차감 실패';

  -- 2) 같은 멱등키로 다시 요청 -> 같은 예약, 추가 차감 없음
  select * into x from reserve_class(a,cl,'k-a');
  assert x.reservation_id=ra.reservation_id, '멱등 실패';
  select remaining into bal from pass_balance where member_id=a;
  assert bal=9, '중복 차감';

  -- 3) 같은 수업 중복 예약 거부
  begin perform reserve_class(a,cl,'k-a2'); exception when others then v_err:=sqlerrm; end;
  assert v_err='ALREADY_RESERVED', '중복 예약 허용됨';

  -- 4) 수강권 없는 회원 거부
  begin perform reserve_class(d,cl,'k-d'); exception when others then v_err:=sqlerrm; end;
  assert v_err='NO_PASS', '수강권 없는데 예약됨';

  -- 5) 정원 초과 -> C 대기 1번, 횟수 차감 없음
  select * into rc from reserve_class(c,cl,'k-c');
  assert rc.status='WAITLISTED' and rc.waitlist_position=1, '대기 실패';
  select remaining into bal from pass_balance where member_id=c;
  assert bal=1, '대기인데 차감됨';

  -- 6) A 취소(마감 전) -> 환급 + C 자동 승급 + C 차감
  select * into x from cancel_reservation(a,ra.reservation_id);
  assert x.refunded and x.promoted_reservation=rc.reservation_id, '환급/승급 실패';
  select remaining into bal from pass_balance where member_id=a; assert bal=10, 'A 환급 실패';
  select remaining into bal from pass_balance where member_id=c; assert bal=0, 'C 차감 실패';
  assert (select confirmed_count from classes where id=cl)=2, '카운터 불일치';

  -- 7) 같은 취소를 다시 눌러도 결과 같음, 이중 환급 없음
  select * into x from cancel_reservation(a,ra.reservation_id);
  select remaining into bal from pass_balance where member_id=a; assert bal=10, '이중 환급';

  -- 8) 다른 회원이 남의 예약 취소 -> 거부
  begin perform cancel_reservation(b,rc.reservation_id); exception when others then v_err:=sqlerrm; end;
  assert v_err='NOT_OWNER', '남의 예약 취소됨';

  -- 9) 마감 시간 이후 취소: 취소는 되지만 환급 없음
  insert into classes(studio_id,name,instructor,starts_at,ends_at,capacity)
    values (s,'임박','지윤',now()+interval '1 hour',now()+interval '2 hours',3) returning id into cl2;
  select * into rb from reserve_class(b,cl2,'k-b2');
  select remaining into bal from pass_balance where member_id=b; assert bal=8, 'B 차감 확인';
  select * into x from cancel_reservation(b,rb.reservation_id);
  assert not x.refunded, '마감 후 환급됨';
  select remaining into bal from pass_balance where member_id=b; assert bal=8, '마감 후 환급됨(잔액)';

  -- 10) 대기 중 수강권을 다 쓴 사람은 건너뛰고 다음 대기자를 승급
  declare e uuid; f uuid; cl3 uuid; cl4 uuid; re record; rf record; ra3 record;
  begin
    insert into members(studio_id,name,phone) values (s,'E','01011110005') returning id into e;
    insert into members(studio_id,name,phone) values (s,'F','01011110006') returning id into f;
    perform grant_pass(e,'1회권',1,current_date+90);
    perform grant_pass(f,'10회권',10,current_date+90);
    insert into classes(studio_id,name,instructor,starts_at,ends_at,capacity)
      values (s,'정원1','지윤',now()+interval '1 day',now()+interval '1 day 1 hour',1) returning id into cl3;
    insert into classes(studio_id,name,instructor,starts_at,ends_at,capacity)
      values (s,'다른수업','하나',now()+interval '2 days',now()+interval '2 days 1 hour',5) returning id into cl4;
    select * into ra3 from reserve_class(a,cl3,'k-a3');
    select * into re from reserve_class(e,cl3,'k-e3');   -- 대기 1번
    select * into rf from reserve_class(f,cl3,'k-f3');   -- 대기 2번
    assert re.waitlist_position=1 and rf.waitlist_position=2, '대기 순서';
    perform reserve_class(e,cl4,'k-e4');                  -- E가 마지막 수강권 사용
    select * into x from cancel_reservation(a,ra3.reservation_id);
    assert x.promoted_reservation=rf.reservation_id, '수강권 없는 대기자를 건너뛰지 못함';
    assert (select status from reservations where id=re.reservation_id)='WAITLISTED', 'E는 계속 대기여야 함';
  end;

  raise notice '시나리오 10개 통과';
end $$;

-- 동시성 테스트용 수업과 회원
insert into classes(studio_id,name,instructor,starts_at,ends_at,capacity)
  select id,'동시성','지윤',now()+interval '1 day',now()+interval '1 day 1 hour',3 from studios limit 1;
insert into members(studio_id,name,phone)
  select (select id from studios limit 1),'c'||g,'0102000'||lpad(g::text,4,'0') from generate_series(1,30) g;
select grant_pass(id,'10회권',10,current_date+90) from members where name like 'c%';

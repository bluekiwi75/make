-- 회원 이용 중지. 지우지 않는다(예약·수강권 기록 보존). null이면 사용 중.
alter table members add column deactivated_at timestamptz;

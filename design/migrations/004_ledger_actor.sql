-- 수강권 원장에 "누가 했는지" (관리자 지급·조정). 예약 차감·환급은 null.
alter table pass_ledger add column created_by uuid references members(id);

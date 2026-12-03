-- 스튜디오 기본값: 수업 등록 폼의 초기값, 서버의 취소 마감 기본값
alter table studios add column default_capacity int not null default 6 check (default_capacity > 0),
  add column default_cancel_cutoff_minutes int not null default 120 check (default_cancel_cutoff_minutes >= 0),
  add column default_open_days_before int check (default_open_days_before >= 0),   -- null = 등록하면 바로
  add column default_open_time time;

// 알림 한 건을 제목·본문 문장으로. 앱 화면과 (나중에) 문자 발송이 같이 쓴다.
const fmt = (iso, tz) => {
  const p = Object.fromEntries(new Intl.DateTimeFormat('ko-KR', { timeZone: tz, month: 'numeric', day: 'numeric', weekday: 'short',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(iso)).map((x) => [x.type, x.value]));
  return `${p.month}/${p.day} ${p.weekday} ${p.hour}:${p.minute}`;
};

// row: { type, data, class_name, starts_at }
export function renderNotification(row, tz = 'Asia/Seoul') {
  const when = fmt(row.starts_at, tz), cls = `${when} ${row.class_name}`, d = row.data || {};
  switch (row.type) {
    case 'PROMOTED': return { title: '대기하던 수업이 확정됐어요', body: `${cls} · 수강권 1회가 차감됐어요. 못 오시면 '내 예약'에서 취소해 주세요.` };
    case 'CLASS_CANCELED': return { title: '수업이 폐강됐어요', body: `${cls} · ${d.refunded ? '차감된 1회는 돌려드렸어요.' : '대기가 취소됐어요.'}` };
    case 'CLASS_CHANGED': return { title: '수업 시간이 바뀌었어요', body: `${row.class_name} · ${fmt(d.oldStartsAt, tz)} → ${when}. 어려우시면 '내 예약'에서 취소해 주세요.` };
    case 'ADMIN_CANCELED': return { title: '스튜디오에서 예약을 취소했어요', body: `${cls}${d.refunded ? ' · 차감된 1회는 돌려드렸어요.' : ''}` };
    default: return { title: '알림', body: cls };
  }
}

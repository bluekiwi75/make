// 예약 한 건을 iCalendar(.ics) 문서로. 일회성 추가라 이후 변경·취소는 반영되지 않는다.
const esc = (s) => String(s ?? '').replace(/\\/g, '\\\\').replace(/;/g, '\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');
const utc = (d) => new Date(d).toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
// 75옥텟 넘는 줄은 접는다(RFC 5545 3.1). 한글이 잘리지 않도록 문자 단위로 센다.
function fold(line) {
  const out = []; let cur = ''; let bytes = 0;
  for (const ch of line) {
    const n = Buffer.byteLength(ch);
    if (bytes + n > (out.length ? 74 : 75)) { out.push(cur); cur = ''; bytes = 0; }
    cur += ch; bytes += n;
  }
  out.push(cur);
  return out.join('\r\n ');
}
export function reservationIcs({ reservationId, className, instructor, studioName, startsAt, endsAt }) {
  return [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//studiomate//reservation//KO', 'CALSCALE:GREGORIAN', 'METHOD:PUBLISH',
    'BEGIN:VEVENT',
    `UID:${reservationId}@studiomate`, `DTSTAMP:${utc(Date.now())}`,
    `DTSTART:${utc(startsAt)}`, `DTEND:${utc(endsAt)}`,
    `SUMMARY:${esc(`${className} (${instructor})`)}`, `LOCATION:${esc(studioName)}`,
    'BEGIN:VALARM', 'ACTION:DISPLAY', `DESCRIPTION:${esc(className)}`, 'TRIGGER:-PT1H', 'END:VALARM',
    'END:VEVENT', 'END:VCALENDAR',
  ].map(fold).join('\r\n') + '\r\n';
}

// DB 함수가 던지는 오류 메시지 → HTTP 응답
export const ERRORS = {
  CLASS_NOT_FOUND:       [404, '수업을 찾을 수 없어요'],
  CLASS_STARTED:         [409, '이미 시작한 수업이에요'],
  CLASS_CANCELED:        [409, '폐강된 수업이에요'],
  NOT_OPEN_YET:          [409, '아직 예약이 열리지 않았어요'],
  BALANCE_BELOW_ZERO:    [409, '남은 횟수보다 많이 뺄 수 없어요'],
  MEMBER_DEACTIVATED:    [409, '이용 중지된 회원이에요. 먼저 "다시 사용"을 눌러 주세요'],
  ATTENDANCE_TOO_EARLY:  [409, '수업 시작 30분 전부터 체크할 수 있어요'],
  ALREADY_RESERVED:      [409, '이미 예약한 수업이에요'],
  NO_PASS:               [402, '사용할 수 있는 수강권이 없어요'],
  WRONG_STUDIO:          [403, '다른 스튜디오의 수업이에요'],
  NOT_OWNER:             [403, '내 예약이 아니에요'],
  RESERVATION_NOT_FOUND: [404, '예약을 찾을 수 없어요'],
  UNAUTHORIZED:          [401, '로그인이 필요해요'],
  FORBIDDEN:             [403, '권한이 없어요'],
  BAD_REQUEST:           [400, '요청 내용을 확인해 주세요'],
  NOT_FOUND:             [404, '찾을 수 없어요'],
  CAPACITY_BELOW_CONFIRMED: [409, '확정된 인원보다 정원을 줄일 수 없어요'],
  OTP_NOT_CONFIGURED:    [501, '문자 인증이 아직 설정되지 않았어요'],
  BAD_CODE:              [401, '인증번호가 맞지 않거나 만료됐어요. 스튜디오에 다시 요청해 주세요'],
  SIGNUP_DISABLED:       [403, '스튜디오에서 등록한 뒤 받은 인증번호로 로그인해 주세요'],
  TOO_MANY_ATTEMPTS:     [429, '시도가 너무 많아요. 잠시 후 다시 해 주세요'],
  ADMIN_CODE_VIA_CLI:    [403, '관리자 인증번호는 운영자에게 요청해 주세요'],
  PHONE_TAKEN:           [409, '이미 가입된 번호예요'],
  NO_MEMBER:             [404, '가입된 번호가 아니에요'],
};

export class ApiError extends Error {
  constructor(code, extra) { super(code); this.code = code; this.extra = extra; }
}

export function toResponse(err) {
  const code = ERRORS[err?.message] ? err.message : null;
  if (code) return { status: ERRORS[code][0], body: { code, message: ERRORS[code][1], ...(err.extra || {}) } };
  return { status: 500, body: { code: 'INTERNAL', message: '잠시 후 다시 시도해 주세요' } };
}

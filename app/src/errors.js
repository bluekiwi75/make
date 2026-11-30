// DB 함수가 던지는 오류 메시지 → HTTP 응답
export const ERRORS = {
  CLASS_NOT_FOUND:       [404, '수업을 찾을 수 없어요'],
  CLASS_STARTED:         [409, '이미 시작한 수업이에요'],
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
  BAD_CODE:              [401, '인증번호가 맞지 않아요'],
  PHONE_TAKEN:           [409, '이미 가입된 번호예요'],
  NO_MEMBER:             [404, '가입된 번호가 아니에요'],
};

export class ApiError extends Error {
  constructor(code, extra) { super(code); this.code = code; this.extra = extra; }
}

export function toResponse(err) {
  const code = ERRORS[err?.message] ? err.message : (ERRORS[err?.code] ? err.code : null);
  if (code) return { status: ERRORS[code][0], body: { code, message: ERRORS[code][1], ...(err.extra || {}) } };
  return { status: 500, body: { code: 'INTERNAL', message: '잠시 후 다시 시도해 주세요' } };
}

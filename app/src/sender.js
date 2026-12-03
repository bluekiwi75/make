// 문자 발송기. SMS_PROVIDER 로 고른다.
//   none(기본): 보내지 않는다. 발송함이 돌지 않고 sms 로그인도 쓸 수 없다.
//   console:    서버 로그에 찍는다(번호 뒤 4자리, 인증번호는 가림). 연동 전 시험용.
//
// 업체 붙이는 법(파일 하나):
//   1. src/senders/<업체>.js 에 `export default (env) => ({ name: '<업체>', async send({ to, text, kind }) { ... } })` 작성.
//      to 는 숫자만 있는 번호(01012345678), text 는 완성된 본문, kind 는 'code' | 'notice'.
//   2. 실패하면 throw 한다(발송함이 다음 주기에 다시 보낸다. 인증번호는 회원이 다시 요청).
//   3. 아래 PROVIDERS 에 한 줄 추가: '<업체>': () => import('./senders/<업체>.js')
//   4. 키는 환경변수로(SMS_API_KEY 등). render.yaml 에 sync:false 로 추가하고 대시보드에서 입력.
//   5. 발신번호 사전 등록, 080 수신거부, 광고 문구 규칙은 업체 계약 때 확인.
const PROVIDERS = {};

const mask = (to) => '*' + String(to).slice(-4);
const hideCode = (text) => String(text).replace(/\d{6}/g, '******');

export async function createSender(env = process.env) {
  const name = env.SMS_PROVIDER || 'none';
  if (name === 'none') return { name, async send() { throw new Error('SMS_PROVIDER=none'); } };
  if (name === 'console') return { name, async send({ to, text, kind }) { console.log(`[sms:${kind}] ${mask(to)} ${hideCode(text)}`); } };
  if (PROVIDERS[name]) return (await PROVIDERS[name]()).default(env);
  throw new Error(`알 수 없는 SMS_PROVIDER: ${name}`);
}

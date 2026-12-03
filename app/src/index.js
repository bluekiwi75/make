import pg from 'pg';
import { randomBytes } from 'node:crypto';
import { createServer } from './server.js';

const env = process.env;
const { DATABASE_URL, PORT = '3000', SECRET, STUDIO_TZ = 'Asia/Seoul' } = env;
// AUTH_MODE: off | dev | admin_code | sms   (OTP_MODE=dev 는 예전 이름)
const AUTH_MODE = env.AUTH_MODE || (env.OTP_MODE === 'dev' ? 'dev' : 'off');
const prod = env.NODE_ENV === 'production';

if (!DATABASE_URL) { console.error('DATABASE_URL 이 필요합니다.'); process.exit(1); }
if (prod && !SECRET) { console.error('운영에서는 SECRET 이 필요합니다.'); process.exit(1); }
if (prod && AUTH_MODE === 'dev') { console.error('운영에서는 AUTH_MODE=dev 를 쓸 수 없습니다(누구나 000000 으로 로그인됨).'); process.exit(1); }
if (AUTH_MODE === 'admin_code' && !SECRET) { console.error('AUTH_MODE=admin_code 는 SECRET 이 필요합니다(재시작해도 인증번호가 유지되도록).'); process.exit(1); }
if (!SECRET) console.warn('SECRET 이 없어 임시 키를 만듭니다. 재시작하면 로그인이 풀립니다.');

const pool = new pg.Pool({ connectionString: DATABASE_URL, max: 10 });
createServer(pool, { secret: SECRET || randomBytes(32).toString('hex'), authMode: AUTH_MODE, tz: STUDIO_TZ,
  trustProxy: env.TRUST_PROXY === '1' })
  .listen(Number(PORT), () => console.log(`http://localhost:${PORT}  (auth: ${AUTH_MODE})`));

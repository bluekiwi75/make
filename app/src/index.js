import pg from 'pg';
import { randomBytes } from 'node:crypto';
import { createServer } from './server.js';

const { DATABASE_URL, PORT = '3000', SECRET, OTP_MODE = 'off', STUDIO_TZ = 'Asia/Seoul' } = process.env;
if (!DATABASE_URL) { console.error('DATABASE_URL 이 필요합니다.'); process.exit(1); }
if (!SECRET && process.env.NODE_ENV === 'production') { console.error('운영에서는 SECRET 이 필요합니다.'); process.exit(1); }
if (!SECRET) console.warn('SECRET 이 없어 임시 키를 만듭니다. 재시작하면 로그인이 풀립니다.');

const pool = new pg.Pool({ connectionString: DATABASE_URL, max: 10 });
createServer(pool, { secret: SECRET || randomBytes(32).toString('hex'), otpMode: OTP_MODE, tz: STUDIO_TZ })
  .listen(Number(PORT), () => console.log(`http://localhost:${PORT}  (otp: ${OTP_MODE})`));

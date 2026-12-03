import pg from 'pg';
import { randomBytes } from 'node:crypto';
import { createServer } from './server.js';
import { ensureSchema } from './migrate.js';
import { createSender } from './sender.js';
import { startOutbox } from './outbox.js';

const env = process.env;
const { DATABASE_URL, PORT = '3000', SECRET, STUDIO_TZ = 'Asia/Seoul' } = env;
// AUTH_MODE: off | dev | admin_code | sms   (OTP_MODE=dev 는 예전 이름)
const AUTH_MODE = env.AUTH_MODE || (env.OTP_MODE === 'dev' ? 'dev' : 'off');
const prod = env.NODE_ENV === 'production';

if (!DATABASE_URL) { console.error('DATABASE_URL 이 필요합니다.'); process.exit(1); }
if (prod && !SECRET) { console.error('운영에서는 SECRET 이 필요합니다.'); process.exit(1); }
if (prod && AUTH_MODE === 'dev') { console.error('운영에서는 AUTH_MODE=dev 를 쓸 수 없습니다(누구나 000000 으로 로그인됨).'); process.exit(1); }
if (AUTH_MODE === 'admin_code' && !SECRET) { console.error('AUTH_MODE=admin_code 는 SECRET 이 필요합니다(재시작해도 인증번호가 유지되도록).'); process.exit(1); }
if (env.OPS_TOKEN && env.OPS_TOKEN.length < 24) { console.error('OPS_TOKEN 은 24자 이상이어야 합니다.'); process.exit(1); }
if (!SECRET) console.warn('SECRET 이 없어 임시 키를 만듭니다. 재시작하면 로그인이 풀립니다.');

const pool = new pg.Pool({ connectionString: DATABASE_URL, max: 10 });
// 날짜 계산(수강권 만료일 등)이 한국 날짜 기준이 되도록 연결마다 시간대를 고정
pool.on('connect', (c) => { c.query(`set timezone to '${STUDIO_TZ.replace(/'/g, '')}'`).catch(() => {}); });

const sender = await createSender(env);
if (AUTH_MODE === 'sms' && sender.name === 'none') { console.error('AUTH_MODE=sms 는 SMS_PROVIDER 가 필요합니다(none 이 아닌 값).'); process.exit(1); }

await ensureSchema(pool);
if (sender.name !== 'none') startOutbox(pool, sender, STUDIO_TZ);

createServer(pool, { secret: SECRET || randomBytes(32).toString('hex'), authMode: AUTH_MODE, tz: STUDIO_TZ,
  trustProxy: Number(env.TRUST_PROXY) || 0, opsToken: env.OPS_TOKEN || '', alertWebhook: env.ALERT_WEBHOOK_URL || '', sender,
  info: { operator: env.OPERATOR_NAME, contact: env.OPERATOR_CONTACT, dataRegion: env.DATA_REGION } })
  .listen(Number(PORT), () => console.log(`http://localhost:${PORT}  (auth: ${AUTH_MODE}, sms: ${sender.name})`));

// 발송함: 아직 안 보낸 알림(notifications.sent_at is null)을 문자로 보낸다.
// 1시간이 지난 알림은 늦은 안내가 되므로 포기한다. 여러 서버가 돌아도 skip locked 로 한 번만 보낸다.
import { renderNotification } from './notify.js';

export async function drainOutbox(pool, sender, tz = 'Asia/Seoul', { limit = 20 } = {}) {
  const c = await pool.connect();
  let sent = 0, failed = 0;
  try {
    await c.query('begin');
    const { rows } = await c.query(`
      select n.id, n.type, n.data, m.phone, cl.name as class_name, cl.starts_at
      from notifications n join members m on m.id = n.member_id left join classes cl on cl.id = n.class_id
      where n.sent_at is null and n.created_at > now() - interval '1 hour' and m.deactivated_at is null
      order by n.id limit $1 for update of n skip locked`, [limit]);
    for (const r of rows) {
      const { title, body } = renderNotification(r, tz);
      try {
        await sender.send({ to: r.phone, text: `[스튜디오메이트] ${title}\n${body}`, kind: 'notice' });
        await c.query('update notifications set sent_at = now() where id = $1', [r.id]); sent++;
      } catch { failed++; }
    }
    await c.query('commit');
  } catch (e) { await c.query('rollback').catch(() => {}); throw e; }
  finally { c.release(); }
  return { sent, failed };
}

export function startOutbox(pool, sender, tz, everyMs = 30e3) {
  const tick = () => drainOutbox(pool, sender, tz).catch((e) => console.error('outbox', e.message));
  return setInterval(tick, everyMs);
}

// 마켓데스크 계정 비밀번호 바꾸기(또는 새 계정 만들기). 운영 서버에서 mydesk 계정으로 직접 실행합니다.
// 사용: node set-password.mjs <data폴더> <아이디> [사업자번호 표시이름]
//   예) sudo -u mydesk node /srv/MYPRO/mydesk/set-password.mjs /srv/MYPRO/mydesk/data adming
// 비밀번호는 화면에 보이지 않게 두 번 입력받고, accounts.json 에는 scrypt 해시만 저장합니다.
import { readFileSync, writeFileSync, renameSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { hashPassword } from '../auth.mjs';

export function applyPassword(accounts, id, password, extra = {}) {
  if (!/^[A-Za-z0-9._-]{3,40}$/.test(id)) throw new Error('아이디는 영문·숫자 3~40자로 해 주세요.');
  if (String(password).length < 10) throw new Error('비밀번호는 10자 이상으로 해 주세요.');
  const list = accounts.map(a => ({ ...a }));
  const found = list.find(a => a.id === id);
  if (!found && !extra.business) throw new Error('없는 아이디입니다. 새 계정은 사업자번호와 이름을 함께 주세요.');
  if (!found && list.some(a => a.business === extra.business)) throw new Error('그 사업자에는 이미 계정이 있습니다.');
  const { salt, hash } = hashPassword(password);
  if (found) Object.assign(found, { salt, hash });
  else list.push({ id, business: extra.business, name: extra.name || id, salt, hash });
  return list;
}

function ask(prompt) {
  return new Promise((resolve, reject) => {
    const input = process.stdin;
    if (!input.isTTY) return reject(new Error('터미널에서 직접 실행해 주세요(입력이 화면에 보이지 않게 받습니다).'));
    process.stdout.write(prompt);
    input.setRawMode(true); input.resume(); input.setEncoding('utf8');
    let value = '';
    const onData = chunk => {
      for (const ch of chunk) {
        if (ch === '\r' || ch === '\n') { input.setRawMode(false); input.pause(); input.off('data', onData); process.stdout.write('\n'); return resolve(value); }
        if (ch === '\u0003') { input.setRawMode(false); process.stdout.write('\n'); process.exit(130); }
        if (ch === '\u007f' || ch === '\b') value = value.slice(0, -1); else value += ch;
      }
    };
    input.on('data', onData);
  });
}

if (import.meta.url === new URL(process.argv[1], 'file:').href || process.argv[1]?.endsWith('set-password.mjs')) {
  const [dataDir, id, business, ...nameParts] = process.argv.slice(2);
  if (!dataDir || !id) { console.error('사용: node set-password.mjs <data폴더> <아이디> [사업자번호 표시이름]'); process.exit(2); }
  const file = join(dataDir, 'accounts.json');
  try {
    const current = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8')).accounts || [] : [];
    const first = await ask('새 비밀번호: ');
    const second = await ask('한 번 더: ');
    if (first !== second) throw new Error('두 번 입력한 비밀번호가 다릅니다.');
    const next = applyPassword(current, id, first, business ? { business, name: nameParts.join(' ') } : {});
    writeFileSync(file + '.tmp', JSON.stringify({ accounts: next }, null, 2), { mode: 0o600 });
    renameSync(file + '.tmp', file);
    console.log('저장했습니다: ' + id + ' (다음 로그인부터 새 비밀번호)');
  } catch (error) { console.error(error.message); process.exit(1); }
}

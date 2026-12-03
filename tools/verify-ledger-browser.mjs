const task=await taskSpace('마켓데스크 거래처 외상장부 확인');
const page=task.page('ledger');
await page.goto('https://mydesk.wizhome.co.kr/#creditLedger');
console.log('SPACE',task.spaceId);
console.log(await page.snapshot());

import { randomUUID } from 'node:crypto';
const url='http://127.0.0.1:8788/api/state?business=1';
const current=await (await fetch(url)).json();
const records=current.data.officeRecords||[];
const requested=['김포','해목','다온','세움','지비','기타'];
const existing=new Set(records.filter(row=>row.type==='suppliers').map(row=>row.name.trim()));
const added=requested.filter(name=>!existing.has(name));
current.data.officeRecords=[...records,...added.map(name=>({id:randomUUID(),type:'suppliers',name,detail:'',note:''}))];
if(added.length){
  const response=await fetch(url,{method:'PUT',headers:{'content-type':'application/json',origin:'http://127.0.0.1:8788'},body:JSON.stringify({rev:current.rev,data:current.data})});
  if(!response.ok)throw Error(`저장 실패 (${response.status}): ${await response.text()}`);
}
const saved=await (await fetch(url)).json();
const names=saved.data.officeRecords.filter(row=>row.type==='suppliers').map(row=>row.name);
if(!requested.every(name=>names.includes(name)))throw Error('거래처 저장 확인 실패');
console.log(JSON.stringify({added,saved:requested}));

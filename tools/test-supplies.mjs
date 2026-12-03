import {spawn} from 'node:child_process';
import {copyFileSync,rmSync,mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {randomUUID} from 'node:crypto';
const dir=mkdtempSync(join(tmpdir(),'marketdesk-supplies-'));
const db=join(dir,'test.sqlite3');
copyFileSync('test-server.sqlite3',db);
const child=spawn(process.execPath,['server-node.mjs'],{env:{...process.env,MARKETDESK_DB:db,MARKETDESK_FILES:join(dir,'files'),MARKETDESK_PORT:'18793'},stdio:['ignore','pipe','pipe']});
try{
 await new Promise((resolve,reject)=>{child.stdout.once('data',resolve);child.once('exit',()=>reject(Error('server stopped')))});
 const origin='http://127.0.0.1:18793',url=origin+'/api/state?business=1';
 const state=await (await fetch(url)).json();
 const record={id:randomUUID(),date:'2026-11-28',supplier:'김포',name:'시험용 포장재',type:'supplies',unit:'개',qty:10,price:100,vat:100,memo:'',paymentStatus:'unpaid'};
 state.data.purchases=[...state.data.purchases,record];
 const result=await fetch(url,{method:'PUT',headers:{origin,'content-type':'application/json'},body:JSON.stringify({rev:state.rev,data:state.data})});
 if(!result.ok)throw Error(`save failed: ${result.status} ${await result.text()}`);
 const saved=await (await fetch(url)).json();
 if(!saved.data.purchases.some(row=>row.id===record.id&&row.type==='supplies'&&row.vat===100))throw Error('saved record missing');
 console.log('Supplies purchase save and reload passed');
}finally{child.kill(); await new Promise(resolve=>child.once('exit',resolve));rmSync(dir,{recursive:true,force:true});}

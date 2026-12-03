import { createServer } from 'node:http';
import { DatabaseSync } from 'node:sqlite';
import { mkdir, readFile, writeFile, stat } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import worker from './dist/server/index.js';
import { createAuth, loginPage } from './auth.mjs';

const dbPath=process.env.MARKETDESK_DB;
const bucketPath=process.env.MARKETDESK_FILES;
if (!dbPath || !bucketPath) throw new Error('MARKETDESK_DB and MARKETDESK_FILES are required');
const db=new DatabaseSync(dbPath);
db.exec('PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;');
const statement=(sql,args=[])=>({
  bind(...values){return statement(sql,values)},
  async first(){return db.prepare(sql).get(...args)??null},
  async all(){return {results:db.prepare(sql).all(...args)}},
  run(){return {meta:{changes:Number(db.prepare(sql).run(...args).changes)}}}
});
const DB={prepare:sql=>statement(sql),async batch(ops){db.exec('BEGIN IMMEDIATE');try{const result=[];for(const op of ops)result.push(op.run());db.exec('COMMIT');return result}catch(e){db.exec('ROLLBACK');throw e}}};
await mkdir(bucketPath,{recursive:true,mode:0o700});
const bucketFile=key=>join(bucketPath,createHash('sha256').update(key).digest('hex')+'.json');
async function fileRead(key){try{const o=JSON.parse(await readFile(bucketFile(key),'utf8'));return {size:Buffer.from(o.data,'base64').length,httpMetadata:o.httpMetadata,customMetadata:o.customMetadata,body:Buffer.from(o.data,'base64')}}catch(e){if(e.code==='ENOENT')return null;throw e}}
const BUCKET={head:fileRead,get:fileRead,async put(key,bytes,options){const p=bucketFile(key);try{await writeFile(p,JSON.stringify({data:Buffer.from(bytes).toString('base64'),httpMetadata:options.httpMetadata,customMetadata:options.customMetadata}),{flag:'wx',mode:0o600});return {key}}catch(e){if(e.code==='EEXIST')return null;throw e}}};
const env={DB,BUCKET,MARKET_CONNECTION_KEY:process.env.MARKET_CONNECTION_KEY,DELETE_PIN:process.env.MARKETDESK_DELETE_PIN||''};
const port=Number(process.env.MARKETDESK_PORT||8788);
const authDir=process.env.MARKETDESK_DATA||dirname(dbPath);
const auth=createAuth(authDir);
const securityHeaders={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer'};
const sendJson=(res,status,body,extra={})=>{res.writeHead(status,{'Content-Type':'application/json; charset=utf-8',...securityHeaders,...extra});res.end(JSON.stringify(body))};
createServer(async(req,res)=>{try{
  // 로그인 전 요청은 본문을 4KB까지만 받는다(로그인 요청 크기면 충분). 로그인 뒤에는 60MB까지.
  const preAuth=!existsSync(join(authDir,'auth.off'))&&!auth.sessionFrom(req.headers.cookie);
  const maxBody=preAuth?4096:60000000;
  if(Number(req.headers['content-length']||0)>maxBody){res.writeHead(413).end();req.destroy();return}
  const chunks=[];let size=0;for await(const chunk of req){size+=chunk.length;if(size>maxBody){res.writeHead(413).end();req.destroy();return}chunks.push(chunk)}
  const host=req.headers.host;if(!host||!/^[a-zA-Z0-9.\-\[\]:]+$/.test(host)){res.writeHead(400).end();return}
  const headers=new Headers();for(const [k,v] of Object.entries(req.headers))if(v!==undefined)headers.set(k,Array.isArray(v)?v.join(', '):String(v));
  headers.set('oai-authenticated-user-id','mydesk-owner');
  const protocol=req.headers['x-forwarded-proto']==='https'?'https':'http';
  const url=new URL(req.url,protocol+'://'+host);
  const secure=protocol==='https';
  // 앞단 nginx 가 넣는 X-Real-IP(실제 접속 주소)만 믿는다. X-Forwarded-For 는 접속자가 꾸밀 수 있어 쓰지 않는다.
  const ip=String(req.headers['x-real-ip']||req.socket.remoteAddress||'').trim();
  const sameOrigin=()=>!req.headers.origin||req.headers.origin===url.origin;
  // 시험 서버: 데이터 폴더에 auth.off 파일이 있으면 로그인 없이 열립니다(파일을 지우면 다시 로그인).
  const authOff=existsSync(join(authDir,'auth.off'));
  const session=authOff?{id:'open',business:null,name:'로그인 없음'}:auth.sessionFrom(req.headers.cookie);
  if(url.pathname==='/api/login'&&req.method==='POST'){
    if(!sameOrigin())return sendJson(res,403,{error:'요청 출처를 확인해 주세요.'});
    let input;try{input=JSON.parse(Buffer.concat(chunks).toString('utf8'))}catch{input=null}
    const id=String(input?.id??'').trim().slice(0,60),password=String(input?.password??'').slice(0,200);
    const wait=auth.lockedFor(id,ip);
    if(wait)return sendJson(res,429,{error:'로그인 시도가 너무 많습니다. '+wait+'분 뒤에 다시 시도해 주세요.'});
    const account=id&&password?auth.verify(id,password):null;
    if(!account){auth.recordFail(id,ip);return sendJson(res,401,{error:'아이디 또는 비밀번호가 맞지 않습니다.'})}
    auth.clearFails(id,ip);
    return sendJson(res,200,{ok:true,business:account.business},{'Set-Cookie':auth.setCookie(account,secure)});
  }
  if(url.pathname==='/api/logout'&&req.method==='POST'){
    if(!sameOrigin())return sendJson(res,403,{error:'요청 출처를 확인해 주세요.'});
    return sendJson(res,200,{ok:true},{'Set-Cookie':auth.clearCookie(secure)});
  }
  if(!session){
    if(url.pathname.startsWith('/api/'))return sendJson(res,401,{error:'로그인이 필요합니다.'});
    res.writeHead(200,{'Content-Type':'text/html; charset=utf-8',...securityHeaders});
    res.end(req.method==='HEAD'?undefined:loginPage);return;
  }
  if(url.pathname==='/api/me')return sendJson(res,200,{id:session.id,business:session.business,name:session.name});
  if(url.pathname.startsWith('/api/')){
    // 계정은 자기 사업자 자료만 볼 수 있습니다. 사업자 값이 없으면 계정의 사업자로 채웁니다.
    const asked=url.searchParams.get('business');
    if(session.business===null){/* 로그인 없음: 사업자 제한 없음 */}
    else if(asked!==null&&asked!==session.business)return sendJson(res,403,{error:'이 계정은 다른 사업자 자료를 볼 수 없습니다.'});
    else if(asked===null)url.searchParams.set('business',session.business);
  }
  const init={method:req.method,headers};if(!['GET','HEAD'].includes(req.method))init.body=Buffer.concat(chunks);
  const result=await worker.fetch(new Request(url,init),env);
  res.writeHead(result.status,Object.fromEntries(result.headers));res.end(Buffer.from(await result.arrayBuffer()));
}catch(e){console.error(e);if(!res.headersSent)res.writeHead(500);res.end('Internal error')}}).listen(port,'127.0.0.1',()=>console.log('MarketDesk loopback port '+port));

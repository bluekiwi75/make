const $ = (id) => document.getElementById(id);
const esc = (value = "") => String(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = new Intl.NumberFormat("ko-KR");
const won = n => fmt.format(n) + "원";
const day = () => new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Seoul"}).format(new Date());
const channels = ["쿠팡","네이버","11번가","옥션","지마켓","올웨이즈","올레즈","기타"];
const states = ["신규","포장중","발송완료","취소","반품"];
const tabs = {
  home:["대시보드","M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z"],
  orders:["통합 주문","M5 4h14v17H5z M8 8h8 M8 12h8 M8 16h5"],
  ship:["배송·송장","M2 5h13v12H2z M15 9h4l3 4v4h-7 M6 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4z M18 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"],
  stock:["상품순익 / 재고","M3 7l9-4 9 4v10l-9 4-9-4z M3 7l9 4 9-4 M12 11v10"],
  profit:["판매 손익","M3 4v17h18 M7 16l5-5 4 2 5-7"],
  purchases:["사입관리","M3 4h3l3 11h10l2-8H7 M10 20h1 M17 20h1"],
  salesManagement:["매출 관리"],
  purchaseOrders:["발주 관리"],
  recipes:["제품 레시피"],
  production:["생산관리","M3 21V9l6 3V7l6 3V3h4l2 18H3z M7 16h2 M13 16h2"],
  statistics:["통계관리","M3 3v18h18 M7 16v-4 M12 16V8 M17 16V5"],
  setup:["판매처 설정","M10 13a4 4 0 0 0 6 0l4-4a4 4 0 1 0-6-6l-2 2 M14 11a4 4 0 0 0-6 0l-4 4a4 4 0 1 0 6 6l2-2"]
};
const icon = d => '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="'+d+'"/></svg>';
let store = {orders:[],products:[]}, rev = 0, ready = false, busy = false;
const defaultNames = {"1":"해목","2":"지비","3":"레이온"};
let names = {...defaultNames}, business = "2", switching = false, allowedBusiness = "";
try { const saved=sessionStorage.getItem("market-business"); if(saved&&Object.hasOwn(defaultNames,saved)) business=saved; } catch {}
const linkedBusiness=new URLSearchParams(location.search).get("business");
if(Object.hasOwn(defaultNames,linkedBusiness))business=linkedBusiness;
let filter = {q:"",channel:"",status:""};
let demo = false;
let demoStores = {};
const marketNames={coupang:"쿠팡 Wing",naver:"네이버 스마트스토어",eleven:"11번가",auction:"옥션",gmarket:"지마켓"};
let marketConnections={}, marketLoaded=false, marketLoading=false, marketError="";
let toastTimer;
const rangeByPage = {};
function dateRange(view) {
  // 지비: 전체 기간(빈 값) 없이 항상 이번 달이 기본으로 선택됩니다.
  if (business==="2" && rangeByPage[view] && (!rangeByPage[view].start || !rangeByPage[view].end)) delete rangeByPage[view];
  if (!rangeByPage[view]) {
    const today = day();
    rangeByPage[view] = {start: today.slice(0, 7) + "-01", end: today};
  }
  return rangeByPage[view];
}
function periodOrders(view) {
  if(Object.hasOwn(tasks,view))return store.orders;
  const {start, end} = dateRange(view);
  return store.orders.filter(o => (!start || o.date >= start) && (!end || o.date <= end));
}
// 지비: 이전달·다음달 버튼. 현재 시작일이 속한 달을 기준으로 한 달씩 옮기고, 끝은 그 달 말일(이번 달이면 오늘)로 둡니다.
function monthRange(startIso,delta){
  const base=(startIso||day()).slice(0,7)+"-01";
  const first=shiftDate(base,0,delta);
  const nextFirst=shiftDate(first,0,1);
  const last=shiftDate(nextFirst,-1);
  const today=day();
  if(first>today)return null;
  return {start:first,end:last>today?today:last};
}
function monthButtons(action){
  return '<button type="button" data-action="'+action+'" data-delta="-1">이전달</button><button type="button" data-action="'+action+'" data-delta="1">다음달</button>';
}function rangeControl(view) {
  const {start, end} = dateRange(view);
  return '<form class="range-filter" id="period-form">'+(business==="2"?"":'<strong>조회 기간 · '+(view==="purchases"?"매입일":view==="stockHistory"?"입고일":view==="production"?"생산일":"주문일")+'</strong>') +
    '<label><input type="date" name="start" aria-label="시작일" value="' + esc(start) + '"></label><span>~</span>' +
    '<label><input type="date" name="end" aria-label="종료일" value="' + esc(end) + '"></label>' +
    (business==="2"?"":'<button type="submit" class="primary">조회</button>') + btn("1주일","range-preset").replace('<button','<button data-preset="1주"') + btn("1개월","range-preset").replace('<button','<button data-preset="1개월"') + btn("3개월","range-preset").replace('<button','<button data-preset="3개월"') + btn("6개월","range-preset").replace('<button','<button data-preset="6개월"') + (business==="2"?monthButtons("range-month")+'<button type="submit" class="primary">조회</button>':btn("전체 기간","all-dates")) + '</form>';
}
function readPeriod(form) {
  if (!form.reportValidity()) return;
  const {start, end} = form.elements;
  if (start.value && end.value && start.value > end.value) {
    notify("종료일을 시작일과 같거나 이후로 선택해 주세요.");
    end.focus();
    return;
  }
  return {start:start.value, end:end.value};
}
const tasks={collect:["주문수집",tabs.orders[1]],export:["인쇄파일 내보내기",tabs.profit[1]],printFolder:["폴더 설정","M3 6h7l2 2h9v11H3z"],invoices:["송장번호 가져오기",tabs.ship[1]],dispatch:["송장번호 전송",tabs.ship[1]]};
const queues={
 results:["수집 결과확인",o=>!!o.market||(flowActive()&&o.flow==="수집")],
 bundles:["묶음누락 점검",o=>!o.tracking&&["신규","포장중"].includes(o.status)&&store.orders.some(other=>other.id!==o.id&&other.channel===o.channel&&other.number===o.number)],
 notes:["배송메모 점검",o=>!!o.deliveryMemo],
 matching:["상품매칭",o=>!o.sku], searchOrders:["찾아 바꾸기",()=>true],
 waitingPrint:["인쇄대기 목록",o=>flowActive()&&o.flow?o.flow==="확인"&&!o.tracking:!o.tracking&&["신규","포장중"].includes(o.status)],
 waitingShip:["발송대기 목록",o=>!!o.tracking&&["신규","포장중"].includes(o.status)],
 cancelled:["취소주문체크...",o=>["취소","반품"].includes(o.status)],
 shippingWork:["발송처리",o=>!!o.carrier&&!!o.tracking&&["신규","포장중"].includes(o.status)],
 completed:["발송완료 목록",o=>o.status==="발송완료"]
};
for(const [id,[name]] of Object.entries(queues))tasks[id]=[name,tabs.orders[1]];
const sidebarTasks=["collect","export","invoices","dispatch"];
const taskGroups=[
  ["1. 주문수집",["collect","results","bundles","notes","matching","searchOrders"],"waitingPrint"],
  ["2. 송장인쇄",["export","invoices"],"waitingShip"],
  ["3. 상품발송",["cancelled","shippingWork","dispatch"],"completed"]
];
// 목록 행: 켜진 지비에서는 처리할 주문(수집·취소요청·출고후취소)을 위로 올린다. 검색칸과 함께 쓴다.
function queueRows(id,q=""){
  let rows=sorted(periodOrders(id).filter(queues[id][1]));
  if(q)rows=rows.filter(o=>[o.number,o.name,o.channel,o.tracking,o.sku,o.deliveryMemo].some(v=>String(v||"").toLowerCase().includes(q)));
  if(flowActive()&&id==="results")rows=[...rows.filter(o=>o.flow==="수집"),...rows.filter(o=>o.flow!=="수집")];
  if(flowActive()&&id==="cancelled")rows=[...rows.filter(o=>flowPending.includes(o.flow)),...rows.filter(o=>!flowPending.includes(o.flow))];
  return rows;
}
function flowWaitNote(){
  if(!flowActive())return "";
  const k=store.orders.filter(o=>o.flow==="수집"&&!o.tracking).length;
  return k?'<div class="note">주문확인 전(수집) '+fmt.format(k)+'건은 인쇄대기 목록에 나오지 않습니다. <a href="#results">수집 결과확인</a>에서 주문확인해 주세요.</div>':"";
}
function queueView(id){
 const [title]=queues[id],on=flowActive(),rows=queueRows(id);
 const actions=id==="shippingWork"?btn("선택 발송처리","complete-selected",true):
   on&&id==="results"?btn("선택 주문확인","flow-confirm",true):
   on&&id==="cancelled"?btn("선택 취소 승인","flow-approve",true)+btn("선택 취소 거절","flow-reject")+btn("선택 회수 확인","flow-returned"):"";
 const waiting=on&&id==="results"?rows.filter(o=>o.flow==="수집").length:on&&id==="cancelled"?rows.filter(o=>flowPending.includes(o.flow)).length:null;
 const heading=waiting===null?title+' · '+rows.length+'건':(id==="results"?title+' · 주문확인 대기 ':'취소주문체크 · 처리 대기 ')+fmt.format(waiting)+'건 / 전체 '+fmt.format(rows.length)+'건';
 const note=!on?"":id==="results"?'<div class="note">수집 상태 주문을 선택해 주문확인하면 인쇄대기 목록으로 넘어갑니다. SKU가 연결되지 않은 API 주문은 <a href="#matching">상품매칭</a> 후 확인할 수 있습니다.</div>':
   id==="cancelled"?'<div class="note">취소요청은 승인(취소 확정) 또는 거절(주문 계속 진행)을 선택하세요. 출고후취소는 반품이 돌아오면 회수 확인을 누르세요.</div>':
   id==="waitingPrint"?flowWaitNote():"";
 const descriptions={bundles:"같은 판매처·주문번호에서 송장이 없는 상품을 점검합니다.",searchOrders:"상품명과 배송메모의 바꾸기 규칙을 위에서부터 인쇄파일에 적용합니다.",shippingWork:"택배사와 송장번호가 등록된 주문을 선택해 발송일과 상태를 저장합니다. 네이버 API 주문은 송장번호 전송에서 처리하세요."};
 return head(title,descriptions[id]||"현재 사업자의 해당 주문상품을 조회합니다.",actions)+
 (id==="results"?collectionSummary():"")+
 (id==="searchOrders"?printRulesPanel():"")+
 '<section class="panel">'+panelHead(heading,id==="shippingWork"||(on&&["results","cancelled"].includes(id))?selectionActions():"")+note+'<div class="filters"><input type="search" id="queue-search" aria-label="목록 검색" placeholder="주문번호, 상품명, 판매처 검색"></div><div id="queue-result">'+orderTable(rows,true)+'</div></section>';
}
const page=()=>{const id=location.hash.slice(1);return [tabs,tasks,officeViews].some(items=>Object.hasOwn(items,id))?id:"home";};
const key = o => JSON.stringify([o.channel,o.number,o.line]);
const usesStock = o => !!o.sku && !["취소","반품"].includes(o.status) &&
  (o.stockOverride ?? (["포장중","발송완료"].includes(o.status)||!!o.market));
const stockUsed = (data,sku) => data.orders.filter(o=>o.sku===sku&&usesStock(o)).reduce((sum,o)=>sum+o.qty,0);
// 지비 재고 원장(단계 4)이 켜져 있으면 출고 기준 실재고 − 예약, 아니면 예전 계산
const ledgerActive = (data=store) => !!data&&typeof ledgerOn==="function"&&ledgerOn(data);
const stockLeft = (data,product) => ledgerActive(data)?ledgerLevels(data,product.sku).available:product.units-stockUsed(data,product.sku);
const costsReady = o => !o.market||o.costsReviewed;
const info = o => {
  const gross=o.marketGross??o.qty*o.price, cogs=o.qty*o.cost;
  return {gross,cogs,profit:gross-cogs-o.fee-o.shipping-o.pack-o.discount};
};
const sorted = orders => [...orders].sort((a,b)=>b.date.localeCompare(a.date));
const options = (rows, current) => rows.map(r=>{const [v,l]=Array.isArray(r)?r:[r,r];return '<option value="'+esc(v)+'"'+(current===v?' selected':'')+'>'+esc(l)+'</option>';}).join("");
const btn = (label,action,primary=false) => '<button type="button" data-action="'+action+'"'+(primary?' class="primary"':'')+'>'+label+'</button>';
const bplus = icon("M12 5v14 M5 12h14");
const bfile = icon("M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5");
const pageHeading = (title,desc,actions="")=>'<div class="hero"><div><h1>'+title+'</h1></div><div class="buttons">'+actions+'</div></div>';
const head = (title,desc,actions)=>pageHeading(title,desc,actions)+(Object.hasOwn(tasks,page())||["setup","statistics"].includes(page())?"":rangeControl(page()));
const panelHead = (title,actions="")=>'<div class="panelhead"><h2>'+title+'</h2><div class="buttons">'+actions+'</div></div>';
const th = labels => labels.map(x=>'<th'+(x.startsWith('!')?' class="money"':'')+'>'+x.replace(/^!/,"")+'</th>').join("");
const tag = status => '<span class="tag '+(["취소","반품"].includes(status)?"alert":status==="신규"?"wait":"")+'">'+esc(status)+'</span>';
// 지비 새 주문 흐름이 켜져 있으면 상태 칸에 새 상태 이름을 보여 준다(목록·필터·집계는 기존 상태 기준 그대로).
const flowActive=()=>store?.flowVersion===2&&typeof flowResolve==="function";
const flowPending=["취소요청","출고후취소"];
const statusTag = o => store?.flowVersion===2&&o.flow?'<span class="tag '+(["취소요청","취소","출고후취소","반품완료"].includes(o.flow)?"alert":o.flow==="수집"?"wait":"")+'">'+esc(o.flow)+'</span>'+(o.cancelReason?'<span class="sub">'+esc(o.cancelReason+(o.returnGrade?" · "+o.returnGrade:""))+'</span>':""):tag(o.status);
const card = (title,value,caption) => '<div class="card"><small>'+title+'</small><strong class="amount">'+value+'</strong><p class="muted">'+caption+'</p></div>';
const money = n => '<td class="money">'+won(n)+'</td>';
function notify(message) {
  $("toast").textContent=message;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>$("toast").textContent="",4500);
}
// 다른 사람(또는 마켓 수집)이 내용을 바꿨는지 30초마다 번호만 확인하고, 바뀌었으면 안내만 띄운다(자동으로 다시 불러오지 않음).
async function checkRev(){
  if(demo||!ready||busy||switching||document.hidden)return;
  const target=business,known=rev;
  try{
    const response=await fetch("./api/state?business="+target+"&revOnly=1",{cache:"no-store"});
    if(!response.ok)return;
    const remote=await response.json();
    if(busy||switching||target!==business||known!==rev)return;
    if(Number.isInteger(remote.rev)&&remote.rev!==rev)$("stale").hidden=false;
  }catch{}
}
setInterval(checkRev,30000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)void checkRev();});
$("stale-reload").addEventListener("click",async()=>{
  if(busy||switching){notify("진행 중인 작업이 끝난 뒤 다시 눌러 주세요.");return;}
  try{await load();notify("최신 내용을 불러왔습니다.");}catch(error){notify(error.message);}
});
async function load(target = business) {
  if(demo){
    store=demoStores[target];
    names=Object.fromEntries(Object.entries(demoStores).map(([slot,data])=>[slot,data.businessName]));
  }else{
    const response=await fetch("./api/state?business="+target,{cache:"no-store"});
    if(response.status===401){location.reload();throw Error("로그인이 필요합니다.");}
    if(!response.ok) throw Error("저장소 접속에 실패했습니다 ("+response.status+").");
    const payload=await response.json();
    store=payload.data;
    rev=payload.rev;
    $("stale").hidden=true;
    names=payload.names;
  }
  if(target!==business){marketConnections={};marketLoaded=false;marketError="";}
  business=target;
  ready=true;
  $("connection").textContent=demo?"샘플 모드":"온라인 저장";
  render();
}
async function marketCall(data, target=business){
  const response=await fetch("./api/markets?business="+target,data?{
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)
  }:{cache:"no-store"});
  const result=await response.json().catch(()=>({}));
  if(!response.ok)throw Error(result.error||"판매처 연결 정보를 불러오지 못했습니다.");
  return result;
}
async function loadMarkets(){
  if(demo||marketLoading||marketLoaded)return;
  marketLoading=true;
  const target=business;
  try{
    const {connections}=await marketCall(null,target);
    if(target===business&&!demo){
      marketConnections=Object.fromEntries(connections.map(connection=>[connection.market,connection]));
      marketLoaded=true;
      marketError="";
    }
  }catch(error){
    if(target===business&&!demo){marketError=error.message;marketLoaded=true;}
  }finally{
    marketLoading=false;
    if(["setup","collect","dispatch","export"].includes(page())&&ready&&!demo)render();
  }
}
async function runMarket(market,action,button){
  if(!marketLoaded||demo||busy||switching)return;
  const target=business;
  busy=true;
  renderBusiness();
  button.disabled=true;
  const idle=button.textContent;
  button.textContent=action==="test"?"연결 확인 중…":"주문 조회 중…";
  try{
    const {added,updated,skipped}=await marketCall({market,action,date:day()},target);
    if(action==="test"){
      notify(marketNames[market]+" 주문 API 연결을 확인했습니다.");
      return;
    }
    await load(target);
    marketLoaded=false;
    await loadMarkets();
    notify("신규 "+added+"건 · 갱신 "+updated+"건"+(skipped?" · 확인 필요 "+skipped+"건":""));
  }finally{busy=false;button.disabled=false;button.textContent=idle;renderBusiness();}
}
async function changeBusiness(target) {
  if(target===business||!Object.hasOwn(defaultNames,target))return;
  if(busy||switching){
    renderBusiness();
    notify("진행 중인 작업이 끝난 뒤 사업자를 선택해 주세요.");
    return;
  }
  switching=true;
  renderBusiness();
  try{
    await load(target);
    filter={q:"",channel:"",status:""};

    if(!demo)try{sessionStorage.setItem("market-business",target);}catch{}
  }catch(error){notify(error.message);}
  finally{switching=false;render();}
}
async function commit(next, deletion, login, sendNewInvoices = false) {
  if(busy||switching) throw Error("진행 중인 작업이 끝난 뒤 다시 저장해 주세요.");
  if(next.flowVersion===2&&!demo){
    if(typeof flowReconcile!=="function")throw Error("주문 흐름 코드를 불러오지 못했습니다. 새로고침해 주세요.");
    next={...next,orders:flowReconcile(store.orders,next.orders,{at:new Date().toISOString(),by:"user"},store.flowVersion===2)};
    if(typeof ledgerSync==="function")next=ledgerSync(next,{at:new Date().toISOString()});
  }
  const previousOrders=sendNewInvoices ? new Map(store.orders.map(order=>[order.id,order])) : null;
  const invoices=previousOrders ? next.orders.filter(order=>{
    if(!canSendInvoice(order))return false;
    const previous=previousOrders.get(order.id);
    return !canSendInvoice(previous)||previous.tracking!==order.tracking||previous.carrier!==order.carrier;
  }) : [];
  busy=true;
  renderBusiness();
  try {
    if(demo){
      demoStores[business]=next;
    }else{
      const response=await fetch("./api/state?business="+business,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({rev,data:next,deletion,login})});
      if(response.status===409){await load();throw Object.assign(Error("다른 사람이 먼저 저장했습니다. 최신 내용을 불러왔으니 확인 후 다시 저장해 주세요."),{stale:true});}
      if(!response.ok){const body=await response.json().catch(()=>({}));throw Error(body.error||"저장에 실패했습니다.");}
      rev=(await response.json()).rev;
      $("stale").hidden=true;
    }
    store=next;
    if(next.businessName)names[business]=next.businessName;
    render();
    if(invoices.length)return await sendRegisteredInvoices(invoices);
  } finally {busy=false;renderBusiness();}
}
async function sendRegisteredInvoices(invoices) {
  let sent=0;
  const failures=[];
  for(const invoice of invoices){
    const current=store.orders.find(order=>order.id===invoice.id);
    if(!canSendInvoice(current)||current.tracking!==invoice.tracking||current.carrier!==invoice.carrier){
      failures.push("주문 정보가 변경되었습니다.");
      continue;
    }
    try{
      await marketCall({market:current.market,action:"dispatch",id:current.id,rev});
      sent++;
    }catch(error){
      failures.push(error.message);
    }
    try{await load();}
    catch{
      return "송장번호 저장 완료 · 네이버 "+sent+"건 전송 · 목록을 새로고침해 전송 상태를 확인해 주세요.";
    }
  }
  return "송장번호 저장 완료 · 네이버 "+sent+"건 전송"+
    (failures.length ? " · "+failures.length+"건 미확인: "+failures[0]+" 송장번호 전송 화면에서 상태를 확인해 주세요." : "");
}
function canSendInvoice(o) {
  return !demo&&(o?.market==="naver"||o?.market==="coupang"&&store.flowSettings?.coupangDispatch===true)&&o.line&&o.carrier&&o.tracking&&["신규","포장중"].includes(o.status);
}
let orderRowLimit=500,orderLimitPage="";
function orderTable(rows, shipping=false) {
  const view=page();
  const flowPick=flowActive()&&["results","cancelled"].includes(view);
  const selecting=["export","shippingWork","deduct","restore"].includes(view)||flowPick;
  const pickable=o=>view==="shippingWork"?o.market!=="naver":!flowPick||(view==="results"?o.flow==="수집":flowPending.includes(o.flow));
  const labels=shipping?["주문번호","판매처","상품","상태","택배사·송장번호","작업"]:["주문일·주문번호","판매처","상품·SKU","!수량","!판매금액","상태","작업"];
  if(view==="notes")labels.splice(3,0,"배송메모");
  if(selecting)labels.unshift("선택");
  const hidden=view==="results"&&store.collectionColumns?
    labels.flatMap((label,i)=>collectionColumns.includes(label)&&!store.collectionColumns.includes(label)?[i+1]:[]):[];
  if(orderLimitPage!==view){orderLimitPage=view;orderRowLimit=500;}
  // 주문이 많을 때 화면이 느려지지 않게 500건씩 보여 줍니다(선택해서 작업하는 화면은 전체를 보여 줍니다).
  const shown=selecting&&!flowPick?rows:rows.slice(0,orderRowLimit);
  return '<div class="table-wrap"><table class="order-grid">'+(hidden.length?'<colgroup>'+labels.map((_,i)=>'<col'+(hidden.includes(i+1)?' class="hidden-column"':'')+'>').join("")+'</colgroup>':'')+'<thead><tr>'+th(labels)+'</tr></thead><tbody>'+
  (shown.map(o=>'<tr>'+(selecting?'<td>'+(!pickable(o)?"—":'<input type="checkbox" name="workflow-order" value="'+esc(o.id)+'" aria-label="'+esc(o.number)+' 선택"'+'>')+'</td>':"")+'<td><b>'+esc(o.number)+'</b><span class="sub">'+esc(o.date)+(o.line?' · '+esc(o.line):'')+'</span></td><td>'+esc(o.channel)+(o.market?'<span class="sub">API 수집</span>':'')+'</td><td>'+esc(o.name)+'<span class="sub">'+esc(o.sku||(o.market?(o.marketSku?o.marketSku+" · SKU 미연결":"SKU 미연결"):""))+(costsReady(o)?"":" · 비용 확인 필요")+'</span></td>'+
    (view==="notes"?'<td>'+esc(o.deliveryMemo)+'</td>':"")+
    (shipping?'<td>'+statusTag(o)+'</td><td>'+esc(o.carrier||"미등록")+'<span class="sub">'+esc(o.tracking)+'</span></td>':'<td class="money">'+fmt.format(o.qty)+'</td>'+money(info(o).gross)+'<td>'+statusTag(o)+'</td>')+
    '<td><button class="short" data-action="order" data-id="'+esc(o.id)+'">'+(shipping?"송장·상태":"상세·수정")+'</button>'+((view==="dispatch"&&canSendInvoice(o))?' <button class="short primary" data-action="send-invoice" data-id="'+esc(o.id)+'">송장 전송</button>':'')+(view==="matching"&&store.products.length?' <button class="short primary" data-action="match-order" data-id="'+esc(o.id)+'">SKU 연결</button>':"")+'</td></tr>').join("")+(rows.length>shown.length?'<tr><td class="empty" colspan="'+labels.length+'">'+fmt.format(rows.length)+'건 중 '+fmt.format(shown.length)+'건을 표시했습니다. 기간·판매처·검색으로 좁히거나 '+btn("500건 더 보기","orders-more")+'</td></tr>':"")||'<tr><td class="empty" colspan="'+labels.length+'">표시할 주문이 없습니다.</td></tr>')+'</tbody></table></div>';
}
let productRankingMetric="gross";
function productSalesRanking(orders) {
  const namesBySku=new Map(store.products.map(product=>[product.sku,product.name]));
  const products=new Map();
  for(const order of orders){
    const key=JSON.stringify(order.sku?["sku",order.sku]:["name",order.name]);
    if(!products.has(key)){
      products.set(key,{name:namesBySku.get(order.sku)||order.name,sku:order.sku||"",qty:0,gross:0});
    }
    const product=products.get(key);
    product.qty+=order.qty;
    product.gross+=info(order).gross;
  }
  const metric=productRankingMetric;
  const secondary=metric==="gross"?"qty":"gross";
  const rows=[...products.values()].sort((a,b)=>
    b[metric]-a[metric]||b[secondary]-a[secondary]||a.name.localeCompare(b.name,"ko")||a.sku.localeCompare(b.sku)
  ).slice(0,10);
  if(!rows.length)return '<p class="empty">선택한 기간에 판매 내역이 없습니다.</p>';
  const peak=Math.max(1,rows[0][metric]);
  return '<ol class="chart product-ranking">'+rows.map((product,index)=>{
    const value=metric==="gross"?won(product.gross):fmt.format(product.qty)+"개";
    return '<li><div class="product-ranking-label"><b>'+(index+1)+'위 · '+esc(product.name)+'</b>'+
      (product.sku?'<span class="sub">'+esc(product.sku)+'</span>':'')+
      '</div><div class="bar" aria-hidden="true"><span style="width:'+Math.max(0,product[metric]/peak*100)+'%"></span></div>'+
      '<b class="product-ranking-value">'+value+'</b></li>';
  }).join("")+'</ol>';
}
let dashRangeKey="";
function dashboard() {
  const period=periodOrders("home");
  if(business==="2"){
    // 지비: 대시보드의 스케줄 달력도 조회 기간을 따릅니다. 기간이 바뀌면 달력을 기간 종료일의 달로 옮깁니다.
    const range=dateRange("home"), key=range.start+"|"+range.end;
    if(dashRangeKey!==key){dashRangeKey=key;scheduleMonth=range.end.slice(0,7);dashDay=null;}
  }
  const current=period.filter(o=>!["취소","반품"].includes(o.status));
  const totals=current.reduce((a,o)=>{const i=info(o);return [a[0]+i.gross,a[1]+(costsReady(o)?i.profit:0)];},[0,0]);
  const pending=current.filter(o=>!costsReady(o)).length;
  const sales=[...new Set([...businessChannels(),...current.map(o=>o.channel)])].map(c=>[c,current.filter(o=>o.channel===c).reduce((t,o)=>t+info(o).gross,0)]);
  const peak=Math.max(1,...sales.map(x=>x[1]));
  const counts=Object.fromEntries(states.map(s=>[s,period.filter(o=>o.status===s).length]));
  return head("주문 운영 대시보드","판매처별 주문, 출고 현황과 판매 손익을 확인합니다.",btn(bfile+" CSV·엑셀 가져오기","import")+btn(bplus+" 주문 등록","order",true)+btn("주문 삭제","delete-orders"))+
  '<div class="cards">'+(business==="2"?card("기간 판매금액",won(totals[0]),"취소·반품 제외").replace('class="card"','class="card plain"'):card("기간 판매금액",won(totals[0]),"취소·반품 제외"))+card("기간 판매이익",pending&&pending===current.length?"—":won(totals[1]),pending?"비용 확인 전 "+pending+"건 제외":"원가·수수료·배송비 등 차감")+card("발송 대기",fmt.format(counts.신규+counts.포장중)+"건","신규 + 포장중")+card("현재 재고 부족",store.products.filter(p=>stockLeft(store,p)<=p.limit).length+"개","안전재고 이하 상품")+'</div>'+
  dashboardSchedule()+
  '<section class="panel">'+panelHead("기간 제품별 판매 랭킹",
    '<select id="product-ranking-metric" aria-label="제품별 랭킹 기준">'+
    options([["gross","판매금액"],["qty","판매수량"]],productRankingMetric)+'</select>')+
  '<div id="product-ranking-chart" aria-live="polite">'+productSalesRanking(current)+'</div></section>'+
  '<div class="cols"><section class="panel">'+panelHead("기간 채널별 판매금액")+'<div class="chart">'+sales.map(([c,n])=>'<div class="bar-row"><span>'+esc(c)+'</span><div class="bar"><span style="width:'+(n/peak*100)+'%"></span></div><b>'+won(n)+'</b></div>').join("")+'</div></section>'+
  '<section class="panel">'+panelHead("기간 처리 현황")+'<div class="workflow">'+["신규","포장중","발송완료","반품"].map(s=>'<a href="#orders" data-action="jump" data-status="'+s+'">'+s+'<b>'+counts[s]+'건</b></a>').join("")+'</div></section></div>'+
  '<section class="panel">'+panelHead("최근 주문",'<a class="button short" href="#orders" data-action="jump" data-status="">전체 보기</a>')+orderTable(sorted(period).slice(0,5))+'</section>';
}
function filtered() {
  const query=filter.q.toLowerCase().trim();
  const view=page();
  return sorted(periodOrders(view)).filter(o=>(view!=="dispatch"||hasActiveInvoice(o))&&(view!=="export"||queues.waitingPrint[1](o))&&(!filter.channel||o.channel===filter.channel)&&(!filter.status||o.status===filter.status)&&[o.number,o.line,o.sku,o.name,o.tracking].some(v=>v.toLowerCase().includes(query)));
}
function hasActiveInvoice(order) {
  return !!order.tracking&&!["취소","반품"].includes(order.status);
}
const printRuleFields={name:"상품명",deliveryMemo:"배송메모"};
function printText(value,field) {
  let text=String(value??"");
  for(const rule of store.printRules??[]){
    if(rule.field!==field)continue;
    const parts=text.split(rule.find);
    if(text.length+(parts.length-1)*(rule.replacement.length-rule.find.length)>2000){
      throw Error("변환한 "+printRuleFields[field]+"이 2,000자를 넘습니다. 바꾸기 규칙을 확인해 주세요.");
    }
    text=parts.join(rule.replacement);
  }
  return text;
}
function printRulesPanel(){
  const rules=store.printRules??[];
  const rows=rules.map((rule,index)=>{
    const data=' data-index="'+index+'"';
    return '<tr><td>'+(index+1)+'</td><td>'+esc(printRuleFields[rule.field])+'</td><td>'+esc(rule.find)+'</td><td>'+(rule.replacement?esc(rule.replacement):"삭제")+'</td><td>'+
      '<button class="short" data-action="print-rule-edit"'+data+'>수정</button> '+
      '<button class="short" data-action="print-rule-up"'+data+(index===0?' disabled':'')+'>위로</button> '+
      '<button class="short" data-action="print-rule-delete"'+data+'>삭제</button></td></tr>';
  }).join("");
  return '<section class="panel">'+panelHead("인쇄파일 규칙",btn("규칙 추가","print-rule-add",true))+
    '<div class="table-wrap"><table><thead><tr>'+th(["순서","적용 항목","찾을 내용","바꿀 내용","작업"])+'</tr></thead><tbody>'+
    (rows||'<tr><td class="empty" colspan="5">저장된 규칙이 없습니다.</td></tr>')+'</tbody></table></div></section>'+
    '<section class="panel">'+panelHead("적용 미리보기")+'<div class="filters">'+
    select("적용 항목","previewField",Object.entries(printRuleFields),"name")+
    '<input id="print-preview-value" maxlength="2000" aria-label="원본 텍스트" placeholder="원본 텍스트를 입력하세요"></div>'+
    '<div class="filters"><output id="print-preview-result" aria-live="polite">변경 후 텍스트가 여기에 표시됩니다.</output></div></section>';
}
function openPrintRule(index) {
  const rules=store.printRules??[];
  const original=rules[index];
  if(!original&&rules.length>=50){notify("규칙은 최대 50개까지 등록할 수 있습니다.");return;}
  formDialog(original?"인쇄파일 규칙 수정":"인쇄파일 규칙 추가",
    select("적용 항목","field",Object.entries(printRuleFields),original?.field||"name")+
    field("찾을 내용","find",original?.find,false,0,true)+field("바꿀 내용 (비워서 삭제)","replacement",original?.replacement),
    async rule=>{
      if(!rule.find.trim())throw Error("찾을 내용을 입력해 주세요.");
      const next=[...rules];
      if(original)next[index]=rule;
      else next.push(rule);
      await commit({...store,printRules:next});
    });
}
function movePrintRuleUp(index) {
  const rules=[...(store.printRules??[])];
  if(index<1||index>=rules.length)return;
  [rules[index-1],rules[index]]=[rules[index],rules[index-1]];
  return commit({...store,printRules:rules});
}
function removePrintRule(index) {
  const rules=store.printRules??[];
  if(!rules[index])return;
  formDialog("인쇄파일 규칙 삭제",'<p class="wide">이 규칙을 삭제할까요?</p>',async ()=>{
    await commit({...store,printRules:rules.filter((_,i)=>i!==index)});
  },"규칙 삭제","규칙을 삭제했습니다.");
}
function invoiceSummary() {
  const groups=new Map();
  for(const order of periodOrders("dispatch").filter(hasActiveInvoice)){
    if(!groups.has(order.channel))groups.set(order.channel,{orders:0,ready:0,invoices:new Set()});
    const group=groups.get(order.channel);
    group.orders++;
    group.ready+=Number(Boolean(canSendInvoice(order)));
    group.invoices.add(JSON.stringify([order.carrier,order.tracking]));
  }
  const rows=[...groups].map(([channel,group])=>{
    const attrs=' data-channel="'+esc(channel)+'"';
    return '<tr><td><button class="short" data-action="invoice-channel"'+attrs+'>'+esc(channel)+'</button></td><td class="money">'+fmt.format(group.orders)+'</td><td class="money">'+fmt.format(group.invoices.size)+'</td><td class="money">'+fmt.format(group.ready)+'</td><td><button class="short" data-action="invoice-channel-csv"'+attrs+'>CSV 다운로드</button> <button class="short" data-action="invoice-channel-csv-xlsx-file"'+attrs+'>엑셀 다운로드</button></td></tr>';
  });
  return '<section class="panel">'+panelHead("판매처별 송장 현황")+'<div class="table-wrap"><table><thead><tr>'+th(["판매처","!주문상품","!등록 송장","!API 전송 가능","작업"])+'</tr></thead><tbody>'+
    (rows.join("")||'<tr><td class="empty" colspan="5">등록된 송장이 없습니다.</td></tr>')+'</tbody></table></div></section>';
}
// 송장 출력·전송 전에 마켓 수집이 오래됐으면(30분) 취소 주문을 놓칠 수 있다고 알린다.
const marketLabel=market=>({coupang:"쿠팡",naver:"네이버",eleven:"11번가",auction:"옥션",gmarket:"지마켓"})[market]||market;
function staleSyncNote(){
  if(demo)return "";
  if(!marketLoaded){void loadMarkets();return "";}
  const now=Date.now(),old=[];
  for(const [market,connection] of Object.entries(marketConnections)){
    const at=connection?.last_sync?Date.parse(connection.last_sync):NaN;
    if(!Number.isFinite(at))old.push(marketLabel(market)+" 수집 기록 없음");
    else if(now-at>30*60000)old.push(marketLabel(market)+" "+Math.round((now-at)/60000)+"분 전");
  }
  return old.length?'<div class="note">마지막 주문수집이 오래됐습니다('+esc(old.join(", "))+'). 그 사이 취소된 주문이 있을 수 있으니 <a href="#collect"><b>주문수집</b></a>을 먼저 다시 하세요.</div>':"";
}
function orders(shipping) {
  const exporting=page()==="export", dispatching=page()==="dispatch";
  return head(exporting||dispatching?tasks[page()][0]:shipping?"전체송장 목록":"통합 주문",exporting?"인쇄대기 주문을 선택해 CSV 또는 엑셀로 내려받습니다.":dispatching?"네이버 API 주문은 송장 등록 시 자동 전송됩니다. 다른 판매처는 송장 파일을 내려받아 판매자센터에서 처리하세요.":shipping?"택배사·송장번호를 등록하고 출고 상태를 관리합니다.":"여러 판매처의 주문을 등록하고 처리 상태를 관리합니다.",
  exporting?officeLink("printFolder","폴더 설정")+formatButtons("상품집계표","export-pick-list")+formatButtons("선택 인쇄파일","export-orders"):shipping?formatButtons("송장 내보내기","tracking"):'<a class="button" href="#collect">API 주문 가져오기</a>'+formatButtons("주문 양식","template")+btn(bfile+" CSV·엑셀 가져오기","import")+btn(bplus+" 주문 등록","order",true)+btn("주문 삭제","delete-orders"))+
  (exporting?'<div id="print-folder" class="panel" aria-live="polite"></div>'+flowWaitNote():"")+
  (dispatching||exporting?staleSyncNote():"")+(dispatching?invoiceSummary():"")+
  '<section class="panel">'+panelHead(exporting?"인쇄 대상":dispatching?"송장 목록":shipping?"배송 목록":"주문 목록",exporting?selectionActions():"")+
  '<div class="filters"><input id="query" type="search" placeholder="주문번호, 상품명, SKU, 송장번호 검색" aria-label="주문 검색" value="'+esc(filter.q)+'"><select id="channel" aria-label="판매처">'+options([["","전체 판매처"],...new Set([...businessChannels(),...store.orders.map(o=>o.channel)])],filter.channel)+'</select><select id="status" aria-label="상태">'+options([["","전체 상태"],...states],filter.status)+'</select></div><div id="result">'+orderTable(filtered(),shipping)+'</div></section>';
}
function duplicateProductSkus(){
  const counts=new Map();
  for(const product of store.products){
    const sku=String(product.sku??"").trim().toUpperCase();
    if(sku)counts.set(sku,(counts.get(sku)||0)+1);
  }
  return new Set([...counts].filter(([,count])=>count>1).map(([sku])=>sku));
}
function displayProductSku(sku,duplicates){
  const duplicate=duplicates.has(String(sku??"").trim().toUpperCase());
  return '<span'+(duplicate?' class="duplicate-sku" title="중복 SKU"':'')+'>'+esc(sku)+'</span>';
}
function stock() {
  const selected={orders:periodOrders("stock")};
  return pageHeading(pageLabel('stock',"상품순익 / 재고"),"판매 SKU별 단위원가와 출고 가능 수량을 관리합니다.",(business==="2"?"":btn("상품별 원가 구성","show-product-costs"))+(business==="2"?"":officeLink("costSheet","원재료·레시피 원가"))+(business==="2"?"":btn("엑셀 양식 다운로드","product-template")+btn("상품 엑셀 업로드","product-import"))+btn(bplus+" 상품 등록","product",true)+(business==="2"?officeLink("recipes","상품레시피"):""))+
  '<div id="product-costs" tabindex="-1">'+standardCostPanel()+'</div>'+(business==="2"?"":rangeControl("stock"))+
  (business==="2"?"":productCostBreakdown(selected.orders));
}

const orderExpenseFields=[["shipping","택배비"],["pack","포장비"],["fee","판매수수료"],["discount","판매자 부담 할인"]];
const standardAdditionalCost=2600;
const defaultFeeRate=10.6;
const feeStorageKey="marketdesk-fee-channel-v2";
let selectedFeeChannel="";
try{selectedFeeChannel=localStorage.getItem(feeStorageKey)||"";}catch{}
const registeredFeeRate=channel=>(store.channelFees||[]).find(row=>row.channel===channel)?.rate;
function currentFee(){
  const channels=businessChannels();
  const channel=channels.includes(selectedFeeChannel)?selectedFeeChannel:(channels.includes("쿠팡")?"쿠팡":channels[0]||"");
  const registered=channel?registeredFeeRate(channel):undefined;
  return {channel,rate:registered??defaultFeeRate,registered:registered!==undefined};
}
const feeLabel=fee=>(fee.channel?fee.channel+" ":"기본 ")+fee.rate+"%"+(fee.channel&&!fee.registered?" (미등록, 기본값)":"");
function feeChannelSelect(compact=false){
  const fee=currentFee();
  const select='<label>수수료 기준 판매처 <select name="fee-channel">'+
    options(businessChannels().map(name=>[name,name+" ("+(registeredFeeRate(name)??"미등록")+(registeredFeeRate(name)===undefined?"":"%")+")"]),fee.channel)+
    '</select></label>';
  return compact?select:'<div class="fee-channel">'+select+'</div>';
}
function estimateProductProfit(unitCost,price,taxStatus,feeRate=defaultFeeRate){
  const vat=taxStatus==="면세"?0:taxStatus==="과세"&&price!==null?Math.round(price/10):null;
  if(price===null||vat===null)return {vat:vat===null?"—":won(vat),total:"—",profit:"—",rate:"—",lowProfit:false};
  const total=unitCost+standardAdditionalCost+Math.round(price*feeRate/100)+vat;
  const profit=price-total;
  return {vat:won(vat),total:won(total),profit:won(profit),rate:price>0?(profit/price*100).toFixed(1)+"%":"—",lowProfit:profit<=1000};
}
function standardTaxBySku(){
  const sheet=store.costSheet;
  if(!sheet)return new Map();
  const materials=new Map(sheet.materials.map(item=>[item.name,item.tax]));
  const recipes=new Map(sheet.recipes.map(recipe=>{
    const flags=new Set(recipe.offers.filter(offer=>offer.sale>0).map(offer=>offer.vat>0));
    return [recipe.name,flags.size===1?(flags.has(true)?"과세":"면세"):null];
  }));
  const catalog=costSheetModel(sheet).products;
  return new Map(store.products.map(product=>{
    const statuses=new Set(catalogProductMatches(product,catalog).map(row=>
      (row.material?materials.get(row.material):recipes.get(row.recipe))??null));
    return [product.sku,statuses.size===1?[...statuses][0]:null];
  }));
}
function standardCostPanel(){
  const fee=currentFee();
  const taxBySku=standardTaxBySku();
  const duplicates=duplicateProductSkus();
  const rows=store.products.map(product=>{
    const price=product.estimatedSalePrice??null;
    const taxStatus=product.estimatedTaxStatus===undefined?taxBySku.get(product.sku)??null:product.estimatedTaxStatus;
    // 지비: 레시피가 연결된 상품은 레시피의 실제비율(1개당) 가격을 원재료가로 씁니다.
    const recipeActual=business==="2"?productRecipeCosts(product)?.actual??null:null;
    const unitCost=recipeActual!==null?recipeActual:product.cost;
    const {vat,total,profit,rate,lowProfit}=estimateProductProfit(unitCost,price,taxStatus,fee.rate);
    // 지비: 연결된 레시피의 기본 원가 기준 예상순익을 함께 보여 줍니다(실제 = 단위원가).
    const baseCost=business==="2"?productRecipeCosts(product)?.base??null:null;
    const baseProfit=baseCost===null?null:estimateProductProfit(baseCost,price,taxStatus,fee.rate);
    const input='<input type="number" min="0" max="1000000000" step="1" inputmode="numeric" name="estimate-price" '+
      'data-sku="'+esc(product.sku)+'" data-unit-cost="'+unitCost+'" data-base-cost="'+(baseCost??"")+'" value="'+(price??"")+
      '" aria-label="'+esc(product.name+' ('+product.sku+') 판매가')+'">';
    const tax='<select name="estimate-tax" data-sku="'+esc(product.sku)+'" data-initial="'+esc(taxStatus??"")+
      '" aria-label="'+esc(product.name+' ('+product.sku+') 과세 여부')+'">'+options([["","미설정"],"과세","면세"],taxStatus??"")+'</select>';
    const own=business==="2";
    return [...(own?[displayProductSku(product.sku,duplicates),esc(product.name)]:[esc(product.name),displayProductSku(product.sku,duplicates)]),won(unitCost),fee.rate+"%",
      '<span data-estimate-vat>'+vat+'</span><span hidden>'+tax+'<span data-estimate-total>'+total+'</span></span>',input,
      '<output data-estimate-profit class="amount-estimate'+(lowProfit?' danger':'')+'">'+profit+'</output>',
      '<output data-estimate-rate class="amount-estimate'+(lowProfit?' danger':'')+'">'+rate+'</output>',...(own?['<button class="short" data-action="product" data-id="'+esc(product.sku)+'">수정</button>']:[])];
  });
  return '<form id="standard-cost-form" data-fee-rate="'+fee.rate+'">'+officePanel("상품순익",
    officeTable(business==="2"?["SKU","상품명","원재료가","수수료율","부가세","판매가","순수익","수익률","수정"]:["상품명","SKU","원재료비","수수료율","부가세","판매가","예상순익","수익률"],rows),
    feeChannelSelect(true))+'</form>';
}
async function saveStandardCostInputs(form){
  const prices=new Map([...form.querySelectorAll('[name="estimate-price"]')].map(input=>[
    input.dataset.sku,input.value===""?null:input.valueAsNumber
  ]));
  const taxes=new Map([...form.querySelectorAll('[name="estimate-tax"]')].filter(input=>input.value!==input.dataset.initial)
    .map(input=>[input.dataset.sku,input.value||null]));
  if([...prices.values()].some(price=>price!==null&&(!Number.isInteger(price)||price<0||price>1e9))){
    throw Error("판매가는 0~1,000,000,000원 사이의 정수로 입력해 주세요.");
  }
  const products=store.products.map(product=>{
    const {sku}=product;
    const priceChanged=prices.has(sku)&&prices.get(sku)!==(product.estimatedSalePrice??null);
    return priceChanged||taxes.has(sku)?{...product,
      ...(priceChanged?{estimatedSalePrice:prices.get(sku)}:{}),
      ...(taxes.has(sku)?{estimatedTaxStatus:taxes.get(sku)}:{})}:product;
  });
  if(products.some((product,i)=>product!==store.products[i]))await commit({...store,products});
  notify("기준 판매가와 과세 여부를 저장했습니다.");
}
function productCostBreakdown(orders){
  const catalog=store.costSheet?costSheetModel(store.costSheet).products:new Map();
  const duplicates=duplicateProductSkus();
  const expenses=new Map();
  for(const order of orders){
    if(!order.sku||["취소","반품"].includes(order.status)||!costsReady(order))continue;
    const totals=expenses.get(order.sku)||{qty:0,cogs:0,shipping:0,pack:0,fee:0,discount:0};
    totals.qty+=order.qty;
    totals.cogs+=info(order).cogs;
    for(const [key] of orderExpenseFields)totals[key]+=order[key];
    expenses.set(order.sku,totals);
  }
  const rows=store.products.map(product=>{
    const rawCost=catalogProductCost(product,catalog);
    const stats=expenses.get(product.sku);
    const left=stockLeft(store,product);
    const perUnit=value=>stats?.qty?won(Math.round(value/stats.qty)):"—";
    return [esc(product.name),displayProductSku(product.sku,duplicates),rawCost===null?"—":won(rawCost),
      fmt.format(product.units),fmt.format(stockUsed({orders},product.sku)),left<=product.limit?tag(String(left)):fmt.format(left),
      perUnit(stats?.cogs),perUnit(stats?.fee),perUnit(stats?.discount),
      '<button class="short" data-action="product" data-id="'+esc(product.sku)+'">수정</button>'];
  });
  return officePanel("상품 목록 · 원가 구성 · 주문 실적",
    officeTable(["상품명","SKU","원재료비","누적 입고 기준수량","기간 출고 반영","현재 판매 가능","주문 상품원가","판매수수료","판매자 부담 할인","작업"],rows));
}

function profit() {
  const active=periodOrders("profit").filter(o=>!["취소","반품"].includes(o.status));
  const groups=new Map();
  // 지비: 연결된 레시피의 기본 원가로 계산한 기본 이익(추정)과 원가 차이를 함께 보여 줍니다. 연결이 없는 상품은 "—"입니다.
  const own=business==="2",baseUnit=new Map(own?store.products.map(product=>[product.sku,productRecipeCosts(product)?.base??null]):[]);
  for(const o of active){
    const id=JSON.stringify([o.channel,o.sku||o.name]);
    const item=groups.get(id)||{name:o.name,sku:o.sku,channel:o.channel,gross:0,cogs:0,profit:0,qty:0,shipping:0,pack:0,fee:0,discount:0,reviewedGross:0,pending:0,reviewed:0,baseCogs:0,baseMissing:0};
    const result=info(o);
    item.qty+=o.qty;item.gross+=result.gross;
    if(costsReady(o)){
      item.cogs+=result.cogs;item.profit+=result.profit;
      for(const [key] of orderExpenseFields)item[key]+=o[key];
      item.reviewedGross+=result.gross;item.reviewed++;
      const unit=baseUnit.get(o.sku);
      if(unit===null||unit===undefined)item.baseMissing++;else item.baseCogs+=o.qty*unit;
    }else item.pending++;
    groups.set(id,item);
  }
  const rows=[...groups.values()].sort((a,b)=>b.gross-a.gross);
  const baseProfitOf=x=>x.reviewed&&!x.baseMissing?x.profit+x.cogs-x.baseCogs:null;
  const baseTotal=rows.length&&rows.every(x=>baseProfitOf(x)!==null)?rows.reduce((sum,x)=>sum+baseProfitOf(x),0):null;
  const totals=rows.reduce((s,x)=>({gross:s.gross+x.gross,cogs:s.cogs+x.cogs,profit:s.profit+x.profit,reviewedGross:s.reviewedGross+x.reviewedGross,pending:s.pending+x.pending,reviewed:s.reviewed+x.reviewed}),{gross:0,cogs:0,profit:0,reviewedGross:0,pending:0,reviewed:0});
  const pct=(part,total)=>total?(100*part/total).toFixed(1)+"%":"—";
  const pendingValue=(n,x)=>x.pending&&!x.reviewed?"—":won(n);
  const pendingCell=(n,x)=>'<td class="money">'+pendingValue(n,x)+'</td>';
  return head("판매 손익","제품·판매처별 원가율과 판매이익을 비교합니다.")+
  '<div class="cards">'+card("판매금액",won(totals.gross),"취소·반품 제외")+card("상품 원가",pendingValue(totals.cogs,totals),"확인된 주문 기준")+card("판매이익",pendingValue(totals.profit,totals),totals.pending?"비용 확인 전 "+totals.pending+"건 제외":"직접비 차감 후")+card("이익률",pct(totals.profit,totals.reviewedGross),"비용 확인 주문의 판매금액 기준")+(own?card("기본 이익(추정)",baseTotal===null?"—":won(baseTotal),baseTotal===null?(rows.length?"레시피가 연결되지 않은 상품 포함":"집계할 주문 없음"):"원가 차이 "+won(baseTotal-totals.profit)+" (기본-실제)"):"")+'</div>'+
  '<section class="panel">'+panelHead("상품별·채널별 손익")+'<div class="table-wrap"><table><thead><tr>'+th(["판매처","상품","!수량","!판매금액","!상품원가","!원가율",...orderExpenseFields.map(([,label])=>"!"+label),"!판매이익","!이익률",...(own?["!기본이익","!원가차이"]:[])])+'</tr></thead><tbody>'+
  (rows.map(x=>'<tr><td>'+esc(x.channel)+'</td><td><b>'+esc(x.name)+'</b><span class="sub">'+esc(x.sku)+(x.pending?" · 비용 확인 전 "+x.pending+"건":"")+'</span></td><td class="money">'+x.qty+'</td>'+money(x.gross)+pendingCell(x.cogs,x)+'<td class="money">'+pct(x.cogs,x.reviewedGross)+'</td>'+orderExpenseFields.map(([key])=>pendingCell(x[key],x)).join("")+pendingCell(x.profit,x)+'<td class="money">'+pct(x.profit,x.reviewedGross)+'</td>'+(own?(baseProfitOf(x)===null?'<td class="money">—</td><td class="money">—</td>':'<td class="money">'+won(baseProfitOf(x))+'</td><td class="money">'+won(baseProfitOf(x)-x.profit)+'</td>'):"")+'</tr>').join("")||'<tr><td colspan="14" class="empty">선택한 기간에 집계할 주문이 없습니다.</td></tr>')+'</tbody></table></div></section>';
}
function businessChannels(){
  return [...channels,...(store.customChannels||[])].filter(name=>!store.deletedChannels?.includes(name));
}
function addChannel(){
  const form=formDialog("판매처 추가",field("판매처 이름","name","",false,0,true),async values=>{
    const name=values.name.trim();
    if(!name||name.length>40)throw Error("판매처 이름은 1~40자로 입력해 주세요.");
    if(businessChannels().some(c=>c.toLowerCase()===name.toLowerCase()))throw Error("이미 등록된 판매처입니다.");
    const archived=(store.deletedChannels||[]).find(c=>c.toLowerCase()===name.toLowerCase());
    if(archived)await commit({...store,deletedChannels:store.deletedChannels.filter(c=>c!==archived)});
    else await commit({...store,customChannels:[...(store.customChannels||[]),name]});
  });
  form.elements.name.maxLength=40;
}
function openSellerLogin(channel){
  if(!businessChannels().includes(channel))return;
  if(demo){notify("실제 사업자 화면에서 로그인 정보를 등록해 주세요.");return;}
  const saved=store.loginChannels?.includes(channel);
  const form=formDialog(esc(channel)+" 로그인 정보 "+(saved?"수정":"등록"),
    '<label class="wide">판매자센터 아이디<input name="username" maxlength="200" autocomplete="off" required></label>'+
    '<label class="wide">판매자센터 비밀번호<input type="password" name="password" maxlength="512" autocomplete="new-password" required></label>'+
    (saved?'<p class="muted wide">저장할 아이디와 비밀번호를 함께 입력해 주세요.</p>':''),
    async ({username,password})=>{
      const loginChannels=[...new Set([...(store.loginChannels||[]),channel])];
      await commit({...store,loginChannels},undefined,{channel,username,password});
    },"저장","판매처 로그인 정보를 저장했습니다.");
  $("dialog").addEventListener("close",()=>form.reset(),{once:true});
  form.elements.username.focus();
}
function deleteChannel(name){
  if(!businessChannels().includes(name))return;
  const form=formDialog("판매처 삭제",'<p class="wide">'+esc(names[business])+'에서 <strong>'+esc(name)+'</strong> 판매처와 등록된 로그인 정보, API 키를 삭제합니다. 기존 주문과 손익 기록은 유지됩니다.</p><label>삭제 비밀번호<input type="password" name="pin" inputmode="numeric" maxlength="4" required autocomplete="off"></label>',async ({pin})=>{
    if(demo && pin!=="0000")throw Error("삭제 비밀번호가 일치하지 않습니다.");
    await commit({...store,loginChannels:(store.loginChannels||[]).filter(c=>c!==name),deletedChannels:[...(store.deletedChannels||[]),name]}, {name,pin});
    marketLoaded=false;
    if(!demo)await loadMarkets();
  },"삭제","판매처를 삭제했습니다.");
  form.elements.pin.focus();
}
function settings() {
  const added=store.customChannels||[];
  const listed=[...added].reverse().concat(channels).filter(name=>businessChannels().includes(name));
  return head("판매처 설정",esc(names[business])+"의 API 키와 판매처를 관리합니다.",btn(bplus+" 판매처 추가","add-channel",true))+
  '<section class="panel"><div class="settings"><h2>판매처 목록 <small class="muted">'+listed.length+'곳</small></h2><ul class="channel-list">'+
  listed.map(name=>'<li><div class="channel-name"><strong>'+esc(name)+'</strong><small class="muted">'+(added.includes(name)?"직접 추가":"기본")+'</small></div><div class="buttons"><button type="button" class="short" data-action="seller-login" data-channel="'+esc(name)+'">'+(store.loginChannels?.includes(name)?"로그인 정보 수정":"로그인 정보 등록")+'</button><button type="button" class="short" data-action="delete-channel" data-channel="'+esc(name)+'" aria-label="'+esc(name)+' 판매처 삭제">삭제</button></div></li>').join("")+'</ul></div></section>'+
  feeSettings()+
  marketSettings()+
  '<section class="panel"><div class="settings"><h2>사업자 관리</h2><div class="business-list">'+
  Object.entries(names).map(([slot,name])=>'<div class="business-row"><div><small class="muted">사업자 '+slot+'</small><strong>'+esc(name)+'</strong></div>'+
    (slot===business?btn("이름 수정","business-name"):'<button type="button" data-action="business-switch" data-business="'+slot+'">이 사업자로 전환</button>')+'</div>').join("")+
  '</div></div></section>'+
  (business==="2"&&!demo?flowPanel()+(store.flowVersion===2?ledgerPanel():""):"")+
  '<section class="panel"><div class="settings"><h2>CSV·엑셀 주문 가져오기</h2><div class="buttons">'+formatButtons("주문 양식","template")+btn("CSV·엑셀 가져오기","import",true)+'</div></div></section>'+
  '<section class="panel"><div class="settings"><h2>샘플 주문 체험</h2><p class="muted">샘플 주문과 재고로 화면을 확인할 수 있습니다. 체험 중 변경한 데이터는 브라우저를 새로 열면 사라집니다.</p><div>'+btn(demo?"실제 데이터로 돌아가기":"샘플 화면 보기","demo")+'</div></div></section>';
}
// 지비 새 주문 흐름: 설정 화면의 켜기·되돌리기 관리
function flowPanel(){
  const on=store.flowVersion===2;
  const at=store.flowSettings?.cutoverAt;
  return '<section class="panel"><div class="settings"><h2>새 주문 흐름</h2><p class="muted">'+
    (on?'켜짐'+(at?' · '+esc(new Date(at).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",dateStyle:"medium",timeStyle:"short"}))+' 부터':'')+'. 주문 상태가 수집 → 확인 → 송장 → 출고 → 전송완료로 관리됩니다.':'꺼짐. 켜면 주문 상태를 수집 → 확인 → 송장 → 출고 → 전송완료로 관리하고, 발송한 주문이 수집 때 되돌아가지 않습니다.')+
    '</p><div class="buttons">'+(on?btn("되돌리기","flow-disable"):btn("새 주문 흐름 켜기 미리보기","flow-enable",true))+'</div></div></section>';
}
function openFlowEnable(){
  if(typeof flowReconcile!=="function"){notify("주문 흐름 코드를 불러오지 못했습니다. 새로고침해 주세요.");return;}
  const preview=flowReconcile(store.orders,store.orders,{},false);
  const counts=new Map();for(const o of preview)counts.set(o.flow,(counts.get(o.flow)||0)+1);
  const changed=preview.filter((o,i)=>o.status!==store.orders[i].status).length;
  const rows=flowStates.map(f=>'<tr><td>'+esc(f)+'</td><td class="money">'+fmt.format(counts.get(f)||0)+'</td></tr>').join("");
  formDialog("새 주문 흐름 켜기",
    '<p class="wide">주문 '+fmt.format(store.orders.length)+'건에 새 상태를 채웁니다. 기존 상태가 바뀌는 주문(송장이 있는 신규 → 포장중) '+fmt.format(changed)+'건.</p>'+
    '<div class="wide table-wrap"><table><thead><tr><th>새 상태</th><th class="money">주문 수</th></tr></thead><tbody>'+rows+'</tbody></table></div>'+
    '<p class="wide muted">저장하기 전에 현재 데이터를 JSON 파일로 내려받습니다. 되돌리기는 이 화면의 "되돌리기" 버튼으로 할 수 있습니다.</p>'+
    field("확인 문구 ‘켜기’","confirm","",false,0,true),
    async values=>{
      if(values.confirm!=="켜기")throw Error("확인 문구를 입력해 주세요.");
      downloadBlob("marketdesk-"+names[business]+"-flow-backup-"+day()+".json",new Blob([JSON.stringify({rev,data:store})],{type:"application/json"}));
      const {stockAt,...settings}=store.flowSettings||{};   // 재고 원장은 따로 다시 켭니다
      await commit({...store,flowVersion:2,flowSettings:{...settings,cutoverAt:new Date().toISOString(),autoCancelApprove:false}});
    },"켜기","새 주문 흐름을 켰습니다.");
}
// 지비 재고 원장: 켜기·되돌리기·재고 조정
function ledgerPanel(){
  const on=ledgerActive();
  const at=store.flowSettings?.stockAt;
  return '<section class="panel"><div class="settings"><h2>재고 원장</h2><p class="muted">'+
    (on?'켜짐'+(at?' · '+esc(new Date(at).toLocaleString("ko-KR",{timeZone:"Asia/Seoul",dateStyle:"medium",timeStyle:"short"}))+' 부터':'')+'. 출고(출고·전송완료)된 주문만 실재고에서 빠지고, 출고 전 주문은 예약으로 잡힙니다. 반품은 회수 확인에서 양품만 재고로 돌아옵니다.'
      :'꺼짐. 켜면 출고된 주문만 실재고에서 빼고 출고 전 주문은 예약으로 따로 보여 줍니다. 반품 불량은 재고로 돌아오지 않습니다. 지금의 누적 입고 수량이 기초재고가 됩니다.')+
    '</p><div class="buttons">'+(on?btn("재고 조정","ledger-adjust")+btn("되돌리기","ledger-disable"):btn("재고 원장 켜기 미리보기","ledger-enable",true))+'</div></div></section>';
}
function openLedgerEnable(){
  if(typeof ledgerLevelMap!=="function"){notify("재고 원장 코드를 불러오지 못했습니다. 새로고침해 주세요.");return;}
  const preview={...store,flowSettings:{...(store.flowSettings||{}),stockAt:new Date().toISOString()}};
  const levels=ledgerLevelMap(preview);
  const rows=store.products.map(p=>{
    const l=levels.get(p.sku)||{out:0,reserved:0,available:p.units};
    const before=p.units-stockUsed(store,p.sku);
    return '<tr><td>'+esc(p.name)+'<span class="sub">'+esc(p.sku)+'</span></td><td class="money">'+fmt.format(p.units)+'</td><td class="money">'+fmt.format(l.out)+'</td><td class="money">'+fmt.format(l.reserved)+'</td><td class="money">'+fmt.format(before)+'</td><td class="money"><b>'+fmt.format(l.available)+'</b></td></tr>';
  }).join("");
  formDialog("재고 원장 켜기",
    '<p class="wide">상품 '+fmt.format(store.products.length)+'개의 누적 입고 수량을 기초재고로 기록합니다. 판매 가능 수량은 아래처럼 계산됩니다.</p>'+
    '<div class="wide table-wrap"><table><thead><tr><th>상품</th><th class="money">누적 입고</th><th class="money">출고</th><th class="money">예약</th><th class="money">지금 판매 가능</th><th class="money">켠 뒤 판매 가능</th></tr></thead><tbody>'+(rows||'<tr><td colspan="6">등록한 상품이 없습니다.</td></tr>')+'</tbody></table></div>'+
    '<p class="wide muted">저장하기 전에 현재 데이터를 JSON 파일로 내려받습니다. 켠 뒤에는 상품 수정 창에서 누적 입고 수량을 바꿀 수 없고, 재고내역의 "재고 조정"으로 바꿉니다.</p>'+
    field("확인 문구 ‘켜기’","confirm","",false,0,true),
    async values=>{
      if(values.confirm!=="켜기")throw Error("확인 문구를 입력해 주세요.");
      downloadBlob("marketdesk-"+names[business]+"-stock-backup-"+day()+".json",new Blob([JSON.stringify({rev,data:store})],{type:"application/json"}));
      await commit({...store,flowSettings:{...(store.flowSettings||{}),stockAt:new Date().toISOString()}});
    },"켜기","재고 원장을 켰습니다.");
}
function openLedgerDisable(){
  formDialog("재고 원장 되돌리기",
    '<p class="wide">끄면 예전 방식(포장중·발송완료·마켓 주문을 차감, 반품은 모두 복원)으로 계산합니다. 기록한 원장 내역은 지우지 않고 남겨 둡니다.</p>'+
    field("확인 문구 ‘되돌리기’","confirm","",false,0,true),
    async values=>{
      if(values.confirm!=="되돌리기")throw Error("확인 문구를 입력해 주세요.");
      const {stockAt,...settings}=store.flowSettings||{};
      await commit({...store,flowSettings:settings});
    },"되돌리기","재고 원장을 껐습니다.");
}
function openLedgerAdjust(){
  if(!ledgerActive()){notify("재고 원장이 꺼져 있습니다.");return;}
  if(!store.products.length){notify("등록한 상품이 없습니다.");return;}
  const levels=ledgerLevelMap(store);
  const form=formDialog("재고 조정",
    select("상품","sku",store.products.map(p=>[p.sku,p.name+" ("+p.sku+") · 실재고 "+fmt.format(levels.get(p.sku)?.onHand??p.units)]),store.products[0].sku)+
    field("실사 수량 (실제 있는 개수)","count","",true,0,true)+
    field("사유","note","",false,0,true)+
    '<p class="wide muted" data-ledger-diff aria-live="polite"></p>',
    async values=>{
      const product=store.products.find(p=>p.sku===values.sku);
      if(!product)throw Error("상품을 선택해 주세요.");
      const count=Number(values.count),note=values.note.trim().slice(0,60);
      if(!Number.isInteger(count)||count<0)throw Error("실사 수량은 0 이상의 정수로 입력해 주세요.");
      if(!note)throw Error("사유를 입력해 주세요.");
      const onHand=ledgerLevels(store,product.sku).onHand,qty=count-onHand;
      if(!qty)throw Error("실재고와 같아 바꿀 것이 없습니다.");
      if(product.units+qty<0)throw Error("누적 입고 수량이 0보다 작아집니다. 수량을 확인해 주세요.");
      const at=new Date().toISOString();
      await commit({...store,products:store.products.map(p=>p===product?{...p,units:p.units+qty}:p),
        stockLedger:[...(store.stockLedger||[]),{id:"adj:"+crypto.randomUUID(),kind:"조정",sku:product.sku,qty,date:day(),at,note}]});
      return product.name+" 실재고를 "+fmt.format(count)+"개로 조정했습니다 ("+(qty>0?"+":"")+fmt.format(qty)+").";
    },"조정");
  const show=()=>{
    const sku=form.elements.sku.value,count=form.elements.count.value;
    const onHand=levels.get(sku)?.onHand??0;
    form.querySelector("[data-ledger-diff]").textContent="현재 실재고 "+fmt.format(onHand)+(count===""?"":" → 변동 "+(count-onHand>0?"+":"")+fmt.format(count-onHand));
  };
  form.addEventListener("input",show);show();
}
function openFlowDisable(){
  const count=f=>store.orders.filter(o=>o.flow===f).length;
  formDialog("새 주문 흐름 되돌리기",
    '<p class="wide">끄면 예전 방식으로 돌아갑니다. 출고 '+fmt.format(count("출고"))+'건, 취소요청 '+fmt.format(count("취소요청"))+'건, 출고후취소 '+fmt.format(count("출고후취소"))+'건이 있습니다. 끄면 취소요청은 "취소", 출고는 "발송완료"로만 보입니다.</p>'+
    field("확인 문구 ‘되돌리기’","confirm","",false,0,true),
    async values=>{
      if(values.confirm!=="되돌리기")throw Error("확인 문구를 입력해 주세요.");
      await commit({...store,flowVersion:null});
    },"되돌리기","새 주문 흐름을 껐습니다.");
}
function feeSettings(){
  const rows=[...(store.customChannels||[]).slice().reverse(),...channels].filter(name=>businessChannels().includes(name));
  return '<section class="panel"><div class="settings"><h2>판매처 수수료율</h2><ul class="channel-list">'+
    rows.map(name=>{const rate=registeredFeeRate(name);return '<li><div class="channel-name"><strong>'+esc(name)+'</strong><small class="muted">'+(rate===undefined?"미등록 · 기본 "+defaultFeeRate+"%":"등록됨")+'</small></div>'+
      '<div class="buttons"><input type="number" name="channel-fee" data-channel="'+esc(name)+'" min="0" max="100" step="0.01" inputmode="decimal" value="'+(rate??"")+'" placeholder="수수료율" aria-label="'+esc(name)+' 수수료율 (%)"> <span class="muted">%</span></div></li>';}).join("")+
    '</ul></div></section>';
}
function marketSettings(){
  const title='<h2>오픈마켓 API · '+esc(names[business])+'</h2>';
  const wrap=content=>'<section class="panel"><div class="settings">'+title+content+'</div></section>';
  if(demo)return wrap('<p class="muted">샘플 모드를 종료하면 실제 API 설정을 사용할 수 있습니다.</p>');
  if(!marketLoaded)return wrap('<p class="muted">판매처 설정을 확인하는 중입니다.</p>');
  if(marketError)return wrap('<p class="muted">'+esc(marketError)+'</p><div>'+btn("다시 시도","market-retry")+'</div>');
  return wrap('<p class="muted">판매자 API 키를 저장한 뒤 연결을 확인하세요. 주문 가져오기는 한국시간 기준 오늘 자료를 조회합니다.</p>'+

    '<div class="market-grid">'+
      Object.entries(marketNames).filter(([id])=>businessChannels().includes(({coupang:"쿠팡",naver:"네이버",eleven:"11번가",auction:"옥션",gmarket:"지마켓"})[id])).map(([market,name])=>{
        const connection=marketConnections[market];
        const last=connection?.last_sync?new Date(connection.last_sync).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"}):"";
        const docs=market==="eleven"?"https://openapi.11st.co.kr/openapi/OpenApiFrontMain.tmall":["auction","gmarket"].includes(market)?"https://etapi.gmarket.com/67":market==="coupang"?"https://developers.coupang.com/ko/api/shipments/po-list-query-paging-by-day":"https://apicenter.commerce.naver.com/docs/auth";
        const controls=connection?'<button type="button" data-action="market-test" data-market="'+market+'">연결 확인</button><button type="button" class="primary" data-action="market-sync" data-market="'+market+'">주문 가져오기</button>':"";
        return '<article class="market-card"><h3>'+name+'</h3><p class="muted">'+
          (connection?"API 키 저장됨":"API 키 등록 필요")+(last?" · 마지막 수집 "+esc(last):"")+'</p>'+
          '<a class="market-doc" href="'+docs+'" target="_blank" rel="noopener">공식 API 안내</a>'+
          '<div class="buttons"><button type="button" data-action="market-key" data-market="'+market+'">'+(connection?"API 키 변경":"API 키 등록")+'</button>'+controls+'</div></article>';
      }).join("")+'</div>');
}
const collectionResults=new Map();
let collectionDays=7;
const collectionDayOptions=[1,3,7,14];
const collectionSpan=dates=>dates.length>1?dates.at(-1).slice(5)+"~"+dates[0].slice(5):dates[0].slice(5);
const collectionSelections=new Map();
const channelProvider={"쿠팡":"coupang","네이버":"naver","11번가":"eleven","옥션":"auction","지마켓":"gmarket"};
const collectionKey=(slot,channel)=>JSON.stringify([slot,channel]);
const collectionProvider=channel=>Object.hasOwn(channelProvider,channel)?channelProvider[channel]:null;
const collectionLinked=market=>!!(market&&marketConnections[market]&&!demo);
const selectedCollectionChannels=()=>[...$("content").querySelectorAll('[name="collect-market"]:checked')].map(input=>input.value);
function collectionSummary(){
  const rows=businessChannels().map(channel=>{
    const result=collectionResults.get(collectionKey(business,channel));
    return result?'<tr><td>'+esc(channel)+'</td><td>'+esc(result)+'</td></tr>':"";
  }).join("");
  return '<section class="panel">'+panelHead("이번 세션 수집 결과")+'<div class="table-wrap"><table><thead><tr>'+th(["판매처","결과"])+'</tr></thead><tbody>'+(rows||'<tr><td colspan="2" class="empty">이 세션에서 실행한 자동수집이 없습니다.</td></tr>')+'</tbody></table></div></section>';
}
function collectionPage(){
  const selected=collectionSelections.get(business);
  const rows=businessChannels().map(name=>{
    const market=collectionProvider(name),linked=collectionLinked(market);
    const checked=(selected?.has(name)??linked)?" checked":"";
    return '<tr><td><input type="checkbox" aria-label="'+esc(name)+' 수집 선택" name="collect-market" value="'+esc(name)+'"'+checked+
      '></td><td><b>'+esc(name)+'</b></td><td>'+(linked?"API 연결":market?"API 키 필요":"파일 수집")+'</td><td>'+btn("파일 열기","import")+'</td><td>'+
      (linked?'<button data-action="collect-one" data-channel="'+esc(name)+'">자동수집</button>':'—')+
      '</td><td>'+esc(collectionResults.get(collectionKey(business,name))||"—")+'</td></tr>';
  }).join("");
  return head("주문수집","선택한 판매처의 최근 "+collectionDays+"일(한국시간) 주문을 가져옵니다. 이미 가져온 주문은 중복 없이 최신 상태로 맞춰집니다.",'<label class="inline-field">수집 기간 <select id="collect-days" aria-label="수집 기간">'+collectionDayOptions.map(n=>'<option value="'+n+'"'+(n===collectionDays?" selected":"")+'>'+(n===1?"오늘":"최근 "+n+"일")+'</option>').join("")+'</select></label> <a class="button" href="#setup">판매처 관리</a>')+'<section class="panel">'+panelHead("판매처별 수집",btn("모두 선택","collect-all")+btn("모두 해제","collect-none")+btn("선택 자동수집","collect-selected",true))+(marketError?'<div class="note">'+esc(marketError)+' '+btn("다시 시도","market-retry")+'</div>':'')+'<div class="table-wrap"><table><thead><tr>'+th(["선택","판매처","연결 상태","수동 입력","자동 수집","수집 결과"])+'</tr></thead><tbody>'+rows+'</tbody></table></div></section>';
}
async function collectSelected(channels){
  if(!channels.length){notify("수집할 판매처를 선택해 주세요.");return;}
  const target=business;
  const connected=[];
  for(const channel of channels){
    const market=collectionProvider(channel);
    if(collectionLinked(market))connected.push([channel,market]);
    else collectionResults.set(collectionKey(target,channel),market?"API 연결 필요 · 판매처 관리에서 설정":"파일 열기로 주문 가져오기");
  }
  if(!connected.length){
    render();
    notify("자동수집 가능한 판매처가 없습니다. 판매처별 수집 결과를 확인해 주세요.");
    return;
  }
  busy=true;renderBusiness();
  const dates=recentDays(day(),collectionDays);
  try{
    for(const [channel,market] of connected){
      const key=collectionKey(target,channel);
      const sum={added:0,updated:0,skipped:0};const done=[];let failed="";
      for(const date of dates){
        collectionResults.set(key,"수집 중… "+(done.length+1)+"/"+dates.length+"일");render();
        if(done.length&&(market==="auction"||market==="gmarket"))await new Promise(resolve=>setTimeout(resolve,5200));
        try{const r=await marketCall({market,action:"sync",date},target);sum.added+=r.added||0;sum.updated+=r.updated||0;sum.skipped+=r.skipped||0;done.push(date);}
        catch(error){failed=date.slice(5)+" 실패: "+error.message;break;}
      }
      const counts="신규 "+sum.added+" · 갱신 "+sum.updated+" · 확인 필요 "+sum.skipped;
      collectionResults.set(key,!done.length?failed:counts+" · "+collectionSpan(done)+" 완료"+(failed?", "+failed:""));
    }
    await load(target);
  }finally{busy=false;render();}
}
function invoiceImportPage(){return head(tasks.invoices[0],"판매처·주문번호·주문상품번호로 주문을 찾아 택배사와 송장번호를 등록합니다.",formatButtons("송장 양식","invoice-template")+btn("송장 CSV·엑셀 가져오기","import-invoices",true))+'<section class="panel">'+panelHead("등록된 송장")+orderTable(periodOrders("invoices").filter(o=>o.tracking),true)+'</section>';}
async function importInvoices(file){
  const source=store;
  const [header,...rows]=await readTable(file);
  if(store!==source||switching)throw Error("사업자가 변경되었습니다. 파일을 다시 선택해 주세요.");
  const columns=["판매처","주문번호","주문상품번호","택배사","송장번호"].map(h=>header?.findIndex(value=>value.trim()===h)??-1);
  if(columns.some(i=>i<0)||!rows.length)throw Error("판매처, 주문번호, 주문상품번호, 택배사, 송장번호 열과 데이터가 필요합니다.");
  const byKey=new Map(store.orders.map(o=>[key(o),o])),changes=new Map();
  for(const [index,row] of rows.entries()){
    const [channel,number,line,carrier,tracking]=columns.map(i=>(row[i]||"").trim());
    const order=byKey.get(key({channel,number,line}));
    if(!order||!tracking||!carrier||tracking.length>120||carrier.length>120||["취소","반품"].includes(order.status)||changes.has(order.id)||(order.tracking&&order.tracking!==tracking))throw Error((index+2)+"행의 주문, 중복 또는 기존 송장번호를 확인해 주세요.");
    changes.set(order.id,{...order,tracking,carrier});
  }
  const result=await commit({...store,orders:store.orders.map(o=>changes.get(o.id)||o)},undefined,undefined,true);
  notify(result||changes.size+"건의 송장번호를 가져왔습니다.");
}
const purchasePaymentStatuses={unpaid:"미결제",partial:"일부 결제",paid:"결제 완료"};
const purchaseTypes={bulk:"벌크 원재료",special:"특이 제품",supplies:"기타 부자재"};
const purchaseSupply=row=>Math.round(Math.round(row.qty*1000)*row.price/1000);
function purchases(){
  const {start,end}=dateRange("purchases");
  const rows=sorted((store.purchases||[]).filter(row=>(!start||row.date>=start)&&(!end||row.date<=end)));
  const supply=rows.reduce((sum,row)=>sum+purchaseSupply(row),0);
  const vat=rows.reduce((sum,row)=>sum+(row.vat??0),0);
  const body=rows.map(row=>{
    const amount=purchaseSupply(row), total=amount+(row.vat??0);
    const paid=row.paidAmount??(row.paymentStatus==="paid"?total:row.paymentStatus==="unpaid"?0:null);
    return '<tr><td>'+esc(row.date)+'</td><td>'+esc(row.supplier)+'</td><td>'+esc(purchaseTypes[row.type]||"미분류")+'</td>'+
      '<td><b>'+esc(row.name)+'</b></td><td class="money">'+fmt.format(row.qty)+' '+esc(row.unit)+'</td>'+
      '<td class="money">'+(row.totalWeightKg==null?"—":fmt.format(row.totalWeightKg)+" kg")+'</td>'+
      '<td class="money">'+(row.packsPerBox==null?"—":fmt.format(row.packsPerBox)+"개")+'</td>'+
      money(row.price)+money(amount)+(row.vat==null?'<td class="money">—</td>':money(row.vat))+
      money(total)+'<td>'+esc(purchasePaymentStatuses[row.paymentStatus]||"미확인")+'</td>'+
      (paid===null?'<td class="money">—</td><td class="money">—</td>':money(paid)+money(total-paid))+
      '<td>'+esc(row.paymentDueDate||"—")+'</td><td>'+esc(row.memo)+'</td><td><button class="short" data-action="purchase-entry" data-id="'+esc(row.id)+'">수정·원본</button></td></tr>';
  }).join("");
  const own=business==="2";
  return head(pageLabel('purchases',purchaseGroupWord()),"벌크 원재료와 특이 제품의 매입 내역을 관리합니다.",
    own?officeLink("purchaseStatement","거래명세서 등록")+btn(bplus+" 수동 등록","purchase-entry",true)
       :officeLink("bulkMaterials","벌크 원재료 목록")+btn(bplus+" 사입 등록","purchase-entry",true))+
    '<section class="panel">'+panelHead((own?"매입내역":"매입 내역")+" · "+rows.length+"건",
      '<strong>공급가액 '+won(supply)+' · 부가세 '+won(vat)+' · 합계 '+won(supply+vat)+'</strong>')+
    '<div class="table-wrap"><table><thead><tr>'+th(["매입일",supplierWord(),"구분","품목","!수량","!총 중량","!박스당 포장 수","!공급 단가","!공급가액","!부가세","!합계","결제 여부","!누적 결제액","!남은 잔액","결제 예정일","메모","작업"])+'</tr></thead><tbody>'+
    (body||'<tr><td class="empty" colspan="17">선택한 기간에 매입 내역이 없습니다.</td></tr>')+'</tbody></table></div></section>';
}
function creditLedgerData(purchases,suppliers=[]){
  const rows=purchases.map(row=>{
    const total=row.vat==null?null:purchaseSupply(row)+row.vat;
    const paid=row.paidAmount??(row.paymentStatus==='paid'?total:row.paymentStatus==='unpaid'?0:null);
    return {row,total,paid,balance:row.paymentStatus==='paid'?0:total===null||paid===null?null:total-paid};
  }).filter(item=>item.balance===null||item.balance>0);
  const groups=new Map(suppliers.filter(item=>item.name).map(item=>[item.name,{name:item.name,count:0,balance:0,unknown:0}]));
  for(const item of rows){
    const name=item.row.supplier||'미지정',group=groups.get(name)||{name,count:0,balance:0,unknown:0};
    group.count++;if(item.balance===null)group.unknown++;else group.balance+=item.balance;
    groups.set(name,group);
  }
  return {rows,groups:[...groups.values()].sort((a,b)=>a.name.localeCompare(b.name,'ko')),balance:rows.reduce((sum,item)=>sum+(item.balance??0),0),unknown:rows.filter(item=>item.balance===null).length};
}
function creditLedger(){
  const ledger=creditLedgerData(store.purchases||[],officeRows('suppliers'));
  const groups=ledger.groups.map(group=>[esc(group.name),fmt.format(group.count)+'건',won(group.balance),group.unknown?fmt.format(group.unknown)+'건':'—']);
  const rows=ledger.rows.slice().sort((a,b)=>(a.row.paymentDueDate||'9999').localeCompare(b.row.paymentDueDate||'9999')||b.row.date.localeCompare(a.row.date)).map(({row,total,paid,balance})=>[
    esc(row.date),esc(row.supplier||'미지정'),esc(row.name),total===null?'부가세 미확인':won(total),paid===null?'미확인':won(paid),balance===null?'미확인':won(balance),esc(row.paymentDueDate||'—'),esc(purchasePaymentStatuses[row.paymentStatus]||'미확인'),'<button class="short" data-action="purchase-entry" data-id="'+esc(row.id)+'">결제·수정</button>'
  ]);
  return officeHeading(pageLabel('creditLedger','외상장부'),officeLink('purchases','사입 목록')+btn('사입 등록','purchase-entry',true))+
    officePanel('미지급 현황 · '+ledger.rows.length+'건','<p class="totals">확인된 미지급 잔액 <strong>'+won(ledger.balance)+'</strong> · 잔액 미확인 '+ledger.unknown+'건</p>'+officeTable([supplierWord(),'건수','!미지급 잔액','잔액 미확인'],groups))+
    officePanel('외상 상세',officeTable(['매입일',supplierWord(),'품목','!매입 합계','!누적 결제액','!미지급 잔액','결제 예정일','결제 상태','작업'],rows));
}
function purchaseSupplies(){
  const rows=sorted((store.purchases||[]).filter(row=>row.type==='supplies')).map(row=>{
    const total=purchaseSupply(row)+(row.vat??0);
    const own=business==="2";
    return [esc(row.date),esc(row.supplier),esc(row.name),fmt.format(row.qty)+' '+esc(row.unit),won(row.price),won(total),esc(purchasePaymentStatuses[row.paymentStatus]||'미확인'),...(own?[esc(row.updatedAt||"—")]:[]),'<button class="short" data-action="purchase-entry" data-id="'+esc(row.id)+'">수정·원본</button>'];
  });
  return officeHeading(pageLabel('purchaseSupplies','기타 부자재'),(business==="2"?"":officeLink('purchases','사입 목록'))+'<button class="primary" data-action="purchase-entry" data-type="supplies">부자재 등록</button>')+
    officePanel('부자재 매입 내역 · '+rows.length+'건',officeTable(['매입일',supplierWord(),'품목','수량','!공급 단가','!합계','결제 상태',...(business==="2"?['최종수정일']:[]),'작업'],rows));
}
let statementApplied=0,statementDraft=null,statementOperation=null,statementScanner={frame:null,ready:false};
const statementUnitsList=["kg","봉","개","박스"];
function statementEmpty(){return {date:day(),supplier:"",rows:[],status:"",text:""};}
function statementRowHtml(row,index){
  const products=store.products||[];
  const attrs='data-statement-row="'+index+'" data-statement-field=';
  return '<tr><td><input type="checkbox" '+attrs+'"use"'+(row.use?' checked':'')+' aria-label="재고에 반영"></td>'+
    '<td><input '+attrs+'"name" list="statement-materials" value="'+esc(row.name)+'" maxlength="120" aria-label="품목명"></td>'+
    '<td><select '+attrs+'"target" aria-label="반영 대상">'+
      '<option value="">반영 안 함</option><option value="m"'+(row.target==="m"?' selected':'')+'>벌크 원재료 재고 (kg)</option>'+
      '<optgroup label="상품 재고">'+products.map(p=>'<option value="p:'+esc(p.sku)+'"'+(row.target==="p:"+p.sku?' selected':'')+'>'+esc(p.name+" ("+p.sku+")")+'</option>').join("")+'</optgroup></select></td>'+
    '<td><input type="number" min="0" step="any" '+attrs+'"qty" value="'+esc(row.qty)+'" aria-label="수량"></td>'+
    '<td><select '+attrs+'"unit" aria-label="단위">'+options(statementUnitsList,row.unit)+'</select></td>'+
    '<td><input type="number" min="0" step="any" '+attrs+'"specKg" value="'+esc(row.specKg)+'" aria-label="박스당 kg"></td>'+
    '<td><input type="number" min="0" step="1" '+attrs+'"price" value="'+esc(row.price)+'" aria-label="공급 단가"></td>'+
    '<td><input type="number" min="0" step="1" '+attrs+'"vat" value="'+esc(row.vat)+'" aria-label="부가세"></td></tr>';
}
function purchaseStatement(){
  const draft=statementDraft??=statementEmpty();
  const history=(store.purchases||[]).filter(row=>row.sku||row.statement).sort((a,b)=>b.date.localeCompare(a.date));
  const names=new Map((store.products||[]).map(p=>[p.sku,p.name]));
  const rows=draft.rows;
  const summary=rows.filter(r=>r.use&&r.target).length;
  return officeHeading(business==="2"?"거래명세서 등록":"매입관리",business==="2"?"":officeLink("purchases","사입 목록")+officeLink("stock","상품순익 / 재고 확인"))+
    '<section class="panel">'+panelHead("1. 거래명세서 올리기")+'<div class="settings">'+
    '<label>PDF·JPG 거래명세서<input type="file" id="statement-file" accept=".pdf,.jpg,.jpeg,application/pdf,image/jpeg"></label>'+
    '<div class="buttons"><button type="button" class="short" id="statement-cancel" data-action="statement-cancel" hidden>읽기 중지</button></div>'+
    '<p class="muted" id="statement-status" role="status">'+esc(draft.status||"앞 5쪽까지 읽어 품목, 수량, 단가를 표로 만듭니다. 스캔 이미지는 글자 인식으로 읽어 시간이 걸릴 수 있습니다.")+'</p>'+
    '<details'+(draft.text&&!rows.length?' open':'')+'><summary>'+(draft.text?'문서에서 읽은 내용 (품목이 잘못 잡히면 여기서 고쳐 다시 분석)':'문서가 읽히지 않으면 내용을 붙여넣어 분석')+'</summary>'+
    '<textarea id="statement-text" rows="6" style="width:100%;margin:8px 0" placeholder="품목 수량 단가 공급가액 순서의 줄을 붙여넣어 주세요.">'+esc(draft.text)+'</textarea>'+
    btn("붙여넣은 내용 분석","statement-parse")+'</details></div></section>'+
    '<section class="panel">'+panelHead("2. 읽은 내용 확인 · "+rows.length+"개 품목",
      rows.length?btn("초기화","statement-reset"):"")+
    '<form id="statement-form" class="fields">'+
    '<label>매입일<input type="date" id="statement-date" value="'+esc(draft.date)+'"></label>'+
    '<label>'+supplierWord()+'<input id="statement-supplier" list="office-suppliers" value="'+esc(draft.supplier)+'" maxlength="120"><datalist id="office-suppliers">'+
      officeRows("suppliers").map(item=>'<option value="'+esc(item.name)+'"></option>').join("")+'</datalist></label></form>'+
    '<datalist id="statement-materials">'+activeBulkMaterials().map(item=>'<option value="'+esc(item.name)+'"></option>').join("")+'</datalist><div class="table-wrap"><table class="statement-table"><thead><tr>'+th(["반영","품목명","반영 대상","!수량","단위","!박스당 kg","!공급 단가","!부가세"])+'</tr></thead><tbody>'+
    (rows.length?rows.map(statementRowHtml).join(""):'<tr><td class="empty" colspan="8">거래명세서를 올리면 품목이 여기에 표시됩니다.</td></tr>')+'</tbody></table></div>'+
    '<div class="settings"><p class="muted">상품에 연결한 품목은 “누적 입고 기준수량”에 수량이 더해지고, 벌크 원재료는 박스 수 × 박스당 kg 만큼 원재료 재고가 늘어납니다. 두 경우 모두 사입 목록에 기록됩니다. 값을 확인한 뒤 반영하세요.</p>'+
    '<div class="form-error" id="statement-error" role="alert"></div>'+
    '<div><button type="button" class="primary" data-action="statement-apply"'+(summary?'':' disabled')+'>재고에 반영 ('+summary+'건)</button></div></div></section>'+
    '<section class="panel">'+panelHead("재고 반영 내역 · "+history.length+"건"+(business==="2"&&statementApplied&&!rows.length?" (성공)":""))+
    officeTable(["매입일",supplierWord(),"품목","반영 대상","!반영 수량","!공급가액"],history.map(row=>[
      esc(row.date),esc(row.supplier),esc(row.name),esc(row.sku?(names.get(row.sku)||row.sku):"벌크 원재료 "+(row.totalWeightKg!=null?fmt.format(row.totalWeightKg)+"kg":"")),
      fmt.format(row.qty)+" "+esc(row.unit),won(purchaseSupply(row))]))+'</section>'+
    (business==="2"?'<div class="buttons">'+officeLink("purchases","매입 리스트")+'</div>':"");
}
function statementApplyRows(draft){
  const picked=draft.rows.filter(row=>row.use&&row.target);
  if(!picked.length)throw Error("재고에 반영할 품목을 선택해 주세요.");
  if(!/^\d{4}-\d{2}-\d{2}$/.test(draft.date))throw Error("매입일을 입력해 주세요.");
  if(!draft.supplier.trim())throw Error(supplierWord()+"를 입력해 주세요.");
  const skuTotals=new Map();
  const records=picked.map(row=>{
    const name=row.name.trim(),qty=Number(row.qty),price=Number(row.price),vat=row.vat===""||row.vat==null?0:Number(row.vat);
    if(!name)throw Error("품목명을 입력해 주세요.");
    if(!Number.isFinite(qty)||qty<=0)throw Error(name+": 수량을 확인해 주세요.");
    if(!Number.isSafeInteger(price)||price<0||!Number.isSafeInteger(vat)||vat<0)throw Error(name+": 단가와 부가세는 0 이상의 정수로 입력해 주세요.");
    const base={id:crypto.randomUUID(),date:draft.date,supplier:draft.supplier.trim(),name,memo:"거래명세서 재고 반영",statement:true,price,vat,paymentStatus:"unpaid"};
    if(row.target==="m"){
      const specKg=Number(row.specKg);
      if(!Number.isInteger(qty))throw Error(name+": 박스 수는 정수여야 합니다.");
      if(!(specKg>0))throw Error(name+": 박스당 kg을 입력해 주세요.");
      const totalWeightKg=Math.round(specKg*qty*1000)/1000;
      if(totalWeightKg<0.001||totalWeightKg>1000000)throw Error(name+": 총 중량을 확인해 주세요.");
      return {...base,type:"bulk",unit:"박스",qty,totalWeightKg,packsPerBox:1};
    }
    const sku=row.target.slice(2);
    if(!Number.isInteger(qty))throw Error(name+": 상품 재고는 정수 수량으로 반영됩니다. 수량을 정수로 고쳐 주세요.");
    skuTotals.set(sku,(skuTotals.get(sku)||0)+qty);
    return {...base,type:"special",unit:row.unit,qty,sku};
  });
  return {records,skuTotals};
}
async function applyStatement(){
  const draft=statementDraft;
  const {records,skuTotals}=statementApplyRows(draft);
  const products=store.products.map(p=>skuTotals.has(p.sku)?{...p,units:p.units+skuTotals.get(p.sku)}:p);
  const at=new Date().toISOString();
  const incoming=ledgerActive()?records.filter(r=>r.sku&&store.products.some(p=>p.sku===r.sku)).map(r=>({id:"in:"+r.id,kind:"입고",sku:r.sku,qty:r.qty,date:r.date,at,note:(r.supplier+" "+r.name).slice(0,120),ref:r.id})):[];
  await commit({...store,products,purchases:[...records,...(store.purchases||[])],...(incoming.length?{stockLedger:[...(store.stockLedger||[]),...incoming]}:{})});
  const count=records.length;
  statementDraft=statementEmpty();
  statementApplied=count;
  render();
  notify("거래명세서 "+count+"개 품목을 재고에 반영했습니다.");
}
function fillStatement(text,statusText){
  statementApplied=0;
  const draft=statementDraft??=statementEmpty();
  const parsed=parseStatement(text);
  if(parsed.date)draft.date=parsed.date;
  if(parsed.supplier)draft.supplier=parsed.supplier;
  const materials=activeBulkMaterials().map(item=>({sku:item.name,name:item.name}));
  draft.rows=parsed.items.map(item=>{
    const sku=matchStatementProduct(item.name,store.products||[]);
    const material=item.specKg?matchStatementProduct(item.name,materials):"";
    const target=sku?"p:"+sku:item.specKg?"m":"";
    // 같은 이름의 원재료가 이미 있으면 그 이름으로 맞춰 재고가 합산되게 합니다.
    const name=!sku&&material?material:item.name;
    const price=Math.round(item.supply/item.qty);
    // 합계가 명세서와 정확히 맞도록 부가세는 합계에서 공급가액을 뺀 값으로 둡니다.
    return {name,qty:item.qty,unit:item.unit,specKg:item.specKg??"",price,vat:item.total-Math.round(price*item.qty),target,use:Boolean(target)};
  });
  const unmatched=draft.rows.filter(r=>!r.target).length;
  const check=parsed.totalMatches===false?" 명세서 합계 "+won(parsed.totals.total)+"와 품목 합계 "+won(parsed.items.reduce((t,i)=>t+i.total,0))+"가 다릅니다. 빠진 품목이 없는지 확인해 주세요.":parsed.totalMatches?" 명세서 합계와 일치합니다.":"";
  draft.status=statusText+" · "+(parsed.items.length?parsed.items.length+"개 품목을 찾았습니다."+(unmatched?" 반영 대상을 정하지 못한 "+unmatched+"개는 직접 선택해 주세요.":"")+check:"품목 줄을 찾지 못했습니다. 아래에 문서에서 읽은 내용을 표시했습니다. 이 내용을 알려주시면 양식에 맞게 인식 규칙을 추가할 수 있습니다.");
  render();
}
async function readStatementFile(file){
  const error=purchaseDocumentError(file);
  const status=$("statement-status");
  if(error){status.textContent=error;return;}
  statementOperation?.abort();
  const controller=new AbortController();
  statementOperation=controller;
  $("statement-cancel").hidden=false;
  status.textContent=file.name+" 읽는 중입니다…";
  try{
    const {text,pagesRead,totalPages}=await scanPurchaseFile(statementScanner,file,/\.pdf$/i.test(file.name)?5:1,controller.signal,
      message=>{if(!controller.signal.aborted&&$("statement-status"))$("statement-status").textContent=message;});
    if(controller.signal.aborted)return;
    (statementDraft??=statementEmpty()).text=text.trim();
    fillStatement(text,file.name+(totalPages>pagesRead?" · "+totalPages+"쪽 중 앞 "+pagesRead+"쪽":""));
  }catch(error){
    if(!controller.signal.aborted&&$("statement-status"))$("statement-status").textContent=error.message;
  }finally{
    if(statementOperation===controller){statementOperation=null;if($("statement-cancel"))$("statement-cancel").hidden=true;}
  }
}

// 원재료는 입고(+)와 생산 사용(−)을 날짜순으로 쌓아 재고 변화를 보여주고, 상품은 입고 내역과 현재 재고를 보여줍니다.
function stockHistory(){
  const {start,end}=dateRange("stockHistory");
  const inRange=date=>(!start||date>=start)&&(!end||date<=end);
  const entries=[];
  (store.purchases||[]).forEach((row,index)=>{
    if(row.type==="bulk"&&row.totalWeightKg!==undefined)
      entries.push({date:row.date,order:index,name:rawStockKey(row.name),kind:"입고",who:row.supplier,delta:Math.round(row.totalWeightKg*1000)});
  });
  (store.production||[]).forEach((row,index)=>{
    for(const item of row.recipe?.materials||[])
      entries.push({date:row.date,order:100000+index,name:rawStockKey(item.name),kind:"생산 사용",who:row.name,delta:-rawStockUse(item,row.qty)});
  });
  entries.sort((a,b)=>a.date.localeCompare(b.date)||b.order-a.order);
  const balance=new Map();
  for(const entry of entries){
    balance.set(entry.name,(balance.get(entry.name)||0)+entry.delta);
    entry.balance=balance.get(entry.name);
  }
  const signed=grams=>(grams>0?"+":"−")+rawKg(Math.abs(grams));
  const rawRows=entries.filter(entry=>inRange(entry.date)).map(entry=>[
    esc(entry.date),esc(entry.kind),esc(entry.name),esc(entry.who),'<span class="'+(entry.delta<0?"danger":"")+'">'+signed(entry.delta)+'</span>',rawKg(entry.balance)]);
  const names=new Map((store.products||[]).map(p=>[p.sku,p.name]));
  const productRows=(store.purchases||[]).filter(row=>row.sku&&inRange(row.date)).sort((a,b)=>a.date.localeCompare(b.date)).map(row=>[
    esc(row.date),esc(row.supplier),esc(row.name),esc(names.get(row.sku)||row.sku),"+"+fmt.format(row.qty)+" "+esc(row.unit)]);
  const finalRaw=[...rawStockBalances(store.purchases,store.production).values()].sort((a,b)=>a.name.localeCompare(b.name,"ko"));
  const finalProducts=(store.products||[]).map(p=>[esc(p.name)+'<span class="sub">'+esc(p.sku)+'</span>',fmt.format(p.units),fmt.format(stockUsed(store,p.sku)),'<b>'+fmt.format(p.units-stockUsed(store,p.sku))+'</b>']);
  const ledger=ledgerActive();
  let ledgerPanelHtml="",finalLedger=[];
  if(ledger){
    const levels=ledgerLevelMap(store),onHand=new Map();
    const moves=ledgerMoves(store).map(m=>{onHand.set(m.sku,(onHand.get(m.sku)||0)+m.qty);return {...m,balance:onHand.get(m.sku)};});
    const shown=moves.filter(m=>inRange(m.date)).reverse();
    const delta=m=>m.kind==="반품(불량)"?'<span class="muted">0 (복원 안 함)</span>':'<span class="'+(m.qty<0?"danger":"")+'">'+(m.qty>0?"+":m.qty<0?"−":"")+fmt.format(Math.abs(m.qty))+'</span>';
    ledgerPanelHtml=officePanel("상품 재고 원장 · "+shown.length+"건",officeTable(["날짜","구분","상품","내용","!변동","!변동 후 실재고"],
      shown.map(m=>[esc(m.date),esc(m.kind),esc(names.get(m.sku)||m.sku),esc(m.note),delta(m),fmt.format(m.balance)])),"");
    finalLedger=(store.products||[]).map(p=>{const l=levels.get(p.sku)||{base:p.units,out:0,onHand:p.units,reserved:0,available:p.units};
      return [esc(p.name)+'<span class="sub">'+esc(p.sku)+'</span>',fmt.format(p.units),fmt.format(l.out),fmt.format(l.onHand),fmt.format(l.reserved),'<b class="'+(l.available<=p.limit?"danger":"")+'">'+fmt.format(l.available)+'</b>'];});
  }
  return head(pageLabel('stockHistory',"재고 내역"),"입고와 사용 내역을 날짜순으로 보고, 마지막에 최종 재고를 확인합니다.",officeLink("purchaseStatement","매입관리")+officeLink("stock","상품순익 / 재고 확인")+(ledger?btn("재고 조정","ledger-adjust",true):""))+
    officePanel("원재료 재고 내역 · "+rawRows.length+"건",officeTable(["날짜","구분","원재료","내용","!변동","!변동 후 재고"],rawRows),"")+
    officePanel("상품 입고 내역 · "+productRows.length+"건",officeTable(["날짜",supplierWord(),"품목","연결 상품","!입고 수량"],productRows),"")+
    officePanel("최종 재고 · 원재료 (현재)",officeTable(["원재료","!입고 중량","!생산 사용량","!최종 재고"],finalRaw.map(row=>[esc(row.name),rawKg(row.received),rawKg(row.used),'<b>'+rawKg(row.received-row.used)+'</b>'])))+
    ledgerPanelHtml+
    (ledger?officePanel("최종 재고 · 상품 (현재, 재고 원장)",officeTable(["상품·SKU","!누적 입고","!출고","!실재고","!예약(출고 전 주문)","!판매 가능"],finalLedger))
      :officePanel("최종 재고 · 상품 (현재)",officeTable(["상품·SKU","!누적 입고 기준수량","!출고 반영","!현재 판매 가능"],finalProducts)));
}

let scheduleMonth=day().slice(0,7);
const scheduleColors=[["#c0392b","빨강"],["#e67e22","주황"],["#d4a017","노랑"],["#27ae60","초록"],["#16a085","청록"],["#2980b9","파랑"],["#6c5ce7","보라"],["#d63384","분홍"],["#8d6e63","갈색"],["#546e7a","회색"]];
const scheduleShapes=["●","■","▲","◆","★","▼","✚","♥"];
const defaultScheduleTypes=[{id:"t-order",name:"발주",color:"#2980b9",shape:"■"},{id:"t-in",name:"입고",color:"#27ae60",shape:"▲"},{id:"t-prod",name:"생산",color:"#e67e22",shape:"◆"},{id:"t-ship",name:"발송",color:"#6c5ce7",shape:"●"},{id:"t-pay",name:"결제",color:"#c0392b",shape:"★"},{id:"t-etc",name:"기타",color:"#546e7a",shape:"▼"}];
const scheduleTypes=()=>store.scheduleTypes||defaultScheduleTypes;
const scheduleType=kind=>scheduleTypes().find(type=>type.name===kind)||{name:kind,color:"#546e7a",shape:"▼"};
const typeChip=kind=>{const type=scheduleType(kind);return '<span class="type-chip" style="--c:'+type.color+'"><i>'+type.shape+'</i>'+esc(kind)+'</span>';};
const weekdayNames=["일","월","화","수","목","금","토"];
const pad2=n=>String(n).padStart(2,"0");
function scheduleDueRows(){
  // 사입 목록의 결제 예정일 중 남은 잔액이 있는 건을 스케줄에 함께 보여줍니다.
  return (store.purchases||[]).flatMap(row=>{
    if(!row.paymentDueDate)return [];
    const total=purchaseSupply(row)+(row.vat??0);
    const paid=row.paidAmount??(row.paymentStatus==="paid"?total:0);
    return total-paid>0?[{date:row.paymentDueDate,supplier:row.supplier,name:row.name,left:total-paid}]:[];
  });
}
function schedule(){
  const [year,month]=scheduleMonth.split("-").map(Number);
  const days=new Date(Date.UTC(year,month,0)).getUTCDate();
  const items=(store.schedules||[]).filter(row=>row.date.startsWith(scheduleMonth));
  const due=scheduleDueRows().filter(row=>row.date.startsWith(scheduleMonth));
  const today=day();
  const byKind=scheduleTypes().map(type=>[type.name,items.filter(row=>row.kind===type.name)]).filter(([,rows])=>rows.length);
  const done=items.filter(row=>row.done).length;
  const rows=Array.from({length:days},(_,index)=>{
    const date=scheduleMonth+"-"+pad2(index+1);
    const weekday=new Date(Date.UTC(year,month-1,index+1)).getUTCDay();
    const entries=items.filter(row=>row.date===date).map(row=>
      '<div class="schedule-item'+(row.done?' done':'')+'"><input type="checkbox" data-action="schedule-done" data-id="'+esc(row.id)+'"'+(row.done?' checked':'')+' aria-label="완료">'+
      ''+typeChip(row.kind)+'<span class="schedule-title">'+esc(row.title)+(row.memo?'<span class="sub">'+esc(row.memo)+'</span>':'')+'</span>'+
      '<button type="button" class="short" data-action="schedule-edit" data-id="'+esc(row.id)+'">수정</button>'+
      '<button type="button" class="short danger" data-action="schedule-delete" data-id="'+esc(row.id)+'">삭제</button></div>').join("");
    const dueEntries=due.filter(row=>row.date===date).map(row=>
      '<div class="schedule-item due"><span class="tag wait">결제 예정</span><span class="schedule-title">'+esc(row.supplier)+' · '+esc(row.name)+'<span class="sub">남은 잔액 '+won(row.left)+' (사입 목록)</span></span></div>').join("");
    return '<tr class="'+(weekday===0?"sun ":weekday===6?"sat ":"")+(date===today?"today":"")+'"><td class="schedule-date">'+(index+1)+'일</td><td>'+weekdayNames[weekday]+'</td><td class="schedule-cell">'+(entries+dueEntries||'<span class="muted">—</span>')+
      '</td><td><button type="button" class="short" data-action="schedule-add" data-date="'+date+'">+ 추가</button></td></tr>';
  }).join("");
  return officeHeading("월별 스케줄",
      '<button type="button" data-action="schedule-month" data-dir="-1">이전 달</button><button type="button" data-action="schedule-month" data-dir="0">이번 달</button><button type="button" data-action="schedule-month" data-dir="1">다음 달</button>'+
      btn(bplus+" 스케줄 추가","schedule-add",true))+
    scheduleTypePanel()+
    '<section class="panel"><div class="filters"><label>조회 월 <input type="month" id="schedule-month" value="'+esc(scheduleMonth)+'" aria-label="조회 월"></label>'+
      '<strong>'+year+'년 '+month+'월 · 총 '+items.length+'건 · 완료 '+done+'건'+(due.length?' · 결제 예정 '+due.length+'건':'')+'</strong>'+
      '<span class="muted">'+(byKind.map(([kind,list])=>typeChip(kind)+" "+list.length).join(" ")||"등록된 스케줄이 없습니다.")+'</span></div></section>'+
    '<section class="panel"><div class="table-wrap"><table class="schedule-table"><thead><tr>'+th(["일","요일","스케줄","작업"])+'</tr></thead><tbody>'+rows+'</tbody></table></div></section>';
}
function scheduleTypePanel(){
  const types=scheduleTypes();
  const used=name=>(store.schedules||[]).filter(row=>row.kind===name).length;
  return officePanel("스케줄 타입 · "+types.length+"개",officeTable(["표시","색","모양","!사용 중인 일정","작업"],types.map(type=>[
    typeChip(type.name),
    '<span class="swatch-dot" style="--c:'+type.color+'"></span> '+esc((scheduleColors.find(([hex])=>hex===type.color)||[type.color,type.color])[1]),
    '<span class="shape-dot" style="--c:'+type.color+'">'+type.shape+'</span>',
    used(type.name)+"건",
    '<button type="button" class="short" data-action="schedule-type-edit" data-id="'+esc(type.id)+'">수정</button> <button type="button" class="short danger" data-action="schedule-type-delete" data-id="'+esc(type.id)+'">삭제</button>'])),
    btn(bplus+" 타입 등록","schedule-type-add"));
}
function openScheduleType(id){
  const types=scheduleTypes();
  const row=types.find(type=>type.id===id)||{id:"t-"+crypto.randomUUID().slice(0,8),name:"",color:"",shape:""};
  if(!id&&types.length>=scheduleShapes.length){notify("타입은 최대 "+scheduleShapes.length+"개까지 등록할 수 있습니다.");return;}
  const usedColors=new Set(types.filter(type=>type.id!==row.id).map(type=>type.color));
  const usedShapes=new Set(types.filter(type=>type.id!==row.id).map(type=>type.shape));
  formDialog(id?"스케줄 타입 수정":"스케줄 타입 등록",
    '<label class="wide">타입 이름<input name="name" maxlength="20" value="'+esc(row.name)+'" required></label>'+
    '<fieldset class="wide swatches"><legend>색 (다른 타입과 겹치지 않게 선택)</legend>'+scheduleColors.map(([hex,label])=>
      '<label class="swatch'+(usedColors.has(hex)?" used":"")+'" style="--c:'+hex+'" title="'+label+(usedColors.has(hex)?" · 사용 중":"")+'"><input type="radio" name="color" value="'+hex+'"'+(row.color===hex?" checked":"")+(usedColors.has(hex)?" disabled":"")+' required><span></span><small>'+label+'</small></label>').join("")+'</fieldset>'+
    '<fieldset class="wide swatches"><legend>모양</legend>'+scheduleShapes.map(shape=>
      '<label class="shape-pick'+(usedShapes.has(shape)?" used":"")+'" title="'+(usedShapes.has(shape)?"사용 중":"")+'"><input type="radio" name="shape" value="'+shape+'"'+(row.shape===shape?" checked":"")+(usedShapes.has(shape)?" disabled":"")+' required><span>'+shape+'</span></label>').join("")+'</fieldset>',
    async values=>{
      const name=values.name.trim();
      if(!name)throw Error("타입 이름을 입력해 주세요.");
      if(types.some(type=>type.id!==row.id&&type.name===name))throw Error("같은 이름의 타입이 이미 있습니다.");
      if(!values.color||!values.shape)throw Error("색과 모양을 선택해 주세요.");
      const record={id:row.id,name,color:values.color,shape:values.shape};
      const next=id?types.map(type=>type.id===row.id?record:type):[...types,record];
      const renamed=id&&row.name!==name?(store.schedules||[]).map(item=>item.kind===row.name?{...item,kind:name}:item):store.schedules;
      await commit({...store,scheduleTypes:next,...(renamed?{schedules:renamed}:{})});
    });
}
function deleteScheduleType(id){
  const types=scheduleTypes(), row=types.find(type=>type.id===id);
  if(!row)return;
  const count=(store.schedules||[]).filter(item=>item.kind===row.name).length;
  if(types.length<=1){notify("타입은 최소 1개가 필요합니다.");return;}
  if(count){notify("‘"+row.name+"’ 타입을 쓰는 일정이 "+count+"건 있습니다. 일정의 타입을 먼저 바꿔 주세요.");return;}
  formDialog("스케줄 타입 삭제",'<p class="wide">‘'+esc(row.name)+'’ 타입을 삭제합니다.</p>',
    async()=>{await commit({...store,scheduleTypes:types.filter(type=>type.id!==id)});},"삭제","삭제했습니다.");
}

function openSchedule(id,date){
  const row=(store.schedules||[]).find(item=>item.id===id)||{id:crypto.randomUUID(),date:date||(day().startsWith(scheduleMonth)?day():scheduleMonth+"-01"),kind:"기타",title:"",memo:""};
  formDialog(id?"스케줄 수정":"스케줄 추가",
    '<label>날짜<input type="date" name="date" value="'+esc(row.date)+'" required></label>'+
    select("구분","kind",[...new Set([...scheduleTypes().map(type=>type.name),row.kind])],row.kind)+
    '<label class="wide">제목<input name="title" maxlength="120" value="'+esc(row.title)+'" required></label>'+
    '<label class="wide">메모<input name="memo" maxlength="500" value="'+esc(row.memo)+'"></label>',
    async values=>{
      const title=values.title.trim();
      if(!title)throw Error("제목을 입력해 주세요.");
      if(!/^\d{4}-\d{2}-\d{2}$/.test(values.date))throw Error("날짜를 입력해 주세요.");
      const record={...row,date:values.date,kind:values.kind,title,memo:values.memo.trim()};
      await commit({...store,schedules:[...(store.schedules||[]).filter(item=>item.id!==row.id),record].sort((a,b)=>a.date.localeCompare(b.date))});
      scheduleMonth=values.date.slice(0,7);
      render();
    });
}
function deleteSchedule(id){
  const row=(store.schedules||[]).find(item=>item.id===id);
  if(!row)return;
  formDialog("스케줄 삭제",'<p class="wide">'+esc(row.date)+' · '+esc(row.title)+' 스케줄을 삭제합니다.</p>',
    async()=>{await commit({...store,schedules:(store.schedules||[]).filter(item=>item.id!==id)});},"삭제","삭제했습니다.");
}
async function toggleSchedule(id){
  await commit({...store,schedules:(store.schedules||[]).map(item=>item.id===id?{...item,done:!item.done}:item)});
}

// 대시보드: 월 달력. 날짜마다 일정과 "스케줄 1~5" 체크 칸을 보여줍니다.
let dashDay=null;
function dashboardSchedule(){
  const today=day();
  const own=business==="2";
  const [year,month]=scheduleMonth.split("-").map(Number);
  const days=new Date(Date.UTC(year,month,0)).getUTCDate();
  const lead=new Date(Date.UTC(year,month-1,1)).getUTCDay();
  const selected=dashDay&&dashDay.startsWith(scheduleMonth)?dashDay:(today.startsWith(scheduleMonth)?today:scheduleMonth+"-01");
  const items=(store.schedules||[]).filter(row=>row.date.startsWith(scheduleMonth));
  const due=scheduleDueRows().filter(row=>row.date.startsWith(scheduleMonth));
  const range=own?dateRange("home"):null;
  const late=(store.schedules||[]).filter(row=>!row.done&&row.date<today&&(!range||(row.date>=range.start&&row.date<=range.end))).length;
  const cells=[];
  for(let i=0;i<lead;i++)cells.push('<div class="cal-cell blank"></div>');
  for(let d=1;d<=days;d++){
    const date=scheduleMonth+"-"+pad2(d), weekday=(lead+d-1)%7;
    const list=items.filter(row=>row.date===date), dueList=due.filter(row=>row.date===date);
    const shown=list.slice(0,2);
    cells.push('<button type="button" class="cal-cell'+(date===today?" today":"")+(date===selected?" selected":"")+(weekday===0?" sun":weekday===6?" sat":"")+'" data-action="calendar-day" data-date="'+date+'" aria-label="'+month+'월 '+d+'일'+(list.length?", 일정 "+list.length+"건":"")+'">'+
      '<b>'+d+'</b>'+shown.map(row=>{const type=scheduleType(row.kind);return '<span class="cal-item typed'+(row.done?" done":"")+'" style="--c:'+type.color+'"><i>'+type.shape+'</i>'+esc(row.title)+'</span>';}).join("")+
      (list.length>shown.length?'<span class="cal-more">+'+(list.length-shown.length)+'건</span>':"")+(dueList.length?'<span class="cal-item pay">결제 예정 '+dueList.length+'</span>':"")+
      '</button>');
  }
  const dayItems=(store.schedules||[]).filter(row=>row.date===selected);
  const dayDue=scheduleDueRows().filter(row=>row.date===selected);
  const selectedDate=new Date(selected+"T00:00:00Z");
  const detail='<div class="cal-detail"><div><h3>'+(selectedDate.getUTCMonth()+1)+'월 '+selectedDate.getUTCDate()+'일 ('+weekdayNames[selectedDate.getUTCDay()]+')'+(selected===today?' · 오늘':'')+' 일정</h3>'+
    (dayItems.length||dayDue.length?dayItems.map(row=>
      '<div class="schedule-item'+(row.done?" done":"")+'"><input type="checkbox" data-action="schedule-done" data-id="'+esc(row.id)+'"'+(row.done?" checked":"")+' aria-label="완료">'+typeChip(row.kind)+'<span class="schedule-title">'+esc(row.title)+(row.memo?'<span class="sub">'+esc(row.memo)+'</span>':'')+'</span>'+
      '<button type="button" class="short" data-action="schedule-edit" data-id="'+esc(row.id)+'">수정</button></div>').join("")+
      dayDue.map(row=>'<div class="schedule-item due"><span class="tag wait">결제 예정</span><span class="schedule-title">'+esc(row.supplier)+' · '+esc(row.name)+'<span class="sub">남은 잔액 '+won(row.left)+'</span></span></div>').join(""):'<p class="empty">이 날짜에 등록된 일정이 없습니다.</p>')+
    '<p class="totals">'+btn(bplus+" 일정 추가","schedule-add").replace('<button','<button data-date="'+selected+'"')+'</p></div></div>';
  return '<section class="panel" id="dashboard-schedule">'+panelHead(year+"년 "+month+"월 스케줄"+(late?" · 지연 "+late+"건":""),
    '<button type="button" class="short" data-action="schedule-month" data-dir="-1">이전 달</button><button type="button" class="short" data-action="schedule-month" data-dir="0">이번 달</button><button type="button" class="short" data-action="schedule-month" data-dir="1">다음 달</button><button type="button" class="short" data-action="schedule-type-add">타입 등록</button>'+(own?"":'<a class="button short" href="#schedule">월별 스케줄</a>'))+
    '<div class="legend" aria-label="스케줄 타입">'+scheduleTypes().map(type=>typeChip(type.name)).join("")+'</div>'+
    '<div class="cal"><div class="cal-head">'+weekdayNames.map((name,i)=>'<span class="'+(i===0?"sun":i===6?"sat":"")+'">'+name+'</span>').join("")+'</div><div class="cal-grid">'+cells.join("")+'</div></div>'+detail+'</section>';
}

function openPurchase(id,defaultType){
  const rows=store.purchases||[];
  const row=rows.find(record=>record.id===id)||{id:crypto.randomUUID(),date:day(),supplier:"",name:"",qty:"",price:"",unit:defaultType==='supplies'?'개':'kg',type:defaultType||'',memo:""};
  let originalFile;
  const target=business;
  const documentUrl="./api/purchase-document?"+new URLSearchParams({business:target,purchase:row.id});
  const form=formDialog(id?"사입 내역 수정":"사입 등록",
    (id?'<div class="wide purchase-attachment-status" role="status">클라우드 원본 확인 중…</div>'+
      '<label class="wide">PDF·JPG 원본 첨부<input type="file" name="attachmentFile" accept=".pdf,.jpg,.jpeg,application/pdf,image/jpeg"></label>':
      select("PDF 읽을 범위","documentPages",[["1","첫 페이지"],["5","앞 5페이지"]],"1")+
      '<label class="wide">PDF·JPG에서 읽기<input type="file" name="documentFile" accept=".pdf,.jpg,.jpeg,application/pdf,image/jpeg"></label>'+
      '<button class="purchase-scan-cancel" type="button" hidden>읽기 중지</button>'+
      '<p class="wide muted purchase-scan-status" role="status">선택한 원본은 사입 내역을 저장할 때 클라우드에 보관합니다.</p>'+
      '<label class="wide purchase-scan-excerpt" hidden>문서에서 읽은 내용<textarea class="purchase-scan-text" readonly rows="5"></textarea></label>')+
    '<label>매입일<input type="date" name="date" value="'+esc(row.date)+'" required></label>'+
    '<label>'+supplierWord()+(business==="2"?'<select class="supplier-pick" aria-label="등록된 거래처 선택"><option value="">등록된 거래처에서 선택</option>'+
      [...new Set([...officeRows("suppliers").map(item=>item.name),...rows.map(item=>item.supplier)].filter(Boolean))].map(name=>'<option value="'+esc(name)+'"'+(name===row.supplier?' selected':'')+'>'+esc(name)+'</option>').join("")+'</select>':'')+
    '<input name="supplier" list="office-suppliers" value="'+esc(row.supplier)+'" maxlength="120" placeholder="직접 입력도 가능" required><datalist id="office-suppliers">'+
    officeRows("suppliers").map(item=>'<option value="'+esc(item.name)+'"></option>').join("")+'</datalist></label>'+
    '<label>품목명<input name="name" list="cost-materials" maxlength="120" value="'+esc(row.name)+'" required><datalist id="cost-materials">'+
    activeBulkMaterials().map(item=>'<option value="'+esc(item.name)+'"></option>').join("")+'</datalist></label>'+
    select("사입 구분","type",[["",id?"미분류":"구분 선택"],...Object.entries(purchaseTypes)],row.type||"")+
    select("단위","unit",["kg","봉","개","박스"],row.unit)+
    '<label><span class="purchase-quantity-label">수량</span><input type="number" name="qty" min="0.001" max="1000000" step="0.001" value="'+esc(row.qty)+'" required></label>'+
    '<label class="purchase-detail">총 중량 (kg)<input type="number" name="totalWeightKg" min="0.001" max="1000000" step="0.001" value="'+esc(row.totalWeightKg??"")+'"></label>'+
    field("박스당 포장 수 (개)","packsPerBox",row.packsPerBox??"",true,1)+
    field("공급 단가 (원, 부가세 제외)","price",row.price,true,0,true)+
    field("부가세 (원, 품목 전체)","vat",row.vat??"",true,0)+
    select("결제 여부","paymentStatus",[["","미확인"],...Object.entries(purchasePaymentStatuses)],row.paymentStatus||(id?"":"unpaid"))+
    '<label>누적 결제액 (원)<input type="number" name="paidAmount" min="0" step="1" value="'+esc(row.paidAmount??"")+
    '" aria-describedby="purchase-paid-help"><small id="purchase-paid-help">입력하면 부가세 포함 합계에서 잔액과 결제 상태를 계산합니다.</small></label>'+
    '<label>결제 예정일<input type="date" name="paymentDueDate" value="'+esc(row.paymentDueDate??"")+'"></label>'+
    field("메모","memo",row.memo),async values=>{
      const {documentFile,documentPages,attachmentFile,type,vat,totalWeightKg,packsPerBox,paymentStatus,paymentDueDate,paidAmount,...fields}=values;
      const record={...fields,unit:type==="bulk"?"박스":fields.unit,id:row.id,supplier:values.supplier.trim(),name:values.name.trim(),memo:values.memo.trim(),qty:Number(values.qty),price:Number(values.price)};
      if(type)record.type=type;
      if(business==="2")record.updatedAt=day();
      if(paidAmount===""){
        if(paymentStatus==="partial")throw Error("일부 결제 건은 누적 결제액을 입력해 주세요.");
        if(paymentStatus)record.paymentStatus=paymentStatus;
      }else{
        const paid=Number(paidAmount), total=purchaseSupply(record)+(type?Number(vat):0);
        if(!Number.isSafeInteger(paid)||paid<0||paid>total)throw Error("누적 결제액은 0원부터 부가세 포함 합계까지 입력할 수 있습니다.");
        record.paidAmount=paid;
        record.paymentStatus=paid===total?"paid":paid===0?"unpaid":"partial";
      }
      if(paymentDueDate)record.paymentDueDate=paymentDueDate;
      if(type==="bulk"){
        record.totalWeightKg=Number(totalWeightKg);
        record.packsPerBox=Number(packsPerBox);
      }
      if(type){
        if(vat==="")throw Error("부가세 금액을 입력해 주세요. 해당 금액이 없으면 0을 입력하세요.");
        record.vat=Number(vat);
      }
      if(!record.supplier||!record.name)throw Error(supplierWord()+"와 품목명을 입력해 주세요.");
      if(record.unit!=="kg"&&!Number.isInteger(record.qty))throw Error("봉·개·박스 수량은 정수로 입력해 주세요.");
      const file=attachmentFile?.name?attachmentFile:originalFile;
      if(file){const error=purchaseDocumentError(file);if(error)throw Error(error);}
      if(business!==target)throw Error("사업자가 변경되었습니다. 사입 내역을 다시 열어 주세요.");
      await commit({...store,purchases:[record,...(store.purchases||[]).filter(x=>x.id!==row.id)]});
      if(!file)return;
      if(demo)return "샘플 사입을 저장했습니다.";
      try{await uploadPurchaseDocument(documentUrl,file);}
      catch(error){throw Error("사입 내역은 저장됐습니다. 원본 저장 실패 · "+error.message);}
      return "사입 내역과 원본을 클라우드에 저장했습니다.";
    });
  const {type,unit,qty,vat,totalWeightKg,packsPerBox}=form.elements;
  type.required=!id;
  function updatePurchaseType(){
    const bulk=type.value==="bulk", classified=Boolean(type.value);
    if(bulk)unit.value="박스";
    unit.disabled=bulk;
    qty.step=bulk?"1":"0.001";
    qty.min=bulk?"1":"0.001";
    form.querySelector(".purchase-quantity-label").textContent=bulk?"박스 수":"수량";
    for(const [input,enabled] of [[totalWeightKg,bulk],[packsPerBox,bulk],[vat,classified]]){
      input.disabled=!enabled;
      input.required=enabled;
      const label=input.closest("label");
      label.classList.add("purchase-detail");
      label.hidden=!enabled;
    }
  }
  type.addEventListener("change",updatePurchaseType);
  updatePurchaseType();
  const supplierPick=form.querySelector(".supplier-pick");
  supplierPick?.addEventListener("change",()=>{if(supplierPick.value)form.elements.supplier.value=supplierPick.value;});
  if(id)void showPurchaseAttachment(form,documentUrl);
  else bindPurchaseScan(form,file=>{originalFile=file;});
}
async function showPurchaseAttachment(form,url){
  const status=form.querySelector(".purchase-attachment-status");
  const input=form.elements.attachmentFile;
  if(demo){status.textContent="샘플 화면";input.disabled=true;return;}
  input.disabled=true;
  try{
    const response=await fetch(url,{method:"HEAD",cache:"no-store"});
    if(response.ok){
      status.innerHTML='<a class="button" href="'+esc(url)+'" download>클라우드 원본 다운로드</a>';
      input.closest("label").hidden=true;
      return;
    }
    status.textContent=response.status===404?"첨부된 클라우드 원본이 없습니다.":"원본 저장소 상태를 확인해 주세요.";
  }catch{status.textContent="원본 저장소에 연결하지 못했습니다.";}
  input.disabled=false;
}
async function uploadPurchaseDocument(url,file){
  const filename=Array.from(file.name).slice(-120).join("");
  const encoded=encodeURIComponent(filename).replace(/['()*]/g,ch=>"%"+ch.charCodeAt(0).toString(16));
  const response=await fetch(url,{method:"PUT",body:file,headers:{
    "Content-Type":/\.pdf$/i.test(filename)?"application/pdf":"image/jpeg",
    "X-Document-Filename":encoded,
    "X-Document-Size":String(file.size)
  }});
  if(!response.ok){
    const result=await response.json().catch(()=>({}));
    throw Error(result.error||"연결 상태를 확인한 뒤 다시 시도해 주세요.");
  }
}
function purchaseFields(text) {
  const lines=text.normalize("NFKC").split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
  const lookup=pattern=>{
    for(const line of lines){
      const match=line.match(pattern);
      if(match?.[1])return match[1].trim();
    }
    return "";
  };
  const datePattern=/((?:19|20)\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})/;
  const match=(lookup(/(?:매입일|거래일(?:자)?|작성일(?:자)?|발행일(?:자)?)\s*[:：]?\s*(.+)/)||lines.join(" ")).match(datePattern);
  const date=match?match.slice(1).map(value=>value.padStart(2,"0")).join("-"):"";
  const validDate=date&&!Number.isNaN(Date.parse(date))&&new Date(date).toISOString().slice(0,10)===date;
  const supplier=lookup(/(?:매입처|공급자\s*상호|판매처|공급처|상호(?:명)?)\s*[:：]?\s*(\S.*)/);
  const item=lookup(/^\s*(?:품목명|상품명|품\s*목|품\s*명)\s*[:：]?\s*(\S.*)/);
  const quantity=lookup(/^\s*수\s*량\s*[:：]?\s*([\d,.]+\s*(?:kg|봉|개|박스)?)/i);
  const price=lookup(/^\s*단\s*가\s*(?:\(원\))?\s*[:：]?\s*([\d,]+)/);
  const table=lines.filter(line=>!/(?:합계|총액|공급가액|세액|수량|단가)/.test(line))
    .map(line=>line.match(/^(.*?\S)\s+(\d[\d,]*(?:\.\d+)?)\s*(kg|봉|개|박스)\s+([\d,]+)(?:\s*원)?(?:\s+[\d,]+(?:\s*원)?)?$/i))
    .filter(Boolean);
  const row=table.length===1?table[0]:null;
  const count=(quantity||row?.[2]||"").match(/^([\d,.]+)\s*(kg|봉|개|박스)?/i);
  return {
    date:validDate?date:"",
    supplier:supplier.slice(0,120),
    name:(item||row?.[1]||"").slice(0,120),
    qty:count?.[1].replaceAll(",","")||"",
    unit:(count?.[2]||row?.[3]||"").toLowerCase(),
    price:(price||row?.[4]||"").replaceAll(",",""),
    totalWeightKg:lookup(/^총\s*중량\s*[:：]?\s*([\d,.]+)\s*kg/i).replaceAll(",",""),
    packsPerBox:lookup(/^박스\s*당\s*(?:포장\s*수|패킹\s*수)\s*[:：]?\s*([\d,]+)/).replaceAll(",",""),
    vat:lookup(/^부가(?:가치)?세\s*(?:\(원\))?\s*[:：]?\s*([\d,]+)/).replaceAll(",",""),
  };
}
function purchaseDocumentError(file){
  if(!/\.(pdf|jpe?g)$/i.test(file.name))return "PDF 또는 JPG 파일을 선택해 주세요.";
  const maxMb=/\.pdf$/i.test(file.name)?50:15;
  if(file.size===0||file.size>maxMb*1_000_000)return "비어 있지 않은 "+maxMb+"MB 이하의 파일을 선택해 주세요.";
  return "";
}
function scanPurchaseFile(scanner,file,pageLimit,signal,onProgress) {
  return new Promise((resolve,reject)=>{
    const frame=scanner.frame||document.createElement("iframe");
    const channel=new MessageChannel();
    let started=false;
    const send=()=>{
      started=true;
      scanner.ready=true;
      frame.contentWindow.postMessage({file,pageLimit},"*",[channel.port2]);
    };
    const start=event=>{
      if(started||event.source!==frame.contentWindow||event.data!=="purchase-scan-ready")return;
      send();
    };
    const finish=(error,result)=>{
      clearTimeout(timer);
      signal.removeEventListener("abort",abort);
      window.removeEventListener("message",start);
      channel.port1.close();
      if(!started)channel.port2.close();
      if(error){
        frame.remove();
        scanner.frame=null;
        scanner.ready=false;
      }
      if(error)reject(error);
      else resolve(result);
    };
    const abort=()=>finish(new DOMException("문서 읽기가 취소되었습니다.","AbortError"));
    const timer=setTimeout(()=>finish(Error(started?"문서 읽기 시간이 초과됐습니다. 사입 내역을 직접 입력할 수 있습니다."
      :"문서 읽기 도구가 응답하지 않습니다. 사입 내역을 직접 입력할 수 있습니다.")),pageLimit===5?90000:45000);
    signal.addEventListener("abort",abort,{once:true});
    channel.port1.onmessage=({data})=>{
      if(data.status){onProgress(data.status);return;}
      finish(data.error?Error(data.error):null,data);
    };
    if(scanner.ready)send();
    else{
      window.addEventListener("message",start);
      frame.hidden=true;
      frame.setAttribute("sandbox","allow-scripts");
      frame.src="./purchase-scan.html";
      scanner.frame=frame;
      document.body.append(frame);
    }
  });
}
function bindPurchaseScan(form, setOriginal) {
  const input=form.elements.documentFile;
  const status=form.querySelector(".purchase-scan-status");
  const excerpt=form.querySelector(".purchase-scan-text");
  const submit=form.querySelector('[type="submit"]');
  const cancel=form.querySelector(".purchase-scan-cancel");
  const scanner={frame:null,ready:false};
  let operation;
  const dialog=$("dialog");
  dialog.addEventListener("close",()=>{
    operation?.abort();
    scanner.frame?.remove();
  },{once:true});
  cancel.addEventListener("click",()=>{
    operation?.abort();
    status.textContent="문서 읽기를 중지했습니다. 사입 내역을 직접 입력할 수 있습니다.";
  });
  input.addEventListener("change",async ()=>{
    const file=input.files[0];
    input.value="";
    if(!file)return;
    operation?.abort();
    const error=purchaseDocumentError(file);
    setOriginal(error?null:file);
    if(error){status.textContent=error;return;}
    const controller=new AbortController();
    operation=controller;
    submit.disabled=true;
    cancel.hidden=false;
    excerpt.parentElement.hidden=true;
    status.textContent=file.name+" 읽는 중입니다…";
    const original=new FormData(form);
    try {
      const pageLimit=/\.pdf$/i.test(file.name)?Number(form.elements.documentPages.value):1;
      const {text,pagesRead,totalPages}=await scanPurchaseFile(scanner,file,pageLimit,controller.signal,
        message=>{if(!controller.signal.aborted)status.textContent=message;});
      if(controller.signal.aborted||!form.isConnected||!dialog.open)return;
      let filled=0;
      const values=purchaseFields(text);
      for(const [field,value] of Object.entries(values)){
        const control=form.elements[field];
        if(!value||control.disabled||control.value!==original.get(field))continue;
        if(form.elements.type.value==="bulk"&&values.unit&&values.unit!=="박스"&&["qty","price"].includes(field))continue;
        const previous=control.value;
        control.value=value;
        if(!control.value||!control.validity.valid)control.value=previous;
        else filled++;
      }
      excerpt.value=text.trim();
      excerpt.parentElement.hidden=!excerpt.value;
      const scope=totalPages>pagesRead?" · "+totalPages+"쪽 중 앞 "+pagesRead+"쪽":"";
      status.textContent=file.name+scope+" · "+(filled?"읽은 항목 "+filled+"개를 입력했습니다. 값이 맞는지 확인하고 저장해 주세요."
        :"자동 입력할 항목을 찾지 못했습니다. 읽은 내용이 있으면 참고해 직접 입력해 주세요.");
    } catch(error) {
      if(!controller.signal.aborted)status.textContent=error.message;
    } finally {
      if(operation===controller){operation=null;submit.disabled=false;cancel.hidden=true;}
    }
  });
}
const statsFilters=new Map();
function shiftDate(iso,days,months=0){
  const d=new Date(iso+"T00:00:00Z");
  if(months){
    const n=d.getUTCDate();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth()+months+1,0);
    d.setUTCDate(Math.min(n,d.getUTCDate()));
  }
  d.setUTCDate(d.getUTCDate()+days);
  return d.toISOString().slice(0,10);
}
function statsPeriod(preset){
  const end=day();
  if(preset==="어제"){const start=shiftDate(end,-1);return {start,end:start};}
  // 지비: 1개월=30일, 3개월=90일, 6개월=180일(오늘 포함, 1주일=7일과 같은 방식). 다른 사업자는 달력 기준 그대로.
  const own=business==="2";
  const start=preset==="1주"?shiftDate(end,-6):preset==="1개월"?(own?shiftDate(end,-29):shiftDate(end,0,-1)):preset==="3개월"?(own?shiftDate(end,-89):shiftDate(end,0,-3)):preset==="6개월"?(own?shiftDate(end,-179):shiftDate(end,0,-6)):preset==="이번달"?end.slice(0,7)+"-01":end;
  return {start,end};
}
function statsFilter(){
  const id=(demo?"demo":"live")+business;
  if(!statsFilters.has(id))statsFilters.set(id,{...statsPeriod("이번달"),preset:"이번달",channels:null,basis:"date",sent:false});
  return statsFilters.get(id);
}
const statsColumns=["일자","요일","송장수","주문수","총판매수량","총판매금액","실판매수량","실판매금액","정산예정금액","배송비결제금액","교환수량","교환금액","취소수량","취소금액","반품수량","반품금액"];
function dailySales(orders,f){
  const daily=new Map();
  let missingDate=0;
  for(const o of orders){
    if(f.channels&&!f.channels.includes(o.channel))continue;
    if(f.sent&&!(o.shipDate||o.status==="발송완료"))continue;
    const date=o[f.basis];
    if(!date){if(o.status==="발송완료"||o.status==="반품")missingDate++;continue;}
    if(date<f.start||date>f.end)continue;
    if(!daily.has(date))daily.set(date,{orders:new Set(),invoices:new Set(),values:Array(12).fill(0)});
    const group=daily.get(date),v=group.values,gross=info(o).gross;
    group.orders.add(JSON.stringify([o.channel,o.number]));
    if(o.tracking)group.invoices.add(JSON.stringify([o.carrier,o.tracking]));
    v[0]+=o.qty;v[1]+=gross;
    if(o.status==="취소"){v[8]+=o.qty;v[9]+=gross;}
    else if(o.status==="반품"){v[10]+=o.qty;v[11]+=gross;}
    else {
      v[2]+=o.qty;v[3]+=gross;
      for(const [index,field] of [[4,"settlement"],[5,"shippingPaid"]]){
        if(o[field]==null)v[index]=null;else if(v[index]!==null)v[index]+=o[field];
      }
    }
    if(o.exchanged){v[6]+=o.qty;v[7]+=gross;}
  }
  const rows=[...daily].sort(([a],[b])=>a.localeCompare(b)).map(([date,g])=>[date,"일월화수목금토"[new Date(date+"T00:00:00Z").getUTCDay()],g.invoices.size,g.orders.size,...g.values]);
  return {rows,missingDate};
}
function statistics(){
  const f=statsFilter(),{rows,missingDate}=dailySales(store.orders,f);
  const channels=[...new Set([...businessChannels(),...store.orders.map(o=>o.channel)])];
  const check=(yes)=>yes?" checked":"";
  const radios=(name,choices,value)=>choices.map(([id,label])=>'<label><input type="radio" name="'+name+'" value="'+id+'"'+check(value===id)+'>'+label+'</label>').join("");
  const peak=Math.max(1,...rows.map(r=>r[5]));
  const heading=statsColumns.map((title,i)=>'<th scope="col">'+(i===0?(f.basis==="date"?"주문일자":"발송일자"):title)+'</th>'+(i===5?'<th scope="col">판매금액 그래프</th>':'')).join("");
  const body=rows.map(r=>'<tr>'+r.map((v,i)=>'<td class="'+(i<2?'':'money')+'">'+(i<2?esc(v):v==null?'—':fmt.format(v))+'</td>'+(i===5?'<td><div class="bar"><span style="width:'+100*v/peak+'%"></span></div></td>':'')).join("")+'</tr>').join("");
  return head("통계관리","선택한 사업자의 일자별 판매 현황을 조회합니다.",btn("엑셀 다운로드","stats-xlsx"))+
    '<form id="stats-form" class="panel stats-form"><fieldset><legend>판매처</legend><label><input type="checkbox" id="stats-all"'+check(f.channels===null||channels.every(c=>f.channels.includes(c)))+'>전체</label>'+channels.map(c=>'<label><input type="checkbox" name="market" value="'+esc(c)+'"'+check(!f.channels||f.channels.includes(c))+'>'+esc(c)+'</label>').join("")+'</fieldset>'+
    '<fieldset><legend>기간</legend>'+radios("preset",["오늘","어제","이번달","1주","1개월","3개월","6개월","지정"].map(x=>[x,x]),f.preset)+'<label><input type="date" name="start" aria-label="시작일" value="'+f.start+'" required></label><label><input type="date" name="end" aria-label="종료일" value="'+f.end+'" required></label></fieldset>'+
    '<fieldset><legend>일자 기준</legend>'+radios("basis",[["date","주문일"],["shipDate","발송일"]],f.basis)+'<label><input type="checkbox" name="sent"'+check(f.sent)+'>발송된 건만 표시</label>'+(business==="2"?monthButtons("stats-month"):"")+'<button type="submit" class="primary">조회</button></fieldset></form>'+
    '<section class="panel">'+panelHead("일자별 판매 현황",'<span>총판매 '+won(rows.reduce((a,r)=>a+r[5],0))+' · 실판매 '+won(rows.reduce((a,r)=>a+r[7],0))+'</span>')+
    '<div class="table-wrap stats-table"><table><thead><tr>'+heading+'</tr></thead><tbody>'+(body||'<tr><td colspan="17" class="empty">조회 조건에 해당하는 판매 내역이 없습니다.</td></tr>')+'</tbody></table></div>'+
    (missingDate?'<p class="totals">발송일 미기록 '+missingDate+'개 주문상품은 발송일 집계에서 제외했습니다.</p>':'')+'</section>';
}
function applyStats(form){
  if(!form.reportValidity())return false;
  const data=new FormData(form),start=data.get("start"),end=data.get("end");
  if(start>end||end>shiftDate(start,0,12)){notify("조회 기간은 시작일부터 최대 1년까지 선택해 주세요.");return false;}
  const selected=data.getAll("market");
  Object.assign(statsFilter(),{start,end,preset:data.get("preset"),basis:data.get("basis"),sent:data.has("sent"),channels:form.querySelectorAll('[name="market"]').length===selected.length?null:selected});
  return true;
}
// Small, uncompressed Office Open XML workbook for the daily sales table.
function workbookBlob(rows) {
  const xml = value => String(value).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
  const sheet = rows.map((row,i)=>'<row r="'+(i+1)+'">'+row.map((value,j)=>{
    let colName="",colIndex=j+1;
    while(colIndex>0){colName=String.fromCharCode(65+(colIndex-1)%26)+colName;colIndex=Math.floor((colIndex-1)/26);}
    const ref=colName+(i+1);
    if(value==null)return '<c r="'+ref+'"/>';
    if(typeof value==="number")return '<c r="'+ref+'"><v>'+value+'</v></c>';
    return '<c r="'+ref+'" t="inlineStr"><is><t xml:space="preserve">'+xml(value)+'</t></is></c>';
  }).join("")+'</row>').join("");
  const office="http://schemas.openxmlformats.org/officeDocument/2006/relationships";
  const main="http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const rel=(type,path)=>'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'+office+'/'+type+'" Target="'+path+'"/></Relationships>';
  const files={
    "[Content_Types].xml":'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
    "_rels/.rels":rel("officeDocument","xl/workbook.xml"),
    "xl/workbook.xml":'<workbook xmlns="'+main+'" xmlns:r="'+office+'"><sheets><sheet name="마켓데스크" sheetId="1" r:id="rId1"/></sheets></workbook>',
    "xl/_rels/workbook.xml.rels":rel("worksheet","worksheets/sheet1.xml"),
    "xl/worksheets/sheet1.xml":'<worksheet xmlns="'+main+'"><cols><col min="1" max="16" width="17" customWidth="1"/></cols><sheetData>'+sheet+'</sheetData></worksheet>'
  };
  const encoder=new TextEncoder(), local=[], directory=[];
  function header(size, fields){
    const bytes=new Uint8Array(size), view=new DataView(bytes.buffer);
    for(const [offset,width,value] of fields)view[width===4?"setUint32":"setUint16"](offset,value,true);
    return bytes;
  }
  let offset=0,dirSize=0;
  for(const [path,content] of Object.entries(files)){
    const name=encoder.encode(path), data=encoder.encode(content);
    let crc=-1;
    for(const byte of data){crc^=byte;for(let bit=0;bit<8;bit++)crc=(crc>>>1)^((crc&1)?0xedb88320:0);}
    crc=(~crc)>>>0;
    local.push(header(30,[[0,4,0x04034b50],[4,2,20],[12,2,33],[14,4,crc],[18,4,data.length],[22,4,data.length],[26,2,name.length]]),name,data);
    directory.push(header(46,[[0,4,0x02014b50],[4,2,20],[6,2,20],[14,2,33],[16,4,crc],[20,4,data.length],[24,4,data.length],[28,2,name.length],[42,4,offset]]),name);
    offset+=30+name.length+data.length;dirSize+=46+name.length;
  }
  const count=Object.keys(files).length;
  return new Blob([...local,...directory,header(22,[[0,4,0x06054b50],[8,2,count],[10,2,count],[12,4,dirSize],[16,4,offset]])],{type:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"});
}
const productionUnits=["봉","kg","개","박스"];
const rawKg=grams=>fmt.format(grams/1000)+" kg";

function production(){
  const {start,end}=dateRange("production");
  const rows=sorted((store.production||[]).filter(row=>(!start||row.date>=start)&&(!end||row.date<=end)));
  const body=rows.map(row=>'<tr><td>'+esc(row.date)+'</td><td><b>'+esc(row.name)+'</b></td><td>'+esc(row.method)+'</td><td class="money">'+fmt.format(row.qty)+' '+esc(row.unit)+'</td>'+
    '<td>'+(row.recipe?miniTable(["원재료","사용량"],row.recipe.materials.map(item=>[esc(item.name),rawKg(rawStockUse(item,row.qty))])):'—')+'</td>'+
    '<td>'+esc(row.memo)+(row.stockIn?'<span class="sub">완제품 입고 '+esc(row.stockIn.sku)+' '+fmt.format(row.stockIn.qty)+'개</span>':'')+'</td><td><button class="short" data-action="production-entry" data-id="'+esc(row.id)+'">수정</button></td></tr>').join("");
  const balances=[...rawStockBalances(store.purchases,store.production).values()].sort((a,b)=>a.name.localeCompare(b.name,"ko"));
  return head("생산관리","생산량에 맞춰 레시피의 원재료 사용량을 재고에 반영합니다.",
    btn(bplus+" 생산 등록","production-entry",true))+
    officePanel("현재 원재료 재고",officeTable(["원재료","입고 중량","생산 사용량","남은 재고"],
      balances.map(row=>[esc(row.name),rawKg(row.received),rawKg(row.used),rawKg(row.received-row.used)])))+
    '<section class="panel">'+panelHead("생산 기록 · "+rows.length+"건")+'<div class="table-wrap"><table><thead><tr>'+
    th(["생산일","제품명","포장 방식","!생산량","원재료 사용량","메모","작업"])+'</tr></thead><tbody>'+
    (body||'<tr><td class="empty" colspan="7">선택한 기간에 생산 기록이 없습니다.</td></tr>')+'</tbody></table></div></section>';
}
function openProduction(id){
  const rows=store.production||[];
  const existing=rows.find(record=>record.id===id);
  const row=existing||{id:crypto.randomUUID(),date:day(),name:"",method:"자동 포장",qty:"",unit:"봉",memo:""};
  const recipes=existing?[]:officeRows("recipes").filter(item=>item.materials?.length);
  if(!existing&&!recipes.length){
    notify("제품 레시피에서 원재료 차감 기준을 먼저 등록해 주세요.");
    location.hash="recipes";
    return;
  }
  const otherRows=rows.filter(item=>item.id!==row.id);
  const stock=rawStockBalances(store.purchases,otherRows);
  const form=formDialog(existing?"생산 기록 수정":"생산 등록",
    '<label>생산일<input type="date" name="date" value="'+esc(row.date)+'" required></label>'+
    (existing?field("제품명","name",row.name,false,0,true):
      select("제품 레시피","recipeId",[["","레시피 선택"],...recipes.map(item=>[item.id,item.name])],""))+
    select("포장 방식","method",["자동 포장","수동 포장"],row.method)+
    '<label>생산량<input type="number" name="qty" min="0.001" max="1000000000" step="0.001" value="'+esc(row.qty)+'" required></label>'+
    select("단위","unit",productionUnits,row.unit)+field("메모","memo",row.memo)+
    (!existing&&ledgerActive()?select("완제품 입고 상품","stockSku",[["","입고 안 함"],...store.products.map(p=>[p.sku,p.name+" ("+p.sku+")"])],"")+
      '<label>입고 수량(개)<input type="number" name="stockQty" min="1" max="1000000000" step="1" value=""></label><p class="wide muted">고르면 생산과 함께 그 상품 재고에 "생산"으로 더합니다(나중에 바꾸려면 재고내역의 재고 조정).</p>':"")+
    '<p class="wide muted" id="raw-production-preview" aria-live="polite"></p>',async values=>{
      const {recipeId,name,unit,stockSku="",stockQty="",...fields}=values;
      const chosen=recipes.find(item=>item.id===recipeId);
      if(!existing&&!chosen)throw Error("제품 레시피를 선택해 주세요.");
      const recipe=row.recipe||(chosen?{id:chosen.id,unit:chosen.unit,materials:chosen.materials}:undefined);
      const record={...fields,id:row.id,name:row.recipe?row.name:(chosen?.name||name.trim()),
        unit:recipe?.unit||unit,qty:Number(values.qty),memo:values.memo.trim()};
      if(!record.name)throw Error("제품명을 입력해 주세요.");
      if(record.unit!=="kg"&&!Number.isInteger(record.qty))throw Error("봉·개·박스 수량은 정수로 입력해 주세요.");
      if(recipe)record.recipe=recipe;
      const production=[record,...otherRows];
      const shortage=rawStockShortage(store.purchases,production);
      if(shortage)throw Error(shortage.name+" 재고가 "+rawKg(shortage.used-shortage.received)+" 부족합니다.");
      if(stockSku){
        const qty=Number(stockQty);
        if(!Number.isInteger(qty)||qty<1||qty>1e9)throw Error("완제품 입고 수량을 1 이상의 정수로 입력해 주세요.");
        if(!store.products.some(p=>p.sku===stockSku))throw Error("입고할 상품을 다시 골라 주세요.");
        record.stockIn={sku:stockSku,qty};
        const at=new Date().toISOString();
        const products=store.products.map(p=>p.sku===stockSku?{...p,units:p.units+qty}:p);
        const stockLedger=[...(store.stockLedger||[]),{id:"prod:"+record.id,kind:"생산",sku:stockSku,qty,date:record.date,at,note:("생산 "+record.name).slice(0,120),ref:record.id}];
        await commit({...store,production,products,stockLedger});
        return "생산을 등록하고 "+stockSku+" 재고에 "+fmt.format(qty)+"개를 더했습니다.";
      }
      await commit({...store,production});
    });
  if(row.recipe)form.elements.name.readOnly=true;
  const picker=form.elements.recipeId;
  if(picker)picker.required=true;
  const quantity=form.elements.qty, unit=form.elements.unit;
  function update(){
    const recipe=row.recipe||recipes.find(item=>item.id===picker?.value);
    const preview=form.querySelector("#raw-production-preview");
    if(recipe)unit.value=recipe.unit;
    unit.disabled=Boolean(recipe);
    quantity.min=unit.value==="kg"?"0.001":"1";
    quantity.step=unit.value==="kg"?"0.001":"1";
    const value=quantity.valueAsNumber;
    if(recipe&&quantity.validity.valid&&value>0){
      preview.textContent=recipe.materials.map(item=>{
        const balance=stock.get(rawStockKey(item.name));
        const available=balance?balance.received-balance.used:0;
        const needed=rawStockUse(item,value);
        return item.name+" · 필요 "+rawKg(needed)+" / 보유 "+rawKg(available)+
          (needed>available?" · "+rawKg(needed-available)+" 부족":" · 차감 후 "+rawKg(available-needed));
      }).join(" | ");
    }else{
      preview.textContent=existing&&!row.recipe?"기존 생산 기록에는 원재료 차감이 연결되어 있지 않습니다.":"";
    }
  }
  form.addEventListener("input",update);
  update();
}
function renderBusiness(){
  const picker=$("business");
  // 로그인한 계정은 자기 사업자만 선택할 수 있습니다(샘플 모드는 제외).
  const slots=Object.entries(names).filter(([slot])=>demo||!allowedBusiness||slot===allowedBusiness);
  picker.innerHTML=options(slots.map(([slot,name])=>[slot,name===defaultNames[slot]?name:slot+" · "+name]),business);
  picker.disabled=!ready||busy||switching;
  if(ready){
    const label=$("active-business");
    const brand=document.querySelector(".brand-info a");
    if(business==="2"&&!demo){
      // 지비: 좌측 상단 이름을 회사 이름으로 쓰고 '현재 사업자' 줄은 뺍니다.
      if(brand&&brand.textContent!==names[business])brand.textContent=names[business];
      if(label.textContent!=="마켓데스크 V.0.6")label.textContent="마켓데스크 V.0.6";
      label.hidden=false;
    }else{
      if(brand&&brand.textContent!=="마켓데스크")brand.textContent="마켓데스크";
      label.hidden=false;
      const text=(demo?"샘플 사업자":"현재 사업자")+" · "+names[business];
      if(label.textContent!==text)label.textContent=text;
    }
  }
}
async function shareWork(){
  if(!ready||demo)return;
  const url=new URL(location.origin+"/");
  url.searchParams.set("business",business);
  url.hash=page();
  if(navigator.share){
    try {await navigator.share({title:"마켓데스크 작업 이어가기",url:url.href});return;}
    catch(error){if(error.name==="AbortError")return;}
  }
  try {
    await navigator.clipboard.writeText(url.href);
    notify("작업 링크를 복사했습니다.");
  } catch {
    $("dialog-body").innerHTML='<div class="dialog-head"><h2>작업 링크 공유</h2>'+btn("닫기","close")+
      '</div><div class="fields"><label class="wide">링크 복사<input readonly value="'+esc(url.href)+'"></label></div>';
    $("dialog").showModal();
    $("dialog-body").querySelector("input").select();
  }
}
function render() {
  applySupplierWord();
  document.documentElement.dataset.biz=business;
  const p=page();
  renderOfficeMenu(p);
  $("tasks").innerHTML=sidebarTasks.map(id=>{
    const [label,symbol]=tasks[id];
    return '<a href="#'+id+'"'+(p===id?' class="active" aria-current="page"':'')+'>'+icon(symbol)+label+'</a>';
  }).join("");
  $("today").textContent=day().replaceAll("-",".")+" KST";
  renderBusiness();
  if(!ready)return;
  const output=Object.hasOwn(queues,p)?queueView(p):Object.hasOwn(officeViews,p)?officeViews[p]():{home:dashboard,orders:()=>orders(false),ship:()=>orders(true),stock,profit,purchases,production,statistics,setup:settings,collect:collectionPage,export:()=>orders(false),dispatch:()=>orders(true),invoices:invoiceImportPage}[p]();
  $("content").innerHTML=officeWorkspace()+output;
  if(p==="export"||p==="printFolder")renderPrintFolder();
  if(["setup","collect","marketAdmin"].includes(p)&&!demo&&!marketLoaded&&!marketLoading)void loadMarkets();
}
const field=(label,name,value="",isNumber=false,min=0,required=false)=>'<label>'+label+'<input name="'+name+'" value="'+esc(value)+'" '+(isNumber?'type="number" step="1" min="'+min+'" max="1000000000"':'maxlength="120"')+(required?' required':'')+'></label>';
const select=(label,name,rows,value)=>'<label>'+label+'<select name="'+name+'">'+options(rows,value)+'</select></label>';
function formDialog(title,fields,save,submitLabel="저장",success="저장했습니다.") {
  $("dialog-body").innerHTML='<form><div class="dialog-head"><div><span class="sub">'+esc(names[business])+'</span><h2>'+title+'</h2></div><button type="button" data-action="close" aria-label="닫기">닫기</button></div><div class="fields">'+fields+'</div><p class="form-error" role="alert"></p><div class="dialog-foot"><button class="primary" type="submit">'+submitLabel+'</button></div></form>';
  const form=$("dialog-body").querySelector("form");
  form.addEventListener("submit",async event=>{
    event.preventDefault();
    const submit=form.querySelector('[type="submit"]');
    submit.disabled=true;
    try {
      const result=await save(Object.fromEntries(new FormData(form)));
      $("dialog").close();
      notify(typeof result==="string"?result:success);
    } catch(error){
      // 창을 연 뒤 다른 사람이 저장했으면, 창에 남은 예전 내용으로 다시 저장하면 그 사람의 변경을 덮어쓸 수 있다. 창을 닫고 다시 열게 한다.
      if(error?.stale){$("dialog").close();notify("다른 사람이 먼저 저장했습니다. 최신 내용을 불러왔으니 창을 다시 열어 입력해 주세요.");return;}
      form.querySelector(".form-error").textContent=error.message;
    }
    finally{submit.disabled=false;}
  });
  $("dialog").showModal();
  return form;
}
function openBusinessName() {
  const form=formDialog("사업자명 수정",field("사업자명","businessName",names[business],false,0,true),async values=>{
    const name=values.businessName.trim();
    if(!name||name.length>40)throw Error("사업자명은 1~40자로 입력해 주세요.");
    await commit({...store,businessName:name});
  });
  form.elements.businessName.maxLength=40;
}
function openMarketKey(market){
  if(demo||!Object.hasOwn(marketNames,market))return;
  const coupang=market==="coupang", esm=["auction","gmarket"].includes(market);
  const form=formDialog(marketNames[market]+" API 키",
    '<p class="muted wide">주문 조회용 키를 입력해 주세요. 저장한 키는 화면에서 다시 표시되지 않습니다.</p>'+
    field(coupang?"판매자 ID (Vendor ID)":market==="naver"?"애플리케이션 ID":"판매자 ID","id","",false,0,true)+
    (esm?field("ESM+ 마스터 ID","access","",false,0,true)+field("발급자 도메인 (iss)","issuer","www.esmplus.com",false,0,true):coupang?field("Access Key","access","",false,0,true):"")+
    '<label class="wide">'+(coupang||esm?"Secret Key":market==="eleven"?"Open API 인증키":"애플리케이션 시크릿")+'<input type="password" name="secret" required maxlength="160" autocomplete="new-password" spellcheck="false"></label>',
    async values=>{
      const target=business;
      busy=true;
      renderBusiness();
      try{
        await marketCall({...values,market,action:"save"},target);
        marketLoaded=false;
        await loadMarkets();
      }finally{busy=false;renderBusiness();}
    });
  form.autocomplete="off";
  for(const input of form.querySelectorAll("input")){input.spellcheck=false;input.maxLength=160;}
}
function removeProduct(sku){
  const target=store.products.find(p=>p.sku===sku);
  if(!target)return;
  formDialog("상품 삭제",'<p class="wide">'+esc(target.name)+' ('+esc(target.sku)+') 상품을 삭제할까요? 삭제하면 되돌릴 수 없습니다.</p>',async ()=>{
    await commit({...store,products:store.products.filter(x=>x.sku!==sku)});
  },"상품 삭제","상품을 삭제했습니다.");
}
function openProduct(sku) {
  const existing=store.products.find(p=>p.sku===sku);
  const p=existing||{sku:"",name:"",cost:0,units:0,limit:0};
  const form=formDialog(existing?"상품 수정":"상품 등록",
    field("상품 SKU","sku",p.sku,false,0,true)+field("상품명","name",p.name,false,0,true)+field("단위원가 (원)","cost",p.cost,true,0,true)+(ledgerActive()&&existing?field("누적 입고 기준수량","units",p.units,true,0,true).replace('<input','<input readonly')+'<p class="wide muted">재고 원장 사용 중 · 수량은 재고내역의 “재고 조정”으로 바꿉니다.</p>':field("누적 입고 기준수량","units",p.units,true,0,true))+field("안전재고","limit",p.limit,true,0,true)+
    (business==="2"?select("연결 레시피 (배합비율·실제비율 비교)","recipeId",[["","연결 안 함"],...officeRows("recipes").map(r=>[r.id,r.name])],p.recipeId||"")+
      '<label class="rec-gone">상품 1개당 레시피 봉 수<input name="recipeBags" type="number" min="0.001" max="1000" step="0.001" inputmode="decimal" value="'+esc(p.recipeBags??1)+'"></label>'+
      '<p class="wide rec-gone" data-product-recipe-cost aria-live="polite"></p><div class="wide"><button type="button" data-product-use-actual>실제비율을 단위원가에 넣기</button></div>':""),
    async values=>{
      const cleaned={...existing,sku:values.sku.trim(),name:values.name.trim(),cost:Number(values.cost),units:ledgerActive()&&existing?existing.units:Number(values.units),limit:Number(values.limit)};
      if(business==="2"){
        if(values.recipeId){
          const bags=Number(values.recipeBags);
          if(!(bags>0&&bags<=1000))throw Error("레시피 봉 수는 0보다 크고 1,000 이하로 입력해 주세요.");
          cleaned.recipeId=values.recipeId;cleaned.recipeBags=bags;
        }else{delete cleaned.recipeId;delete cleaned.recipeBags;}
      }
      if(!cleaned.sku||!cleaned.name)throw Error("SKU와 상품명을 입력해 주세요.");
      if(!existing&&store.products.some(x=>x.sku===cleaned.sku))throw Error("이미 등록한 SKU입니다.");
      await commit({...store,products:[...store.products.filter(x=>x.sku!==sku),cleaned]});
    });
  if(existing)form.elements.sku.readOnly=true;
  // 지비: 수정 창 왼쪽 아래에 삭제 버튼을 둡니다(눌러도 한 번 더 확인합니다).
  if(existing&&business==="2"){
    const del=document.createElement("button");del.type="button";del.className="danger product-delete";del.textContent="삭제";
    del.addEventListener("click",()=>removeProduct(sku));
    form.querySelector(".dialog-foot").prepend(del);
  }
  if(business==="2"){
    const hint=form.querySelector("[data-product-recipe-cost]");
    const costs=()=>productRecipeCosts({recipeId:form.elements.recipeId.value,recipeBags:form.elements.recipeBags.value});
    const refresh=()=>{
      const found=costs();
      form.querySelector("[data-product-use-actual]").hidden=!found;
      hint.textContent=found?"배합비율 "+(found.base===null?"—":won(found.base))+" · 실제비율 "+(found.actual===null?"—":won(found.actual))+" (상품 1개, 부가세 제외)":"레시피를 연결하면 배합비율과 실제비율을 비교해 보여 줍니다.";
    };
    form.addEventListener("input",refresh);
    form.addEventListener("click",event=>{
      if(!event.target.closest("[data-product-use-actual]"))return;
      const found=costs();
      if(found?.actual!=null){form.elements.cost.value=found.actual;form.querySelector(".form-error").textContent="";}
      else form.querySelector(".form-error").textContent="이 레시피의 실제비율을 계산할 수 없습니다. 자동 턴수 수량과 원재료 단가를 확인해 주세요.";
    });
    refresh();
  }
}
const productColumns=[
  ["sku","상품 SKU"],["name","상품명"],["cost","단위원가 (원)"],
  ["units","누적 입고 기준수량"],["limit","안전재고"]
];
async function importProducts(file) {
  if(!/\.xlsx$/i.test(file.name))throw Error("상품 등록은 엑셀(.xlsx) 파일을 선택해 주세요.");
  const source=store, target=business;
  const [header,...rows]=await readTable(file);
  if(switching||store!==source||business!==target)throw Error("사업자 또는 자료가 변경되었습니다. 파일을 다시 선택해 주세요.");
  if(!rows.length)throw Error("엑셀 파일에 등록할 상품이 없습니다.");
  const headers=header.map(value=>value.trim());
  const columns=productColumns.map(([key,label])=>headers.findIndex(value=>value===label||value===key||(key==="sku"&&value==="SKU")||(key==="cost"&&value==="단위원가")));
  if(columns.some(index=>index<0)||new Set(columns).size!==columns.length){
    throw Error("엑셀 양식의 상품 SKU, 상품명, 단위원가 (원), 누적 입고 기준수량, 안전재고 열을 확인해 주세요.");
  }
  const existing=new Set(source.products.map(product=>product.sku));
  const added=[];
  let duplicates=0;
  for(const [index,row] of rows.entries()){
    const [sku,name,cost,units,limit]=columns.map(column=>(row[column]||"").trim());
    if(![sku,name,cost,units,limit].some(Boolean))continue;
    if(existing.has(sku)){
      duplicates++;
      continue;
    }
    const numbers=[cost,units,limit].map(value=>{
      if(!value)return 0;
      return /^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$/.test(value)?Number(value.replaceAll(",","")):NaN;
    });
    if(!sku||!name||sku.length>120||name.length>120||numbers.some(value=>!Number.isInteger(value)||value>1000000000)){
      throw Error((row.sheetRow||index+2)+"행의 SKU, 상품명과 0 이상의 정수 항목을 확인해 주세요. 상품은 등록되지 않았습니다.");
    }
    existing.add(sku);
    added.push({sku,name,cost:numbers[0],units:numbers[1],limit:numbers[2]});
  }
  if(!added.length&&!duplicates)throw Error("엑셀 파일에 등록할 상품이 없습니다.");
  if(source.products.length+added.length>3000)throw Error("사업자당 상품은 최대 3,000개까지 등록할 수 있습니다.");
  if(added.length)await commit({...source,products:[...source.products,...added]});
  notify("상품 "+added.length+"개 등록"+(duplicates?" · 중복 SKU "+duplicates+"개 건너뜀":""));
}
function matchOrder(id) {
  const order=store.orders.find(o=>o.id===id);
  if(!order||order.sku)return;
  formDialog("관리 상품 연결",'<p class="wide">'+esc(order.channel)+' · '+esc(order.name)+'</p>'+
    select("관리 상품 SKU","sku",[["","상품 선택"],...store.products.map(p=>[p.sku,p.name+" ("+p.sku+")"])],""),async ({sku})=>{
      const product=store.products.find(p=>p.sku===sku);
      if(!product)throw Error("연결할 관리 상품을 선택해 주세요.");
      await commit({...store,orders:store.orders.map(o=>o.id===id?{...o,sku,cost:product.cost}:o)});
    },"연결","관리 상품을 연결했습니다.");
}
function selectedWorkflowIds() {
  return new Set([...$("content").querySelectorAll('[name="workflow-order"]:checked')].map(input=>input.value));
}
function selectionActions() {
  return btn("모두 선택","workflow-all")+btn("모두 해제","workflow-none");
}
function deleteOrdersDialog(){
  const on=flowActive();
  const orders=sorted(store.orders).filter(o=>!on||flowCanDelete(o,store.stockLedger));
  if(!orders.length)return notify(on&&store.orders.length?"삭제할 수 있는 주문이 없습니다. 수집 상태이고 재고 기록이 없는 주문만 삭제할 수 있습니다.":"삭제할 주문이 없습니다.");
  const rows=orders.map(order=>'<label class="check"><input type="checkbox" name="delete-order" value="'+esc(order.id)+'"> '+esc(order.date)+' · '+esc(order.channel)+' · '+esc(order.number)+' · '+esc(order.name)+'</label>').join("");
  const form=formDialog("주문 삭제",'<p class="wide">삭제할 주문을 선택해 주세요. 삭제한 주문은 복구할 수 없으며 재고와 통계에 반영됩니다.'+(on?' 수집 상태이고 재고 기록이 없는 주문만 표시됩니다. 그 밖의 주문은 취소로 처리해 주세요. API 주문은 삭제해도 다음 수집 때 다시 들어옵니다.':'')+'</p><div class="wide" style="max-height:45vh;overflow:auto">'+rows+'</div>',async()=>{
    const ids=new Set([...form.querySelectorAll('[name="delete-order"]:checked')].map(input=>input.value));
    if(!ids.size)throw Error("삭제할 주문을 선택해 주세요.");
    if(on&&store.orders.some(o=>ids.has(o.id)&&!flowCanDelete(o,store.stockLedger)))throw Error("삭제할 수 없는 주문이 포함되어 있습니다. 창을 닫고 다시 열어 주세요.");
    await commit({...store,orders:store.orders.filter(order=>!ids.has(order.id))});
  },"선택한 주문 삭제","선택한 주문을 삭제했습니다.");
}
// 지비 새 주문 흐름: 수집 결과확인·취소주문체크의 선택 일괄 처리
function flowBulk(kind){
  if(!flowActive())return;
  const ids=selectedWorkflowIds(),picked=store.orders.filter(o=>ids.has(o.id));
  if(!picked.length)return notify("주문을 선택해 주세요.");
  const ok={confirm:o=>!flowConfirmIssue(o),approve:o=>o.flow==="취소요청",reject:o=>!!flowRejectTarget(o),returned:o=>o.flow==="출고후취소"}[kind];
  const targets=picked.filter(ok),skipped=picked.length-targets.length,n=fmt.format(targets.length);
  const reasonFields=select("취소 사유","cancelReason",[["","선택하세요"],...flowCancelReasons],"")+'<label>메모 (기타는 필수)<input name="cancelNote" maxlength="60"></label>';
  let title,body,label,success;
  if(kind==="confirm"){
    if(!targets.length){const sku=picked.filter(o=>flowConfirmIssue(o)==="SKU 미연결").length;return notify("주문확인할 수 있는 주문이 없습니다."+(sku?" SKU 미연결 "+fmt.format(sku)+"건은 상품매칭에서 연결해 주세요.":""));}
    const sku=picked.filter(o=>flowConfirmIssue(o)==="SKU 미연결").length,other=skipped-sku;
    title="선택 주문확인";label=n+"건 주문확인";success=n+"건을 주문확인했습니다.";
    body='<p class="wide">'+n+'건을 주문확인합니다. 확인한 주문은 인쇄대기 목록으로 넘어갑니다.'+(skipped?' 제외 '+fmt.format(skipped)+'건: SKU 미연결 '+fmt.format(sku)+'건, 수집 상태 아님 '+fmt.format(other)+'건':'')+'</p>';
  }else if(kind==="approve"){
    if(!targets.length)return notify("취소 승인할 취소요청 주문을 선택해 주세요.");
    const tracked=targets.filter(o=>o.tracking).length;
    title="취소 승인";label="취소 확정";success=n+"건을 취소 처리했습니다.";
    body='<p class="wide">'+n+'건을 취소로 확정합니다. 확정한 취소는 되돌릴 수 없습니다.'+(tracked?' 송장이 등록된 주문 '+fmt.format(tracked)+'건이 포함되어 있습니다. 택배 접수를 먼저 취소해 주세요.':'')+'</p>'+reasonFields;
  }else if(kind==="reject"){
    if(!targets.length)return notify("거절할 취소요청·출고후취소 주문을 선택해 주세요.");
    const a=targets.filter(o=>o.flow==="취소요청").length,b=targets.length-a;
    title="취소 거절";label="거절";success=n+"건의 취소를 거절했습니다.";
    body='<p class="wide">취소요청 '+fmt.format(a)+'건은 주문을 계속 진행하고(확인·송장 상태로), 출고후취소 '+fmt.format(b)+'건은 출고 상태로 되돌립니다. 판매처에서 이미 취소가 확정된 주문은 판매자센터에서 취소가 철회되었는지 먼저 확인해 주세요. 같은 취소 상태로는 다시 올라오지 않습니다.</p><label class="wide">메모 (선택)<input name="cancelNote" maxlength="60"></label>';
  }else{
    if(!targets.length)return notify("회수 확인할 출고후취소 주문을 선택해 주세요.");
    title="반품 회수 확인";label="회수 확인";success=n+"건을 반품완료로 기록했습니다.";
    body='<p class="wide">'+n+'건을 반품완료로 기록합니다. 되돌릴 수 없습니다.</p>'+reasonFields+
      '<fieldset class="wide"><legend>회수 상태</legend><label class="check"><input type="radio" name="returnGrade" value="양품" required> 양품</label><label class="check"><input type="radio" name="returnGrade" value="불량"> 불량</label></fieldset>'+
      '<p class="muted wide">현재 재고는 양품·불량 모두 복원된 것으로 계산됩니다. 불량은 상품 재고에서 직접 빼 주세요.</p>';
  }
  const form=formDialog(title,body,async values=>{
    const meta={at:new Date().toISOString(),by:"user"},set=new Set(targets.map(o=>o.id));
    await commit({...store,orders:store.orders.map(o=>set.has(o.id)&&ok(o)?flowResolve(o,kind,values,meta):o)});
  },label,success);
  if(form.elements.cancelReason)form.elements.cancelReason.required=true;
}
function completeSelected() {
  const ids=selectedWorkflowIds();
  const eligible=o=>ids.has(o.id)&&queues.shippingWork[1](o)&&o.market!=="naver";
  const count=store.orders.filter(eligible).length;
  if(!count){notify("발송처리할 주문을 선택해 주세요.");return;}
  formDialog("선택 주문 발송처리",'<p class="wide">'+fmt.format(count)+'건을 발송완료로 기록합니다.</p>'+
    '<label>발송일<input type="date" name="shipDate" value="'+day()+'" required></label>',async ({shipDate})=>{
      await commit({...store,orders:store.orders.map(o=>eligible(o)?{...o,status:"발송완료",shipDate}:o)});
    },"발송완료로 저장","발송처리를 저장했습니다.");
}
function openOrder(id) {
  const existing=store.orders.find(o=>o.id===id);
  const o=existing||{date:day(),channel:"쿠팡",qty:1,price:0,cost:0,fee:0,shipping:0,pack:0,discount:0,status:"신규"};
  const known=store.products.map(p=>[p.sku,p.name+" ("+p.sku+")"]);
  if(o.sku&&!known.some(([sku])=>sku===o.sku))known.push([o.sku,o.sku]);
  const form=formDialog(existing?"주문·송장 수정":"주문 등록",
    '<label>주문일<input type="date" name="date" value="'+esc(o.date)+'" required></label>'+
    select("판매처","channel",[...new Set([...businessChannels(),...(existing?[existing.channel]:[])])],o.channel)+field("주문번호","number",o.number,false,0,true)+field("주문상품번호 (선택)","line",o.line)+
    select("관리 상품 SKU","sku",[["","직접 입력 상품"],...known],o.sku||"")+field("상품명","name",o.name,false,0,true)+
    field("수량","qty",o.qty,true,1,true)+field("판매단가 (원)","price",o.price,true,0,true)+field("단위원가 (원)","cost",o.cost,true,0,true)+field("판매수수료 합계","fee",o.fee,true)+field("배송비 합계","shipping",o.shipping,true)+field("포장비 합계","pack",o.pack,true)+field("할인 부담금 합계","discount",o.discount,true)+
    '<label>발송일<input type="date" name="shipDate" value="'+esc(o.shipDate||"")+'"></label>'+
    field("정산예정금액 (선택)","settlement",o.settlement??"",true)+field("구매자 결제 배송비 (선택)","shippingPaid",o.shippingPaid??"",true)+
    '<label class="check"><input type="checkbox" name="exchanged"'+(o.exchanged?" checked":"")+'> 교환 처리된 주문상품</label>'+
    field("고객명","customer",o.customer||"")+field("배송메모","deliveryMemo",o.deliveryMemo||"")+select("처리 상태","status",states,o.status)+(flowActive()?select("취소 사유 (취소로 바꿀 때 필수)","cancelReason",[["","선택 안 함"],...flowCancelReasons],o.cancelReason||"")+'<label>취소 메모 (기타는 필수)<input name="cancelNote" maxlength="60" value="'+esc(o.cancelNote||"")+'"></label>':"")+
    '<label>택배사<input name="carrier" list="office-carriers" value="'+esc(o.carrier||"")+'" maxlength="120"><datalist id="office-carriers">'+officeRows("carriers").map(row=>'<option value="'+esc(row.name)+'"></option>').join("")+'</datalist></label>'+field("송장번호","tracking",o.tracking)+
    (o.market?'<p class="muted wide">API 주문의 재고는 관리 상품 SKU를 연결하면 반영됩니다. 단위원가·수수료·배송비·포장비·할인을 확인한 뒤 비용 확인 완료를 선택하세요.</p>'+
      field("판매금액 합계 (원)","marketGross",o.marketGross,true,0,true)+
      '<label class="check"><input type="checkbox" name="costsReviewed"'+(o.costsReviewed?" checked":"")+'> 비용 확인 완료</label>':""),
    async values=>{
      const cleaned=normalize(o.market?{...values,channel:o.channel}:values,existing?.id);
      if(o.stockOverride!==undefined)cleaned.stockOverride=o.stockOverride;
      if(flowActive()&&cleaned.status==="취소"){
        if(values.cancelReason)cleaned.cancelReason=values.cancelReason;
        if(values.cancelNote?.trim())cleaned.cancelNote=values.cancelNote.trim().slice(0,60);
        if(cleaned.cancelReason==="기타"&&!cleaned.cancelNote)throw Error("기타 사유는 메모를 입력해 주세요.");
      }
      if(values.deliveryMemo)cleaned.deliveryMemo=values.deliveryMemo.trim();
      if(values.customer.trim())cleaned.customer=values.customer.trim();
      if(values.shipDate)cleaned.shipDate=values.shipDate;
      if(values.exchanged==="on")cleaned.exchanged=true;
      for(const field of ["settlement","shippingPaid"])if(values[field]!=="")cleaned[field]=Number(values[field]);
      if(o.market)Object.assign(cleaned,{market:o.market,marketSku:o.marketSku,marketGross:Number(values.marketGross),costsReviewed:values.costsReviewed==="on"});
      if(store.orders.some(x=>x.id!==id&&key(x)===key(cleaned)))throw Error("같은 판매처·주문번호·주문상품번호가 이미 있습니다.");
      return commit({...store,orders:[...store.orders.filter(x=>x.id!==id),cleaned]},undefined,undefined,true);
    });
  form.elements.sku.addEventListener("change",()=>{
    const item=store.products.find(p=>p.sku===form.elements.sku.value);
    if(item){form.elements.name.value=item.name;form.elements.cost.value=item.cost;}
  });
  if(o.market){
    form.elements.channel.disabled=true;
    form.elements.number.readOnly=true;
    form.elements.line.readOnly=true;
  }
}
function normalize(raw,id=crypto.randomUUID()) {
  const o={id};
  for(const k of ["date","channel","number","line","sku","name","status","carrier","tracking"]){
    o[k]=String(raw[k]??"").trim();
    if(o[k].length>120)throw Error("문자 입력은 120자까지 가능합니다.");
  }
  o.status ||= "신규";
  const product=store.products.find(p=>p.sku===o.sku);
  o.name ||= product?.name||"";
  if(!/^\d{4}-\d{2}-\d{2}$/.test(o.date)||!Number.isFinite(Date.parse(o.date))||new Date(o.date).toISOString().slice(0,10)!==o.date||(!businessChannels().includes(o.channel)&&!store.orders.some(old=>old.id===id&&old.channel===o.channel))||!states.includes(o.status)||!o.number||!o.name)throw Error("주문일, 지원 판매처, 주문번호, 상품명과 상태를 확인해 주세요.");
  for(const k of ["qty","price","cost","fee","shipping","pack","discount"]){
    let v=String(raw[k]??"").trim();
    if(!v&&k==="cost")v=String(product?.cost??"");
    if(!v&&["qty","price","cost"].includes(k))throw Error("수량, 판매단가와 단위원가가 필요합니다.");
    v=v.replaceAll(",","");
    if(v&&!/^\d+$/.test(v))throw Error("금액과 수량은 정수로 입력해 주세요.");
    o[k]=Number(v);
    if(o[k]<(k==="qty"?1:0)||o[k]>1e9)throw Error("금액 또는 수량 범위를 확인해 주세요.");
  }
  if(o.qty>100000)throw Error("주문당 수량은 100,000개까지 입력할 수 있습니다.");
  return o;
}
const csvFields=[["date","주문일"],["channel","판매처"],["number","주문번호"],["line","주문상품번호"],["sku","SKU"],["name","상품명"],["qty","수량"],["price","판매단가"],["cost","단위원가"],["fee","판매수수료"],["shipping","배송비"],["pack","포장비"],["discount","할인부담금"],["status","상태"],["carrier","택배사"],["tracking","송장번호"]];
function csvParse(text) {
  const rows=[];let row=[],value="",quoted=false,closed=false;
  const endCell=()=>{row.push(value);value="";closed=false;};
  const endRow=()=>{endCell();if(row.some(v=>v.trim()))rows.push(row);row=[];};
  const clean=text.replace(/^\uFEFF/,"");
  for(let i=0;i<clean.length;i++){
    const c=clean[i];
    if(quoted){
      if(c==='"'&&clean[i+1]==='"'){value+='"';i++;}
      else if(c==='"'){quoted=false;closed=true;}else value+=c;
    }else if(c===","){endCell();}
    else if(c==="\r"||c==="\n"){if(c==="\r"&&clean[i+1]==="\n")i++;endRow();}
    else if(c==='"'&&!value&&!closed){quoted=true;}
    else if(closed||c==='"'){throw Error("CSV의 따옴표 형식을 확인해 주세요.");}
    else value+=c;
  }
  if(quoted)throw Error("닫히지 않은 CSV 따옴표가 있습니다.");
  endRow();return rows;
}
async function readTable(file) {
  const excel=/\.xlsx$/i.test(file.name);
  if(file.size>(excel?8000000:2000000))throw Error(excel?"엑셀 파일을 8MB 이하로 나누어 주세요.":"CSV 파일을 2MB 이하로 나누어 주세요.");
  const bytes=await file.arrayBuffer();
  if(excel)return readWorkbook(bytes);
  let decoded;
  try{decoded=new TextDecoder("utf-8",{fatal:true}).decode(bytes);}
  catch{decoded=new TextDecoder("euc-kr").decode(bytes);}
  return csvParse(decoded);
}
async function readWorkbook(buffer,sheetName) {
  const bytes=new Uint8Array(buffer), zip=new DataView(buffer), decoder=new TextDecoder();
  const invalid=()=>Error("엑셀 파일을 읽을 수 없습니다. .xlsx 형식으로 다시 저장해 주세요.");
  const u16=offset=>zip.getUint16(offset,true), u32=offset=>zip.getUint32(offset,true);
  let end=bytes.length-22;
  for(;end>=Math.max(0,bytes.length-65557);end--){
    if(u32(end)===0x06054b50&&end+22+u16(end+20)===bytes.length)break;
  }
  if(end<Math.max(0,bytes.length-65557)||u16(end+4)||u16(end+6))throw invalid();
  const entries=new Map();
  for(let offset=u32(end+16),i=0;i<u16(end+10);i++){
    if(offset+46>end||u32(offset)!==0x02014b50)throw invalid();
    const length=u16(offset+28);
    entries.set(decoder.decode(bytes.subarray(offset+46,offset+46+length)),offset);
    offset+=46+length+u16(offset+30)+u16(offset+32);
  }
  const elements=(xml,name)=>Array.from(xml.getElementsByTagNameNS("*",name));
  async function xml(path) {
    const entry=entries.get(path);
    if(entry===undefined)throw invalid();
    const local=u32(entry+42), size=u32(entry+24), packed=u32(entry+20), method=u16(entry+10);
    if(size>16000000||u16(entry+8)&1||local+30>end||u32(local)!==0x04034b50)throw invalid();
    const start=local+30+u16(local+26)+u16(local+28);
    if(start+packed>end||![0,8].includes(method))throw invalid();
    let data=bytes.subarray(start,start+packed);
    if(method===8){
      const reader=new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw")).getReader();
      data=new Uint8Array(size);
      let written=0;
      try {
        for(let part=await reader.read();!part.done;part=await reader.read()){
          if(written+part.value.length>size)throw invalid();
          data.set(part.value,written);
          written+=part.value.length;
        }
      } finally {await reader.cancel();}
      if(written!==size)throw invalid();
    }
    if(data.length!==size)throw invalid();
    const text=decoder.decode(data);
    if(/<!DOCTYPE/i.test(text))throw invalid();
    const doc=new DOMParser().parseFromString(text,"application/xml");
    if(elements(doc,"parsererror").length)throw invalid();
    return doc;
  }
  const book=await xml("xl/workbook.xml");
  const sheets=elements(book,"sheet");
  const sheet=sheetName?sheets.find(item=>item.getAttribute("name")===sheetName):sheets[0];
  if(sheetName&&!sheet)throw Error(sheetName+" 시트가 필요합니다.");
  const id=Array.from(sheet?.attributes||[]).find(attr=>attr.localName==="id")?.value;
  const rels=elements(await xml("xl/_rels/workbook.xml.rels"),"Relationship");
  const relation=rels.find(rel=>rel.getAttribute("Id")===id&&rel.getAttribute("Type")?.endsWith("/worksheet"));
  const target=relation?.getAttribute("Target");
  if(!target||relation.getAttribute("TargetMode")==="External")throw invalid();
  const path=new URL(target,"https://workbook.invalid/xl/workbook.xml");
  if(path.origin!=="https://workbook.invalid"||!path.pathname.startsWith("/xl/"))throw invalid();
  const readText=node=>elements(node,"t").filter(t=>t.parentNode.localName!=="rPh").map(t=>t.textContent).join("");
  const strings=entries.has("xl/sharedStrings.xml")?elements(await xml("xl/sharedStrings.xml"),"si").map(readText):[];
  const date1904=["1","true"].includes(elements(book,"workbookPr")[0]?.getAttribute("date1904"));
  const rows=[];
  for(const row of elements(await xml(path.pathname.slice(1)),"row")){
    const values=[];
    for(const cell of elements(row,"c")){
      const letters=/^[A-Z]+/.exec(cell.getAttribute("r")||"")?.[0];
      const column=letters?[...letters].reduce((n,c)=>26*n+c.charCodeAt(0)-64,0)-1:values.length;
      if(column>=128)continue;
      const type=cell.getAttribute("t"), value=elements(cell,"v")[0]?.textContent??"";
      let text=type==="inlineStr"?readText(cell):type==="s"?strings[Number(value)]??"":value;
      if(rows.length&&["주문일","date"].includes(rows[0][column]?.trim())&&(!type||type==="n")&&/^\d+(?:\.\d+)?$/.test(text)){
        const serial=Math.floor(Number(text));
        const epoch=date1904?Date.UTC(1904,0,1):Date.UTC(1899,11,serial<60?31:30);
        if(serial<=2957003)text=new Date(epoch+serial*86400000).toISOString().slice(0,10);
      }
      values[column]=text;
    }
    if(values.some(value=>value!=="")){
      if(rows.length>=50001)throw Error("엑셀 파일을 50,000행 이하로 나누어 주세요.");
      const cells=Array.from(values,value=>value??"");
      Object.defineProperty(cells,"sheetRow",{value:Number(row.getAttribute("r"))||rows.length+1});
      rows.push(cells);
    }
  }
  return rows;
}
function csvBlob(rows) {
  const csv=rows.map(row=>row.map(v=>{
    const s=String(v??"");
    return '"'+(/^\s*[=+\-@\t\r\n]/.test(s)?"'":"")+s.replaceAll('"','""')+'"';
  }).join(",")).join("\r\n");
  return new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"});
}
function formatButtons(label,action) {
  return btn(label+" CSV",action)+btn(label+" 엑셀",action+"-xlsx-file");
}
function tabularBlob(filename,rows) {
  return filename.endsWith(".xlsx") ? workbookBlob(rows) : csvBlob(rows);
}
function download(filename,rows) {
  downloadBlob(filename,tabularBlob(filename,rows));
}
function downloadBlob(filename,blob) {
  const url=URL.createObjectURL(blob);
  const a=document.createElement("a");a.href=url;a.download=filename;a.click();
  setTimeout(()=>URL.revokeObjectURL(url),500);
}
const printFolders=new Map();
const printFolderKey=()=> (demo?"demo:":"business:")+business;
const printFolderSupported=()=>typeof window.showDirectoryPicker==="function"&&typeof indexedDB!=="undefined";

async function printFolderStorage(key, handle) {
  const db=await new Promise((resolve,reject)=>{
    const request=indexedDB.open("marketdesk-print-folders",1);
    request.onupgradeneeded=()=>request.result.createObjectStore("folders");
    request.onsuccess=()=>resolve(request.result);
    request.onerror=()=>reject(request.error);
  });
  try {
    return await new Promise((resolve,reject)=>{
      const read=handle===undefined;
      const tx=db.transaction("folders",read?"readonly":"readwrite");
      const folders=tx.objectStore("folders");
      const request=read?folders.get(key):handle?folders.put(handle,key):folders.delete(key);
      tx.oncomplete=()=>resolve(request.result);
      tx.onabort=()=>reject(tx.error||request.error);
    });
  } finally {db.close();}
}
function renderPrintFolder() {
  const panel=$("print-folder");
  if(!panel)return;
  if(!printFolderSupported()){
    panel.innerHTML=panelHead("저장 위치 · 브라우저 다운로드 폴더")+
      '<p class="totals">현재 브라우저에서는 앱에서 폴더를 지정할 수 없습니다. 브라우저 다운로드 설정에서 위치를 변경할 수 있습니다.</p>';
    return;
  }
  const key=printFolderKey();
  if(!printFolders.has(key)){
    printFolders.set(key,undefined);
    void printFolderStorage(key).then(handle=>printFolders.set(key,handle||null))
      .catch(()=>printFolders.set(key,null)).finally(renderPrintFolder);
  }
  const handle=printFolders.get(key);
  panel.innerHTML=panelHead("저장 위치: "+(handle?esc(handle.name):handle===null?"브라우저 다운로드 폴더":"확인 중"),
    handle===undefined?"":btn(handle?"폴더 변경":"폴더 설정","print-folder-pick")+(handle?btn("기본 다운로드 사용","print-folder-clear"):""));
}
async function changePrintFolder(clear, button) {
  if(!printFolderSupported())return;
  const key=printFolderKey();
  button.disabled=true;
  try {
    const handle=clear?null:await window.showDirectoryPicker({id:"marketdesk-print-"+business,mode:"readwrite"});
    await printFolderStorage(key,handle);
    printFolders.set(key,handle);
    renderPrintFolder();
  } catch(error) {
    if(error.name==="AbortError")return;
    throw Error("폴더 설정을 저장하지 못했습니다. 브라우저의 폴더 접근 권한을 확인해 주세요.");
  } finally {button.disabled=false;}
}
async function exportPrintFile(filename, rows) {
  if(!printFolderSupported())return download(filename,rows);
  const handle=printFolders.get(printFolderKey());
  if(handle===undefined)throw Error("저장 위치를 확인하는 중입니다. 잠시 후 다시 시도해 주세요.");
  if(!handle)return download(filename,rows);
  if(await handle.requestPermission({mode:"readwrite"})!=="granted"){
    throw Error("폴더에 저장할 권한이 없습니다. 폴더를 다시 설정하거나 기본 다운로드를 선택해 주세요.");
  }
  const uniqueName=filename.replace(/(\.(?:csv|xlsx))$/,"-"+crypto.randomUUID().slice(0,12)+"$1");
  try {
    await writeFolderFile(handle,uniqueName,tabularBlob(filename,rows));
  } catch {
    throw Error("선택한 폴더에 파일을 저장하지 못했습니다. 폴더 위치와 권한을 확인해 주세요.");
  }
  notify(handle.name+"에 "+uniqueName+"을 저장했습니다.");
}
async function writeFolderFile(folder,filename,blob) {
  const writer=await (await folder.getFileHandle(filename,{create:true})).createWritable();
  try {
    await writer.write(blob);
    await writer.close();
  } catch(error) {
    await writer.abort().catch(()=>{});
    throw error;
  }
}
async function importOrders(file) {
  const source=store;
  const [header,...rows]=await readTable(file);
  if(switching||store!==source)throw Error("현재 사업자의 자료가 변경되었습니다. 사업자를 확인한 뒤 파일을 다시 가져와 주세요.");
  if(!rows.length) throw Error("파일에 주문 행이 없습니다.");
  const columns=Object.fromEntries(csvFields.map(([k,v])=>[k,header.findIndex(h=>[k,v].includes(h.trim()))]));
  if(["date","channel","number","qty","price"].some(k=>columns[k]<0))throw Error("가져오기 양식에서 주문일, 판매처, 주문번호, 수량, 판매단가 열을 확인해 주세요.");
  const seen=new Set(store.orders.map(key)), accepted=[];
  let duplicates=0;
  for(const [i,row] of rows.entries()){
    try{
      const raw=Object.fromEntries(Object.entries(columns).map(([k,c])=>[k,row[c]??""]));
      if(seen.has(key({channel:raw.channel.trim(),number:raw.number.trim(),line:raw.line.trim()}))){duplicates++;continue;}
      const o=normalize(raw);
      seen.add(key(o));accepted.push(o);
    }catch(error){throw Error((i+2)+"번째 줄 · "+error.message);}
  }
  if(accepted.length)await commit({...store,orders:[...store.orders,...accepted]});
  notify(accepted.length+"건 가져옴 · 중복 "+duplicates+"건 제외");
}
function demoData() {
  const products=[["AL500","구운 아몬드 500g",4400,120],["MX500","오리지날 믹스넛 500g",3800,3],["WN500","호두 500g",5200,60],["CN500","캐슈넛 500g",5200,40]].map(([sku,name,cost,units])=>({sku,name,cost,units,limit:5}));
  const samples=[[0,"쿠팡","신규",3,10400],[1,"네이버","포장중",2,9900],[2,"쿠팡","발송완료",4,11900],[3,"올레즈","신규",1,12900],[1,"쿠팡","발송완료",1,10800],[0,"네이버","취소",2,10400]];
  return {products,orders:samples.map(([i,channel,status,qty,price],j)=>({id:"sample-"+j,number:"예시-"+(10001+j),line:"",date:day(),sku:products[i].sku,name:products[i].name,status,channel,qty,price,cost:products[i].cost,fee:Math.round(price*qty*.1),shipping:2900,pack:350,discount:500,carrier:status==="발송완료"?"CJ대한통운":"",tracking:status==="발송완료"?"0000000000":""})),
    schedules:[["발주","견과류 발주","호두·아몬드 부족분",0],["입고","한국견과유통 입고 예정","거래명세서로 재고 반영",3],["생산","땅콩 소포장 생산","",5],["발송","정기 배송 마감","",8]].map(([kind,title,memo,offset],i)=>({id:"sch-"+i,date:shiftDate(day(),offset),kind,title,memo,done:false}))};
}
document.addEventListener("click",async event=>{
  const item=event.target.closest("[data-action]");
  if(!item)return;
  const excel=item.dataset.action.endsWith("-xlsx-file");
  const action=excel?item.dataset.action.slice(0,-10):item.dataset.action;
  const extension=excel?".xlsx":".csv";
  try{
    if((switching||busy)&&action!=="close")return;
  if(action==="open-window"){
    const local=["127.0.0.1","localhost","127.0.0.2"].includes(location.hostname);
    const target=local?location.href:marketdeskUrl;
    const opened=window.open(target,"_blank");
    if(opened)opened.opener=null;
    else{
      $("dialog-body").innerHTML='<div class="dialog-head"><h2>새 창으로 열기</h2>'+btn("닫기","close")+
        '</div><div class="fields"><label class="wide">팝업이 막혀 있습니다. 아래 주소를 새 창에 붙여 넣어 주세요.<input readonly value="'+esc(target)+'"></label></div>';
      $("dialog").showModal();
    }
    return;
  }
    if(action==="share-work"){await shareWork();return;}
    if(action.startsWith("office-")){await officeAction(action.slice(7),item);return;}
    if(action==="range-preset"){rangeByPage[page()]={...statsPeriod(item.dataset.preset)};render();}
    if(action==="all-dates"){rangeByPage[page()]={start:"",end:""};render();}
    if(action==="range-month"){const next=monthRange(dateRange(page()).start,Number(item.dataset.delta));if(next){rangeByPage[page()]=next;render();}else notify("오늘 이후의 달은 조회할 수 없습니다.");}
    if(action==="stats-month"){const f=statsFilter(),next=monthRange(f.start,Number(item.dataset.delta));if(next){Object.assign(f,next,{preset:"지정"});render();}else notify("오늘 이후의 달은 조회할 수 없습니다.");}
    if(action==="business-name")openBusinessName();
    if(action==="flow-enable")openFlowEnable();
    if(action==="flow-disable")openFlowDisable();
    if(action==="ledger-enable")openLedgerEnable();
    if(action==="ledger-disable")openLedgerDisable();
    if(action==="ledger-adjust")openLedgerAdjust();
    if(action==="business-switch")await changeBusiness(item.dataset.business);
    if(action==="seller-login")openSellerLogin(item.dataset.channel);
    if(action==="delete-channel")deleteChannel(item.dataset.channel);
    if(action==="add-channel")addChannel();
    if(action==="market-retry"){marketLoaded=false;await loadMarkets();}
    if(action==="market-key")openMarketKey(item.dataset.market);
    if(action==="market-test"||action==="market-sync")await runMarket(item.dataset.market,action==="market-test"?"test":"sync",item);
    if(action==="order")openOrder(item.dataset.id);
    if(action==="delete-orders")deleteOrdersDialog();
    if(action==="match-order")matchOrder(item.dataset.id);
    if(action==="complete-selected")completeSelected();
    if(action==="flow-confirm")flowBulk("confirm");
    if(action==="flow-approve")flowBulk("approve");
    if(action==="flow-reject")flowBulk("reject");
    if(action==="flow-returned")flowBulk("returned");
    if(action==="print-rule-add")openPrintRule();
    if(action==="print-rule-edit")openPrintRule(Number(item.dataset.index));
    if(action==="print-rule-up")await movePrintRuleUp(Number(item.dataset.index));
    if(action==="print-rule-delete")removePrintRule(Number(item.dataset.index));
    if(action==="workflow-all"||action==="workflow-none"){
      $("content").querySelectorAll('[name="workflow-order"]').forEach(input=>input.checked=action==="workflow-all");
    }
    if(action==="purchase-entry")openPurchase(item.dataset.id,item.dataset.type);
    if(action==="statement-cancel"){statementOperation?.abort();$("statement-status").textContent="문서 읽기를 중지했습니다.";$("statement-cancel").hidden=true;}
    if(action==="schedule-type-add")openScheduleType();
    if(action==="schedule-type-edit")openScheduleType(item.dataset.id);
    if(action==="schedule-type-delete")deleteScheduleType(item.dataset.id);
    if(action==="scroll-to"){document.getElementById(item.dataset.target)?.scrollIntoView({behavior:"smooth",block:"start"});}
    if(action==="orders-more"){orderRowLimit+=500;render();}
    if(action==="calendar-day"){dashDay=item.dataset.date;render();}
    if(action==="schedule-add")openSchedule(null,item.dataset.date);
    if(action==="schedule-edit")openSchedule(item.dataset.id);
    if(action==="schedule-delete")deleteSchedule(item.dataset.id);
    if(action==="schedule-done")await toggleSchedule(item.dataset.id);
    if(action==="schedule-month"){
      const dir=Number(item.dataset.dir);
      scheduleMonth=dir===0?day().slice(0,7):shiftDate(scheduleMonth+"-01",0,dir).slice(0,7);
      render();
    }

    if(action==="statement-reset"){statementDraft=statementEmpty();statementApplied=0;render();}
    if(action==="statement-parse"){
      const text=$("statement-text").value;
      (statementDraft??=statementEmpty()).text=text;
      fillStatement(text,"붙여넣은 내용");
    }
    if(action==="statement-apply"){
      try{await applyStatement();}
      catch(error){$("statement-error").textContent=error.message;}
    }
    if(action==="production-entry")openProduction(item.dataset.id);
    if(action==="product")openProduct(item.dataset.id);
    if(action==="product-template")download("product-import-template.xlsx",[productColumns.map(([,label])=>label)]);
    if(action==="product-import")$("product-file").click();
    if(action==="show-product-costs")$("product-costs").focus();
    if(action==="cost-import")$("cost-file").click();
    if(action==="recipe-import")$("recipe-file").click();
    if(action==="recipe-export")exportRecipes();
    if(action==="recipe-auto-edit")editAutoNeeds(item.dataset.id);
    if(action==="bulk-material-edit"||action==="bulk-material-delete")editBulkMaterial(item.dataset.name,action==="bulk-material-delete");
    if(action==="bulk-material-fill-date")await fillBulkPriceDates();
    if(action==="bulk-material-xlsx")download("벌크원재료_"+day()+".xlsx",[bulkMaterialColumns,...activeBulkMaterials().map(bulkMaterialValues)]);
    if(action==="close")$("dialog").close();
    if(action==="retry")await load();
    if(action==="jump"){rangeByPage.orders={...dateRange("home")};filter={q:"",channel:"",status:item.dataset.status};}
    if(action==="import")$("file").click();
    if(action==="template")download("order-import-template"+extension,[csvFields.map(x=>x[1])]);
    if(action==="collect-all"||action==="collect-none"){
      $("content").querySelectorAll('[name="collect-market"]').forEach(input=>input.checked=action==="collect-all");
      collectionSelections.set(business,new Set(selectedCollectionChannels()));
    }
    if(action==="collect-one")await collectSelected([item.dataset.channel]);
    if(action==="collect-selected")await collectSelected(selectedCollectionChannels());
    if(action==="invoice-template")download("invoice-import-template"+extension,[["판매처","주문번호","주문상품번호","택배사","송장번호"]]);
    if(action==="import-invoices")$("invoices").click();
    if(action==="print-folder-pick"||action==="print-folder-clear")await changePrintFolder(action==="print-folder-clear",item);
    if(action==="export-orders"||action==="export-pick-list"){
      const ids=selectedWorkflowIds();
      const rows=filtered().filter(o=>ids.has(o.id));
      if(!rows.length){notify("내보낼 주문이 없습니다.");return;}
      if(action==="export-orders"){
        await exportPrintFile("orders-"+business+"-"+day()+extension,[csvFields.map(x=>x[1]).concat("판매금액","배송메모"),...rows.map(o=>csvFields.map(([k])=>k==="name"?printText(o.name,k):o[k]).concat(info(o).gross,printText(o.deliveryMemo,"deliveryMemo")))]);
      }else{
        const products=new Map();
        for(const o of rows){
          const product=store.products.find(p=>p.sku===o.sku);
          const name=product?.name||o.name;
          const key=JSON.stringify([o.sku,name]);
          products.set(key,(products.get(key)||0)+o.qty);
        }
        await exportPrintFile("pick-list-"+business+"-"+day()+extension,[["SKU","상품명","출고수량"],...[...products].map(([key,qty])=>[...JSON.parse(key),qty])]);
      }
    }
    if(action==="send-invoice"){
      const order=store.orders.find(o=>o.id===item.dataset.id);
      formDialog("네이버 송장 전송",'<p class="wide">상품주문 '+esc(order.line)+' · '+esc(order.carrier)+' · '+esc(order.tracking)+'</p>',async ()=>{
        if(busy||switching)throw Error("진행 중인 작업이 있습니다.");
        busy=true;renderBusiness();
        try{await marketCall({market:order.market,action:"dispatch",id:order.id,rev});await load();}
        finally{busy=false;renderBusiness();}
      },"네이버에 전송","송장을 전송했습니다.");
    }
    if(action==="stats-xlsx"){
      const form=$("stats-form");
      if(!applyStats(form))return;
      const f=statsFilter(),{rows}=dailySales(store.orders,f);
      render();
      if(!rows.length){notify("내려받을 판매 내역이 없습니다.");return;}
      download("일자별판매_"+names[business]+"_"+f.start+"_"+f.end+".xlsx",[[f.basis==="date"?"주문일자":"발송일자",...statsColumns.slice(1)],...rows]);
    }
    if(action==="invoice-channel"){
      filter.q="";
      filter.status="";
      filter.channel=item.dataset.channel;
      render();
      $("channel").focus();
    }
    if(action==="tracking"||action==="invoice-channel-csv"){
      const rows=action==="invoice-channel-csv"
        ?sorted(periodOrders("dispatch").filter(o=>hasActiveInvoice(o)&&o.channel===item.dataset.channel))
        :filtered().filter(o=>o.tracking);
      if(!rows.length){notify("선택한 목록에 등록된 송장번호가 없습니다.");return;}
      download("shipments-business-"+business+extension,[["판매처","주문번호","주문상품번호","택배사","송장번호","상태"],...rows.map(o=>[o.channel,o.number,o.line,o.carrier,o.tracking,o.status])]);
    }
    if(action==="demo"){
      const wasDemo=demo;
      if(!wasDemo)demoStores=makeDemoStores();
      let target="1";
      if(wasDemo)try{const saved=sessionStorage.getItem("market-business");target=Object.hasOwn(defaultNames,saved)?saved:"1";}catch{}
      switching=true;
      renderBusiness();
      demo=!wasDemo;
      marketLoaded=false;
      marketConnections={};
      marketError="";
      try{await load(target);location.hash=demo?"home":"setup";}
      catch(error){demo=wasDemo;throw error;}
      finally{switching=false;render();}
    }
  }catch(error){notify(error.message);}
});
$("content").addEventListener("submit",event=>{
  if(event.target.matches(".recipe-blend-form")){
    event.preventDefault();
    if(!busy&&!switching)void updateRecipeBlend(event.target).catch(error=>notify(error.message));
    return;
  }
  if(event.target.matches(".recipe-actual-form")){
    event.preventDefault();
    if(!busy&&!switching)void updateRecipeActual(event.target).catch(error=>notify(error.message));
    return;
  }
  if(event.target.matches(".bulk-price-form")){
    event.preventDefault();
    if(!busy&&!switching)void updateBulkPrice(event.target).catch(error=>notify(error.message));
    return;
  }
  if(event.target.id==="standard-cost-form"){
    event.preventDefault();
    if(!busy&&!switching)void saveStandardCostInputs(event.target).catch(error=>notify(error.message));
    return;
  }
  if(event.target.id==="stats-form"){
    event.preventDefault();if(applyStats(event.target))render();return;
  }
  if(event.target.id!=="period-form")return;
  event.preventDefault();
  const range=readPeriod(event.target);
  if(range){rangeByPage[page()]=range;render();}
});
$("business").addEventListener("change",event=>{void changeBusiness(event.target.value);});
$("content").addEventListener("change",event=>{if(event.target.id!=="collect-days")return;const n=Number(event.target.value);if(collectionDayOptions.includes(n)){collectionDays=n;render();}});
$("invoices").addEventListener("change",async event=>{
  const file=event.target.files[0];event.target.value="";
  if(file)try{await importInvoices(file);}catch(error){notify(error.message);}
});
$("recipe-file").addEventListener("change",async event=>{
  const file=event.target.files[0];event.target.value="";
  if(file)try{await importRecipeWorkbook(file);}catch(error){notify(error.message);}
});
$("cost-file").addEventListener("change",async event=>{
  const file=event.target.files[0];event.target.value="";
  if(file)try{await importCostWorkbook(file);}catch(error){notify(error.message);}
});
$("product-file").addEventListener("change",async event=>{
  const file=event.target.files[0];event.target.value="";
  if(file)try{await importProducts(file);}catch(error){notify(error.message);}
});
$("file").addEventListener("change",async event=>{
  const file=event.target.files[0];event.target.value="";
  if(file)try{await importOrders(file);}catch(error){notify(error.message);}
});
$("content").addEventListener("input",event=>{
  if(event.target.name==="recipe-pick"){
    const row=officeRows("recipes").find(item=>item.id===event.target.value);
    const box=event.target.closest(".panel")?.querySelector(".recipe-cards2");
    if(row&&box){recipePick=row.id;box.innerHTML=recipeCard(row);}
    return;
  }
  if(event.target.name==="recipe-turn-kind"){
    const id=event.target.dataset.id,row=officeRows("recipes").find(item=>item.id===id);
    if(row){recipeKind.set(id,["manual","cycle"].includes(event.target.value)?event.target.value:"auto");const box=event.target.closest(".recipe-cards2");if(box)box.innerHTML=recipeCard(row);}
    return;
  }
  if(event.target.name==="recipe-turn-count"){
    const turns=event.target.valueAsNumber,id=event.target.dataset.id,kind=event.target.dataset.kind;
    const row=derivedRecipe(officeRows("recipes").find(item=>item.id===id));
    if(row&&Number.isInteger(turns)&&turns>=1&&turns<=999){
      turnCounts.set(id+":"+kind,turns);
      const card=event.target.closest(".recipe-card2"),raw=officeRows("recipes").find(item=>item.id===id);
      const bp=card.querySelector("[data-blend-pack]");if(bp)bp.textContent="합계 : "+blendPackFor(raw,kind,turns);
      card.querySelector("[data-turn-body]").innerHTML=needsTable(row[kind+"Needs"],turns,row,kind);
    }
    return;
  }
  if(event.target.name==="lap-count"){
    const laps=event.target.valueAsNumber,id=event.target.dataset.id,row=officeRows("recipes").find(item=>item.id===id);
    const valid=Number.isInteger(laps)&&laps>=1&&laps<=999;
    if(row){if(valid)lapCounts.set(id,laps);const card=event.target.closest(".recipe-card2"),n=valid?laps:(lapCounts.get(id)||1);card.querySelector("[data-lap-body]").innerHTML=cycleTable(row,n);const bp=card.querySelector("[data-blend-pack]");if(bp)bp.textContent="합계 : "+blendPackFor(row,"cycle",n);}
    return;
  }
  if(["estimate-price","estimate-tax"].includes(event.target.name)){
    const row=event.target.closest("tr"),input=row.querySelector('[name="estimate-price"]');
    const taxStatus=row.querySelector('[name="estimate-tax"]').value;
    const price=input.value!==""&&input.validity.valid?input.valueAsNumber:null;
    const {vat,total,profit,rate,lowProfit}=estimateProductProfit(Number(input.dataset.unitCost),price,taxStatus,Number(row.closest("form").dataset.feeRate));
    row.querySelector("[data-estimate-vat]").textContent=vat;
    row.querySelector("[data-estimate-total]").textContent=total;
    const baseOutput=row.querySelector("[data-estimate-base-profit]");
    if(baseOutput)baseOutput.textContent=input.dataset.baseCost===""?"—":estimateProductProfit(Number(input.dataset.baseCost),price,taxStatus,Number(row.closest("form").dataset.feeRate)).profit;
    const profitOutput=row.querySelector("[data-estimate-profit]");
    profitOutput.textContent=profit;
    profitOutput.classList.toggle("danger",lowProfit);
    const rateOutput=row.querySelector("[data-estimate-rate]");
    rateOutput.textContent=rate;
    rateOutput.classList.toggle("danger",lowProfit);
    return;
  }
  const id=event.target.id;
  if(id==="print-preview-value"||event.target.name==="previewField"){
    const value=$("print-preview-value").value;
    const field=$("content").querySelector('[name="previewField"]').value;
    const result=$("print-preview-result");
    try{result.textContent=value?(printText(value,field)||"(빈 값)"):"변경 후 텍스트가 여기에 표시됩니다.";}
    catch(error){result.textContent=error.message;}
    return;
  }
  if(id==="queue-search"){const q=event.target.value.trim().toLowerCase();$("queue-result").innerHTML=orderTable(queueRows(page(),q),true);return;}
  const field={query:"q",channel:"channel",status:"status"}[id];
  if(field){filter[field]=event.target.value;$("result").innerHTML=orderTable(filtered(),["ship","dispatch"].includes(page()));}
});
$("content").addEventListener("change",async event=>{
  if(event.target.name==="recipe-blend-grams"||event.target.name==="recipe-actual-grams"){
    const input=event.target,row=officeRows("recipes").find(item=>item.id===input.dataset.id);
    if(!row)return;
    const value=input.value.trim()===""?undefined:Number(input.value);
    const record={...row};
    if(input.name==="recipe-blend-grams"){
      const total=(row.materials||[]).reduce((sum,item)=>sum+item.grams,0);
      if(!(value>0&&value<=1000000)||!(total>0)){input.value=roundTo(total);return;}
      const ratio=value/total;
      record.materials=row.materials.map(item=>({...item,grams:Math.round(item.grams*ratio*1000)/1000}));
    }else if(value===undefined)delete record.actualGrams;
    else if(value>0&&value<=1000000)record.actualGrams=Math.round(value*1000)/1000;
    else{input.value=row.actualGrams??"";return;}
    await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(item=>item.id!==row.id),record]});
    return;
  }
  if(event.target.name==="estimate-price"&&event.target.form?.id==="standard-cost-form"){
    if(event.target.validity.valid)event.target.form.requestSubmit();
    return;
  }
  const input=event.target,form=input.form;
  if(input.id==="product-ranking-metric"){
    productRankingMetric=input.value;
    const orders=periodOrders("home").filter(order=>!["취소","반품"].includes(order.status));
    $("product-ranking-chart").innerHTML=productSalesRanking(orders);
    return;
  }
  if(input.name==="price"&&form?.matches(".bulk-price-form[data-tax]")){if(input.value!==""&&input.validity.valid)form.requestSubmit();return;}
  if(input.name==="fee-channel"){
    selectedFeeChannel=input.value;
    try{localStorage.setItem(feeStorageKey,selectedFeeChannel);}catch{}
    render();return;
  }
  if(input.name==="channel-fee"){void updateChannelFee(input).catch(error=>{notify(error.message);render();});return;}
  if(input.name==="material-tax"){void updateMaterialTax(input).catch(error=>{notify(error.message);render();});return;}
  if(input.name==="collect-market")collectionSelections.set(business,new Set(selectedCollectionChannels()));
  if(form?.id!=="stats-form")return;
  if(input.id==="stats-all"){for(const box of form.querySelectorAll('[name="market"]'))box.checked=input.checked;}
  if(input.name==="market")form.querySelector("#stats-all").checked=[...form.querySelectorAll('[name="market"]')].every(box=>box.checked);
  if(input.name==="preset"){
    if(input.value==="지정"){form.elements.start.focus();return;}
    const range=statsPeriod(input.value);form.elements.start.value=range.start;form.elements.end.value=range.end;
  }
  if(["start","end"].includes(input.name))form.elements.preset.value="지정";
});
const marketdeskUrl="https://claude.ai/artifact/3Rigwfrnbw5tFjr3aLRPHV";
const lastPageKey="marketdesk-last-page";
const rememberPage=()=>{try{if(location.hash.length>1)localStorage.setItem(lastPageKey,location.hash.slice(1));}catch{}};
window.addEventListener("hashchange",()=>{
  rememberPage();
  if(page()!=="orders")filter={q:"",channel:"",status:""};
  render();
  window.scrollTo(0,0);
});
function makeDemoStores(){
  return {"1":{...demoData(),businessName:"샘플 판매처 1"},"2":{orders:[],products:[],businessName:"샘플 판매처 2"},"3":{orders:[],products:[],businessName:"샘플 판매처 3"}};
}
const officeGroups = [
  ["상품관리", [["stock","상품순익 / 재고"],["recipes","제품 레시피"],["matches","매칭규칙관리"],["deduct","재고차감"],["restore","재고차감 취소"]]],
  ["배송업무", [["?order","신규 주문송장 만들기"],["orders","통합 주문"]]],
  ["송장목록", [["ship","전체송장 목록"],["waitingPrint","인쇄대기 목록"],["waitingShip","발송대기 목록"],["completed","발송완료 목록"],["voidInvoices","취소송장 목록"],["returned","반품송장 목록"],["exchanged","교환송장 목록"]]],
  ["C/S업무", [["support","C/S목록"],["returned","반품관리"],["customers","고객관리"]]],
  ["사입관리", [["purchaseOrders","발주관리"],["purchaseStatement","매입관리 (거래명세서 입고)"],["creditLedger","외상장부"],["stockHistory","재고 내역"],["purchases","사입 목록"],["bulkMaterials","벌크 원재료 목록"],["purchaseSupplies","기타 부자재"],["suppliers","사입처 관리"]]],
  ["통계", [["statistics","일자별 판매 현황"],["dailyFreight","일자별 배송비 현황"],["marketSales","판매처별 매출 현황"],["skuSales","상품별 매출 현황"],["marketSkuSales","판매처별 상품매출 현황"],["profit","판매 손익"]]],
  ["스케줄관리", [["schedule","월별 스케줄"]]],
  ["마켓관리자", [["marketAdmin","판매자센터 바로가기"],["setup","판매처 연결 관리"]]]
];
const settingsRows = [["collectionSetup","주문수집 열설정"],["carriers","택배사 관리"],["profile","내정보 관리"],["preferences","환경설정"],["printFolder","폴더 설정"]];
// 사용자 요청(#100)으로 메뉴에서 뺀 그룹입니다. 화면 이름(제목) 조회와 되살리기·합치기를 위해 코드에 남깁니다(docs/removed-features.md).
const removedOfficeGroups = [
  ["도구", [["home","시작페이지"],["privacy","개인정보 폐기"],["?clear-export","엑셀 캐시 삭제"],["invoiceSearch","송장 검색"]]],
  ["창", [["?sidebar","좌측메뉴 보이기"],["?workspace-layout-stacked","계단식배열"],["?workspace-layout-vertical","수직 배열"],["?workspace-layout-horizontal","수평 배열"],["?workspace-close","모든창 닫기"]]],
  ["도움말", [["home","홈페이지"],["guide","사용설명서"],["?support","내부 문의 기록"],["about","마켓데스크 정보"]]]
];
const officeLabels = Object.fromEntries([...officeGroups,...removedOfficeGroups].flatMap(([, rows]) => rows).concat(settingsRows));
// 지비(2)에서는 '사입처'를 '거래처'로 표시합니다(이름만 바뀌고 기능은 같음).
function supplierWord(){return business==="2"?"거래처":"사입처";}
function purchaseGroupWord(){return business==="2"?"매입관리":"사입관리";}
const purchaseGroupRef=officeGroups.find(([, rows])=>rows.some(item=>item[0]==="suppliers"));
const marketGroupRef=officeGroups.find(([, rows])=>rows.some(item=>item[0]==="marketAdmin"));
const purchaseMenuBase=purchaseGroupRef[1].map(item=>[...item]);
const marketMenuBase=marketGroupRef[1].map(item=>[...item]);
const supplierOwnLabels={purchases:"매입내역",purchaseOrders:"발주내역",creditLedger:"외상내역",stockHistory:"재고내역",bulkMaterials:"원재료내역",purchaseSupplies:"부자재내역"};
const purchaseLabelBase={purchases:"사입 목록",purchaseOrders:"발주관리",creditLedger:"외상장부",stockHistory:"재고 내역",bulkMaterials:"벌크 원재료 목록",purchaseSupplies:"기타 부자재"};
const productGroupRef=officeGroups.find(([, rows])=>rows.some(item=>item[0]==="stock"));
const productMenuBase=productGroupRef[1].map(item=>[...item]);
const productOwnLabels={stock:"상품내역",recipes:"상품레시피",matches:"상품매칭"};
const productLabelBase={stock:"상품순익 / 재고",recipes:"제품 레시피",matches:"매칭규칙관리"};
const pageLabel=(id,fallback)=>business==="2"?supplierOwnLabels[id]||productOwnLabels[id]||fallback:fallback;
function applySupplierWord(){
  const word=supplierWord(), own=business==="2";
  const group=purchaseGroupRef, marketGroup=marketGroupRef;
  let rows=purchaseMenuBase.map(item=>[...item]);
  let marketRows=marketMenuBase.map(item=>[...item]);
  const supplierRow=rows.find(item=>item[0]==="suppliers");
  supplierRow[1]=word+" 관리";
  if(own){
    // 지비: 매입관리 한 화면(매입내역)에서 거래명세서 등록·수동 등록 버튼으로 진행하고, 거래처 관리는 마켓관리자 아래로 옮깁니다.
    const pick=id=>rows.find(item=>item[0]===id);
    rows=["purchases","purchaseOrders","creditLedger","stockHistory","bulkMaterials","purchaseSupplies"].map(id=>{const item=pick(id);item[1]=supplierOwnLabels[id];return item;});
    marketRows=[...marketRows,supplierRow];
  }
  let productRows=productMenuBase.map(item=>[...item]);
  if(own){
    // 지비: 상품관리에는 상품내역·상품레시피만 두고, 상품매칭은 마켓관리자로, 재고차감·재고차감 취소는 매입관리로 옮깁니다.
    const take=id=>productRows.find(item=>item[0]===id);
    const matches=take("matches"), deduct=take("deduct"), restore=take("restore");
    marketRows=[...marketRows,matches];
    rows=[...rows,deduct,restore];
    productRows=productRows.filter(item=>!["matches","deduct","restore","recipes"].includes(item[0]));
    for(const item of [...productRows,matches])item[1]=productOwnLabels[item[0]];
  }
  productGroupRef[1]=productRows;
  for(const id of Object.keys(productOwnLabels)){officeLabels[id]=own?productOwnLabels[id]:productLabelBase[id];tabs[id]&&(tabs[id][0]=own?productOwnLabels[id]:productLabelBase[id]);}
  group[1]=rows;
  marketGroup[1]=marketRows;
  group[0]=purchaseGroupWord();
  tabs.purchases[0]=own?supplierOwnLabels.purchases:purchaseGroupWord();
  officeLabels.suppliers=word+" 관리";
  for(const id of Object.keys(supplierOwnLabels))officeLabels[id]=own?supplierOwnLabels[id]:purchaseLabelBase[id];
  officeLabels.purchaseStatement=own?"거래명세서 등록":"매입관리 (거래명세서 입고)";
  officeRecordFields.suppliers[0]=word+"명";
}
const collectionColumns = ["판매처","상품","상태","택배사·송장번호"];
const officeOrderViews = {
  voidInvoices: o=>o.status==="취소",
  returned: o=>o.status==="반품",
  exchanged: o=>!!o.exchanged,
  invoiceSearch: o=>!!o.tracking,
  deduct: o=>!!o.sku&&!usesStock(o)&&!["취소","반품"].includes(o.status),
  restore: usesStock
};
const officeRecordFields = {
  carriers: ["택배사명","택배사 코드","메모"],
  suppliers: ["사입처명","연락처","메모"],
  matches: ["판매처 상품코드","관리 상품 SKU","메모"],
  support: ["주문번호","처리 상태","문의·처리 내용"],
  recipes: ["제품명","재료·배합","작업 방법"]
};
const officeReports = {
  dailyFreight: ["일자",o=>[o.date]],
  marketSales: ["판매처",o=>[o.channel]],
  skuSales: ["SKU·상품명",o=>[officeProductLabel(o)]],
  marketSkuSales: ["판매처 · SKU·상품명",o=>[o.channel,officeProductLabel(o)]]
};
const openOfficePages = new Set();
let workspaceLayout = "";
let compactSidebar = false;
try {compactSidebar=sessionStorage.getItem("office-sidebar")==="hidden";} catch {}

function renderOfficeMenu(current) {
  document.querySelector(".shell").classList.toggle("compact-sidebar",compactSidebar);
  openOfficePages.add(current);
  const workflowGroups=taskGroups.map(([label,ids,status])=>[label,[...ids,status].map(id=>[id,tasks[id][0]])]);
  const link = ([id,name])=>id.startsWith("?")
    ? btn(esc(name),id==="?order"?"order":"office-"+id.slice(1))
    : '<a href="#'+id+'"'+(id===current?' aria-current="page" class="active"':'')+'>'+esc(name)+'</a>';
  const nested = (label,rows)=>'<details class="office-submenu"><summary'+(rows.some(([id])=>id===current)?' class="active"':'')+'>'+esc(label)+'</summary><div class="office-submenu-items">'+rows.map(link).join("")+'</div></details>';
  const onlineGroups=[...workflowGroups,...officeGroups.filter(([label])=>["배송업무","송장목록","C/S업무"].includes(label))];
  const online = '<details><summary'+(onlineGroups.some(([,rows])=>rows.some(([id])=>id===current))?' class="active"':'')+'>온라인관리</summary><div class="office-dropdown">'+onlineGroups.map(([label,rows])=>nested(label,rows)).join("")+'</div></details>';
  const groups = officeGroups.filter(([label])=>!["배송업무","송장목록","C/S업무","통계"].includes(label)).map(([label, rows]) => {
    if(business==="2"&&["스케줄관리","상품관리"].includes(label)&&rows.length===1)return [label,link([rows[0][0],label])];
    const entries = label==="창" ? [...rows,...[...openOfficePages].map(id=>[id,officeLabels[id]||tabs[id]?.[0]||tasks[id]?.[0]])] : rows;
    return [label,'<details><summary'+(entries.some(([id])=>id===current)||(label==="마켓관리자"&&business!=="2"&&settingsRows.some(([id])=>id===current))?' class="active"':'')+'>'+label+'</summary><div class="office-dropdown">'+
      entries.map(link).join("")+(label==="마켓관리자"&&business!=="2"?nested("설정",settingsRows):"")+'</div></details>'];
  });
  const primaryLinks=["salesManagement"].map(id=>[id,tabs[id][0]]);
  const sales=primaryLinks.map(([id,label])=>[label,
    '<a href="#'+id+'"'+(id===current?' aria-current="page" class="active"':'')+'>'+esc(label)+'</a>']);
  let items=[...sales,["온라인관리",online],[tabs.production[0],link(["production",tabs.production[0]])],...groups];
  if(business==="2"){
    // 지비 상단 메뉴 순서
    const order=["매출 관리","매입관리","생산관리","스케줄관리","상품관리","온라인관리","마켓관리자"];
    const rank=label=>{const i=order.indexOf(label);return i<0?order.length:i;};
    items=items.map((item,i)=>[item,i]).sort((a,b)=>rank(a[0][0])-rank(b[0][0])||a[1]-b[1]).map(([item])=>item);
    items=items.filter(([label])=>label!=="스케줄관리");// 블라인드: 메뉴에서만 숨기고 화면·데이터는 그대로 둡니다.
    // 설정은 마켓관리자 안이 아니라 상단 메뉴 마켓관리자 옆으로 둡니다.
    items.push(["설정",'<details><summary'+(settingsRows.some(([id])=>id===current)?' class="active"':'')+'>설정</summary><div class="office-dropdown">'+settingsRows.map(link).join("")+'</div></details>']);
  }
  $("nav").innerHTML=items.map(([,html])=>html).join("");
}
function officeRows(type) {
  return (store.officeRecords||[]).filter(row=>row.type===type);
}
function officeTable(labels, rows) {
  return '<div class="table-wrap"><table><thead><tr>'+th(labels)+'</tr></thead><tbody>'+
    (rows.length?rows.map(cells=>'<tr>'+cells.map((cell,index)=>'<td'+(labels[index]?.startsWith("!")?' class="money"':'')+'>'+cell+'</td>').join("")+'</tr>').join("")
      : '<tr><td class="empty" colspan="'+labels.length+'">표시할 내역이 없습니다.</td></tr>')+'</tbody></table></div>';
}
function officePanel(title, body, actions="") {
  return '<section class="panel">'+panelHead(title,actions)+body+'</section>';
}
function officeLink(id,label) {
  return '<a class="button" href="#'+id+'">'+esc(label)+'</a>';
}
function officeHeading(title, actions="") {
  return '<div class="hero"><h1>'+title+'</h1><div class="buttons">'+actions+'</div></div>';
}
function officeOrderRows(id, query="") {
  const q=query.trim().toLowerCase();
  return sorted(periodOrders(id).filter(officeOrderViews[id]).filter(o=>[o.number,o.line,o.tracking,o.channel,o.name,o.sku].some(value=>String(value||"").toLowerCase().includes(q))));
}
function officeOrderView(id) {
  const title=id==="returned"?"반품관리 · 반품송장 목록":officeLabels[id];
  const stockWork=id==="deduct"||id==="restore";
  if(stockWork&&ledgerActive())return officeHeading(officeLabels[id],officeLink("stockHistory","재고내역"))+officePanel(officeLabels[id],'<p class="muted">재고 원장 사용 중 · 출고된 주문은 자동으로 차감되고, 반품은 취소주문체크의 회수 확인(양품)으로 돌아옵니다. 수량을 고칠 때는 재고내역의 “재고 조정”을 쓰세요.</p>');
  const actions=stockWork?btn("선택 주문 "+title,"office-stock",true):id==="returned"?officeLink("orders","통합 주문"):"";
  return officeHeading(title,actions)+rangeControl(id)+officePanel(title,
    '<div class="filters"><input type="search" id="office-order-query" aria-label="주문·송장 검색" placeholder="주문번호, 송장번호 또는 상품"></div>'+
    '<div id="office-order-results">'+orderTable(officeOrderRows(id),true)+'</div>',stockWork?selectionActions():"");
}
function officeRecordsView(type) {
  const labels=officeRecordFields[type];
  const title=officeLabels[type]||tabs[type][0];
  const recipe=type==="recipes";
  const cells=value=>recipe?'<div class="recipe-text">'+esc(value)+'</div>':esc(value);
  const rows=officeRows(type).map(row=>[
    esc(row.name),cells(row.detail),cells(row.note),
    '<button class="short" data-action="office-edit" data-type="'+type+'" data-id="'+esc(row.id)+'">수정</button> '+
    '<button class="short danger" data-action="office-remove" data-type="'+type+'" data-id="'+esc(row.id)+'">삭제</button>'
  ]);
  const actions='<button type="button" class="primary" data-action="office-edit" data-type="'+type+'">'+(recipe?"레시피 등록":"등록")+'</button>'+
    (type==="matches"?btn("미매칭 주문에 규칙 적용","office-apply-matches"):"")+(recipe?btn("엑셀 가져오기","recipe-import"):"");
  return officeHeading(title,actions)+officePanel(title,officeTable([...labels,"작업"],rows));
}
// 제품 레시피: 엑셀(제품 레시피 화면의 엑셀 다운로드)과 같은 항목으로 등록·표시·내보내기를 합니다.
const recipeColumns=["제품명","재료·배합","원재료 차감 기준 단위","원재료 차감 기준 (g)","자동 기준 포장 규격","자동 기준 1턴 원재료 필요량 (g)","수동 기준 포장 규격","수동 기준 1턴 원재료 필요량 (g)"];
const recipeMaterialText=materials=>(materials||[]).map(item=>item.name+" "+item.grams+" g").join("\n");
function recipeBlendText(materials){
  const total=materials.reduce((sum,item)=>sum+item.grams,0);
  return materials.map(item=>item.name+" "+item.grams+"g ("+Number((item.grams/total*100).toFixed(1))+"%)").join("\n");
}
// "찹쌀땅콩 100 g" 또는 "찹쌀땅콩 | 100" 형식의 줄을 원재료 목록으로 바꿉니다. 형식이 틀린 줄이 있으면 그 줄을 돌려줍니다.
function parseMaterialLines(text){
  const materials=[],seen=new Set();
  for(const line of String(text??"").split(/\r?\n/).map(item=>item.trim()).filter(Boolean)){
    const match=line.match(/^(.+?)\s*\|\s*(\d+(?:\.\d+)?)$/)||line.match(/^(.+?)\s+(\d+(?:\.\d+)?)\s*g$/i);
    const grams=match?Math.round(Number(match[2])*1000)/1000:NaN;
    const name=match?rawStockKey(match[1]):"";
    if(!name||name.length>120||!(grams>0)||grams>1000000||seen.has(name))return {materials,bad:line};
    seen.add(name);materials.push({name,grams});
  }
  return {materials,bad:null};
}
function addRecipeMaterial(detail,name,grams){
  name=String(name||'').trim();grams=Number(grams);
  if(!name)throw Error('원재료를 선택해 주세요.');
  if(!Number.isFinite(grams)||grams<=0||grams>1000000||Math.abs(grams*1000-Math.round(grams*1000))>1e-7)throw Error('중량은 0보다 크고 소수점 셋째 자리까지 입력해 주세요.');
  const lines=String(detail||'').split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
  const matches=lines.map(line=>line.match(/^(.+?)\s+(\d+(?:\.\d+)?)\s*g(?:\s*\([^\n]*\))?$/i));
  if(matches.some(match=>!match))throw Error('기존 재료·배합을 한 줄에 하나씩 ‘원재료명 100g’ 형식으로 정리해 주세요.');
  const parsed=parseMaterialLines(matches.map(match=>match[1]+' '+match[2]+' g').join('\n'));
  if(parsed.bad)throw Error('기존 재료·배합의 중량과 중복을 확인해 주세요: '+parsed.bad);
  if(parsed.materials.some(item=>item.name===rawStockKey(name)))throw Error('이미 추가된 원재료입니다.');
  if(parsed.materials.length>=20)throw Error('원재료는 최대 20가지까지 추가할 수 있습니다.');
  const result=[...lines,name+' '+grams+'g'].join('\n');
  if(result.length>2000)throw Error('재료·배합은 2000자 이내로 입력해 주세요.');
  return result;
}
function recipeMaterialEstimate(materials,rawMaterials){
  const prices=new Map(rawMaterials.map(item=>[rawStockKey(item.name),item.price]));
  const missing=materials.filter(item=>{const value=prices.get(rawStockKey(item.name));return value===undefined||value===null||value===''||!Number.isFinite(Number(value));});
  return {grams:materials.reduce((sum,item)=>sum+item.grams,0),cost:missing.length?null:materials.reduce((sum,item)=>sum+item.grams*Number(prices.get(rawStockKey(item.name)))/1000,0),missing:missing.map(item=>item.name)};
}
// 지비: 레시피 등록·수정을 원재료별 행(배합 g·1턴 팩·1턴 kg)으로 입력합니다. 수동 기준은 자동의 절반으로 계산하므로 입력하지 않습니다.
function editRecipeRows(id){
  const row=officeRows("recipes").find(item=>item.id===id);
  const key=value=>rawStockKey(value);
  const oldList=[];
  for(const line of String(row?.autoNeeds||"").split(/\r?\n/)){
    const match=line.trim().match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/);
    if(match)oldList.push({name:match[1],pack:Number(match[2]),kg:Number(match[3])});
  }
  const mats=row?.materials||[];
  const perPackOf=(name,old)=>{const cycle=(row?.cycleLines||[]).find(line=>key(line.name)===key(name));return cycle?.packKg||(old&&old.pack>0?old.kg/old.pack:0);};
  const initial=mats.map((material,index)=>{
    const old=oldList.find(item=>key(item.name)===key(material.name))||(oldList.length===mats.length?oldList[index]:null);
    return {name:material.name,g:material.grams,pack:old?.pack??"",kg:old?.kg??"",perPack:perPackOf(material.name,old),exp:material.expiry||""};
  });
  const names=activeBulkMaterials().map(item=>item.name);
  if(!row)initial.push({name:"",g:"",pack:"",kg:"",perPack:0});
  const num=(name,label,value)=>'<label>'+label+'<input name="'+name+'" type="number" min="0" max="1000000" step="0.001" inputmode="decimal" value="'+esc(String(value??""))+'"></label>';
  const matRow=item=>{
    const list=item.name&&!names.includes(item.name)?[item.name,...names]:names;
    // 소비기한은 비어 있으면 오늘 날짜가 기본으로 선택됩니다.
    const expValue=item.exp||day();
    return '<div class="wide rec-mat" data-per-pack="'+(item.perPack||0)+'"><div class="rec-name"><select name="m_name" aria-label="원재료"><option value="">원재료 선택</option>'+list.map(name=>'<option value="'+esc(name)+'"'+(name===item.name?" selected":"")+'>'+esc(name)+'</option>').join("")+'</select><button type="button" class="short danger" data-rec-del>삭제</button></div>'+
      '<p class="wide rec-sub">배합비율 <span class="rec-price" data-price-base></span></p>'+num("m_pct","구성 (%)",item.g>0?roundTo(item.g/(mats.reduce((sum,m)=>sum+m.grams,0)||500)*100,3):"")+num("m_g","배합 (g)",item.g)+'<p class="wide rec-sub">실제비율 <span class="rec-price" data-price-auto></span></p>'+num("m_pack","1턴 팩",item.pack)+num("m_kg","1턴 kg",item.kg)+'<label class="wide">소비기한<span class="exp-box"><span class="exp-text">'+(expValue?esc(expValue.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/,"$1. $2. $3.")):"날짜 선택")+'</span><input type="date" name="m_exp" value="'+esc(expValue)+'"></span></label></div>';
  };
  const packsPerTurn=Number((String(row?.autoPack||"").match(/1턴\s*약\s*([\d,.]+)\s*봉/)||[])[1]?.replaceAll?.(",","")||"");
  const form=formDialog(row?"레시피 수정":"레시피 등록",
    '<label class="wide">제품명<input name="name" maxlength="120" value="'+esc(row?.name||"")+'" required></label>'+
    '<div class="wide recipe-row"><label>1봉 기준 중량 (g)<input name="recipeBagGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal" value="'+(mats.reduce((sum,item)=>sum+item.grams,0)||500)+'"></label>'+
      '<label>실중량 (g)<input name="recipeActualGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal" placeholder="비우면 기준 중량" value="'+esc(row?.actualGrams??"")+'"></label></div>'+
    '<div class="wide recipe-row"><label>배합비율 (원)<input name="baseCostOverride" type="number" min="0" max="1000000000" step="1" inputmode="numeric" placeholder="비우면 자동 계산" value="'+esc(row?.baseCostOverride??"")+'"></label>'+
      '<label>실제비율 (원)<input name="actualCostOverride" type="number" min="0" max="1000000000" step="1" inputmode="numeric" placeholder="비우면 자동 계산" value="'+esc(row?.actualCostOverride??"")+'"></label></div>'+
    '<div class="wide" data-rec-list>'+initial.map(matRow).join("")+'</div>'+
    '<div class="wide"><button type="button" data-rec-add>원재료 추가</button></div>'+
    '<label class="wide rec-gone">1턴 생산 봉수 (봉)<input name="turnPacks" type="number" min="0" max="1000000" step="0.1" inputmode="decimal" value="'+esc(String(packsPerTurn||""))+'"></label>'+
    '<p class="wide rec-gone" data-rec-summary aria-live="polite"></p>'+
    '<details class="wide recipe-extra rec-gone"'+(row?.cycleLines?.length?" open":"")+'><summary>한 바퀴 기준 (선택)</summary><div class="fields">'+
      '<label>한 바퀴 기준 턴 수<input type="number" name="cycleTurns" min="1" max="20" step="1" inputmode="numeric" value="'+(row?.cycleTurns??4)+'"></label>'+
      '<label class="wide">한 바퀴 기준 원재료 (1턴 기준 팩 수·팩 무게·박스 입수)<textarea name="cycleLines" rows="5" maxlength="2000">'+esc(cycleLinesText(row?.cycleLines))+'</textarea><small class="muted">한 줄에 한 원재료, 예: 찹쌀땅콩 3팩 4kg 입수 4</small></label></div></details>',
    async values=>{
      const name=values.name.trim();
      if(!name)throw Error("제품명을 입력해 주세요.");
      if(officeRows("recipes").some(item=>item.id!==id&&item.name===name))throw Error("이미 등록되어 있습니다.");
      const rows=[...form.querySelectorAll(".rec-mat")].map(box=>({name:box.querySelector('[name="m_name"]').value,g:Number(box.querySelector('[name="m_g"]').value)||0,pack:Number(box.querySelector('[name="m_pack"]').value)||0,kg:Number(box.querySelector('[name="m_kg"]').value)||0,exp:box.querySelector('[name="m_exp"]').value}))
        .filter(item=>item.name||item.g||item.pack||item.kg);
      if(!rows.length)throw Error("원재료를 한 가지 이상 추가해 주세요.");
      if(rows.length>20)throw Error("원재료는 최대 20가지까지 입력할 수 있습니다.");
      const seen=new Set(),materials=[];
      for(const item of rows){
        if(!item.name)throw Error("원재료를 선택해 주세요.");
        if(!(item.g>0)||item.g>1000000||Math.abs(item.g*1000-Math.round(item.g*1000))>1e-7)throw Error(item.name+"의 배합(g)은 0보다 크고 소수점 셋째 자리까지 입력해 주세요.");
        const normalized=rawStockKey(item.name);
        if(seen.has(normalized))throw Error("원재료가 중복되었습니다: "+item.name);
        seen.add(normalized);if(item.exp&&!/^\d{4}-\d{2}-\d{2}$/.test(item.exp))throw Error(item.name+"의 소비기한 날짜 형식이 올바르지 않습니다.");materials.push({name:normalized,grams:Math.round(item.g*1000)/1000,...(item.exp?{expiry:item.exp}:{})});
      }
      const total=materials.reduce((sum,item)=>sum+item.grams,0);
      const detail=materials.map(item=>item.name+" "+roundTo(item.grams,3)+"g ("+roundTo(item.grams/total*100,1)+"%)").join("\n");
      const record={...(row||{}),id:row?.id||crypto.randomUUID(),type:"recipes",name,detail,note:row?.note||"",unit:row?.unit||"봉",materials};
      delete record.manualNeeds;delete record.manualPack;
      const needLines=[];let needTotal=0;
      for(const item of rows){
        if(!item.pack&&!item.kg)continue;
        if(!(item.pack>0)||!(item.kg>0))throw Error(item.name+"의 1턴 팩과 kg를 모두 입력해 주세요.");
        needLines.push(rawStockKey(item.name)+" "+roundTo(item.pack,4)+"팩 ("+roundTo(item.kg,4)+"kg)");needTotal+=item.kg;
      }
      if(needLines.length)record.autoNeeds=needLines.join("\n")+"\n합계 "+roundTo(needTotal,4)+"kg";else delete record.autoNeeds;
      const turnPacks=values.turnPacks===""?0:Number(values.turnPacks);
      if(turnPacks>0){
        const text=String(record.autoPack||"");
        record.autoPack=/1턴\s*약\s*[\d,.]+\s*봉/.test(text)?text.replace(/1턴\s*약\s*[\d,.]+\s*봉/,"1턴 약 "+roundTo(turnPacks,1).toFixed(1)+"봉"):(text?text+" ":"")+"(1턴 약 "+roundTo(turnPacks,1).toFixed(1)+"봉)";
      }
      const actual=values.recipeActualGrams===""?undefined:Number(values.recipeActualGrams);
      if(actual!==undefined&&!(actual>0&&actual<=1000000&&Math.abs(actual*1000-Math.round(actual*1000))<1e-7))throw Error("실중량은 0보다 크고 소수점 셋째 자리까지 입력해 주세요.");
      if(actual!==undefined)record.actualGrams=actual;else delete record.actualGrams;
      for(const key of ["baseCostOverride","actualCostOverride"]){
        const raw=values[key];
        if(raw===""||raw===undefined){delete record[key];continue;}
        const won1=Number(raw);
        if(!Number.isInteger(won1)||won1<0||won1>1e9)throw Error("원가는 0~1,000,000,000원 사이의 정수로 입력해 주세요.");
        if(won1>0)record[key]=won1;else delete record[key];
      }
      const cycle=parseCycleLines(values.cycleLines);
      if(cycle.bad)throw Error("한 바퀴 기준 원재료는 ‘원재료명 3팩 4kg 입수 4’ 형식으로 한 줄에 하나씩, 중복 없이 입력해 주세요: "+cycle.bad);
      if(cycle.lines.length){
        const turns=Number(values.cycleTurns);
        if(!Number.isInteger(turns)||turns<1||turns>20)throw Error("한 바퀴 기준 턴 수는 1~20 사이의 정수로 입력해 주세요.");
        record.cycleTurns=turns;record.cycleLines=cycle.lines;
      }else{delete record.cycleTurns;delete record.cycleLines;}
      await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(item=>item.id!==id),record]});
    });
  const list=form.querySelector("[data-rec-list]");
  const summary=()=>{
    const boxes=[...list.querySelectorAll(".rec-mat")];
    const parsed=boxes.map(box=>({name:box.querySelector('[name="m_name"]').value,grams:Number(box.querySelector('[name="m_g"]').value)||0,kg:Number(box.querySelector('[name="m_kg"]').value)||0})).filter(item=>item.name&&item.grams>0);
    const grams=parsed.reduce((sum,item)=>sum+item.grams,0),kg=parsed.reduce((sum,item)=>sum+item.kg,0);
    const base=Number(form.elements.recipeBagGrams.value),actual=Number(form.elements.recipeActualGrams.value);
    let text="배합 "+roundTo(grams,3)+"g"+(base>0?" · 구성 합계 "+roundTo(grams/base*100,2)+"%":"")+" · 1턴 합계 "+roundTo(kg,4)+"kg";
    if(parsed.length){
      const result=recipeMaterialEstimate(parsed.map(item=>({name:item.name,grams:item.grams})),activeBulkMaterials());
      text+=" · 1봉 원재료비 "+(result.cost===null?"원가 미등록: "+result.missing.join(", "):won(Math.round(result.cost))+" (부가세 제외)")+(actual>0&&result.cost!==null?" · 실중량 "+roundTo(actual,3)+"g 기준 "+won(Math.round(result.cost*actual/grams))+" (부가세 제외)":"");
    }
    // 1턴 팩·kg를 바꾸면 실제 1봉 원가가 바로 다시 계산됩니다(저장 전 미리보기).
    const lines=[...list.querySelectorAll(".rec-mat")].map(box=>({name:box.querySelector('[name="m_name"]').value,pack:Number(box.querySelector('[name="m_pack"]').value)||0,kg:Number(box.querySelector('[name="m_kg"]').value)||0})).filter(item=>item.name&&item.pack>0&&item.kg>0);
    const turnPacks=Number(form.elements.turnPacks.value)||0;
    const preview={materials:parsed.map(item=>({name:rawStockKey(item.name),grams:item.grams})),cycleLines:row?.cycleLines,autoNeeds:lines.map(item=>rawStockKey(item.name)+" "+item.pack+"팩 ("+item.kg+"kg)").join("\n"),autoPack:turnPacks>0?"1턴 약 "+turnPacks+"봉":""};
    // 원재료별 가격: 배합비(1봉 기준)와 자동 기준(1턴 기준) 옆에 바로 보여 줍니다.
    boxes.forEach((box,i)=>{
      const nm=box.querySelector('[name="m_name"]').value,g=Number(box.querySelector('[name="m_g"]').value)||0,kg=Number(box.querySelector('[name="m_kg"]').value)||0;
      const unit=nm?needUnitPrice(preview,rawStockKey(nm),i,lines.length):null;
      const baseEl=box.querySelector("[data-price-base]"),autoEl=box.querySelector("[data-price-auto]");
      if(!nm){baseEl.textContent="";autoEl.textContent="";return;}
      if(unit===null){baseEl.textContent=autoEl.textContent="(단가 미등록)";return;}
      baseEl.textContent=g>0?"("+won(Math.round(g*unit/1000))+")":"";
      autoEl.textContent=kg>0?(turnPacks>0?"("+won(Math.round(kg*unit/turnPacks))+")":""):"";
    });
    const baseAuto=recipeBaseCost(preview),actualAuto=recipeActualCost(preview);
    text+=" · 자동 배합비율 "+costText(baseAuto)+" · 자동 실제비율 "+costText(actualAuto);
    form.elements.baseCostOverride.placeholder=baseAuto&&baseAuto.cost!==null?"자동 "+won(baseAuto.cost):"비우면 자동 계산";
    form.elements.actualCostOverride.placeholder=actualAuto&&actualAuto.cost!==null?"자동 "+won(actualAuto.cost):"비우면 자동 계산";
    form.querySelector("[data-rec-summary]").textContent=text;
  };
  form.addEventListener("input",event=>{
    const box=event.target.closest(".rec-mat"),name=event.target.name||"";
    if(name==="m_exp"){const label=event.target.parentElement.querySelector(".exp-text"),v=event.target.value;label.textContent=v?v.replace(/^(\d{4})-0?(\d+)-0?(\d+)$/,"$1. $2. $3."):"날짜 선택";}
    // 구성(%)과 배합(g)은 1봉 기준 중량으로 서로 자동 계산합니다.
    const bagBase=Number(form.elements.recipeBagGrams.value);
    if(bagBase>0){
      if(name==="m_pct"&&event.target.value!=="")box.querySelector('[name="m_g"]').value=roundTo(bagBase*Number(event.target.value)/100,3);
      if(name==="m_g"&&event.target.value!=="")box.querySelector('[name="m_pct"]').value=roundTo(Number(event.target.value)/bagBase*100,3);
      if(name==="recipeBagGrams")for(const each of list.querySelectorAll(".rec-mat")){const pct=each.querySelector('[name="m_pct"]').value;if(pct!=="")each.querySelector('[name="m_g"]').value=roundTo(bagBase*Number(pct)/100,3);}
    }
    if(box){
      if(name==="m_name"){
        const cycle=(row?.cycleLines||[]).find(line=>key(line.name)===key(event.target.value));
        if(cycle)box.dataset.perPack=cycle.packKg;
      }
      const perPack=Number(box.dataset.perPack),value=Number(event.target.value);
      if(perPack>0&&event.target.value!==""){
        if(name==="m_pack")box.querySelector('[name="m_kg"]').value=roundTo(value*perPack,4);
        if(name==="m_kg")box.querySelector('[name="m_pack"]').value=roundTo(value/perPack,4);
      }
    }
    summary();
  });
  // 소비기한 칸을 누르면 달력이 바로 열립니다.
  
  form.addEventListener("click",event=>{
    if(event.target.closest("[data-rec-add]")){
      if(list.querySelectorAll(".rec-mat").length>=20)return;
      list.insertAdjacentHTML("beforeend",matRow({name:"",g:"",pack:"",kg:"",perPack:0}));summary();
    }
    const del=event.target.closest("[data-rec-del]");
    if(del){del.closest(".rec-mat").remove();summary();}
  });
  summary();
}
function editRecipe(id){
  if(business==="2")return editRecipeRows(id);
  const row=officeRows("recipes").find(item=>item.id===id);
  const area=(label,name,value,rows=4,help="")=>'<label class="wide">'+label+
    '<textarea name="'+name+'" rows="'+rows+'" maxlength="2000">'+esc(value||"")+'</textarea>'+(help?'<small class="muted">'+help+'</small>':"")+'</label>';
  const [nameLabel,blendLabel,unitLabel,gramLabel,autoPackLabel,autoNeedLabel,manualPackLabel,manualNeedLabel]=recipeColumns;
  const bagField='<label>1봉 기준 중량 (g)<input name="recipeBagGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal" value="'+((row?.materials||[]).reduce((sum,item)=>sum+item.grams,0)||500)+'"></label>';
  // 지비: 1봉 기준 중량을 제품명 바로 아래로 옮기고, 그 아래에 실중량(실제 포장 무게)을 입력받아 1봉 원재료비에 반영합니다.
  const actualField='<label>실중량 (g)<input name="recipeActualGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal" placeholder="비우면 기준 중량" value="'+esc(row?.actualGrams??"")+'"></label>';
  // 지비: 창을 짧게 — 중량 두 칸·배합 입력을 한 줄로 묶고, 자동·수동·한 바퀴 기준은 접어 둡니다(값이 있으면 펼침).
  const own=business==="2";
  const extraOpen=Boolean(row&&(row.autoNeeds||row.autoPack||row.manualNeeds||row.manualPack||row.cycleLines?.length));
  const extraFields=
    area(autoNeedLabel,"autoNeeds",row?.autoNeeds,4)+
    '<label class="wide">'+autoPackLabel+'<input name="autoPack" maxlength="200" value="'+esc(row?.autoPack||"")+'"></label>'+
    (own?"":area(manualNeedLabel,"manualNeeds",row?.manualNeeds,4)+
    '<label class="wide">'+manualPackLabel+'<input name="manualPack" maxlength="200" value="'+esc(row?.manualPack||"")+'"></label>')+
    '<label>한 바퀴 기준 턴 수<input type="number" name="cycleTurns" min="1" max="20" step="1" inputmode="numeric" value="'+(row?.cycleTurns??4)+'"></label>'+
    area("한 바퀴 기준 원재료 (1턴 기준 팩 수·팩 무게·박스 입수)","cycleLines",cycleLinesText(row?.cycleLines),6,"한 줄에 한 원재료, 예: 찹쌀땅콩 3팩 4kg 입수 4. 한 바퀴 필요량은 1턴 팩 수 × 턴 수로 계산해 박스 수와 kg로 보여 줍니다.");
  const form=formDialog(row?"레시피 수정":"레시피 등록",
    '<label class="wide">'+nameLabel+'<input name="name" maxlength="120" value="'+esc(row?.name||"")+'" required></label>'+
    (own?'<div class="wide recipe-row">'+bagField+actualField+'</div>':"")+
    '<label class="wide">원재료 목록<select name="recipeMaterial" '+(own?'':'size="6" ')+'aria-label="원재료 목록"'+(own?'':' style="height:auto;min-height:10rem"')+'><option value="" selected disabled>원재료를 선택하세요</option>'+activeBulkMaterials().map(item=>'<option value="'+esc(item.name)+'">'+esc(item.name)+'</option>').join('')+'</select>'+(activeBulkMaterials().length?'':'<small class="muted">등록된 벌크 원재료가 없습니다. 사입관리의 벌크 원재료 목록에서 먼저 등록해 주세요.</small>')+'</label>'+
    (own?"":bagField)+
    (own?'<div class="wide recipe-row recipe-row3"><label>배합비 (%)<input name="recipeMaterialPercent" type="number" min="0.001" max="100" step="0.001" inputmode="decimal"></label>'+
      '<label>중량 (g)<input name="recipeMaterialGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal"></label>'+
      '<button type="button" data-recipe-add-material>추가</button></div>':
    '<label>배합비 (%)<input name="recipeMaterialPercent" type="number" min="0.001" max="100" step="0.001" inputmode="decimal"></label>'+
    '<label>중량 (g)<input name="recipeMaterialGrams" type="number" min="0.001" max="1000000" step="0.001" inputmode="decimal"></label>'+
    '<div class="wide"><button type="button" data-recipe-add-material>원재료 추가</button></div>')+
    area(blendLabel,"detail",row?.detail,own?4:5,own?"한 줄에 한 원재료, 예: 찹쌀땅콩 100g (20%)":"한 줄에 한 원재료, 예: 찹쌀땅콩 100g (20%). 원재료명과 g 중량은 생산 시 원재료 재고 차감에도 쓰이니 사입 품목명과 같게 적어 주세요.")+
    '<p class="wide" data-recipe-estimate aria-live="polite"></p>'+
    (own?'<details class="wide recipe-extra"'+(extraOpen?' open':'')+'><summary>자동·한 바퀴 기준 (선택) · 수동은 자동의 절반으로 자동 계산</summary><div class="fields">'+extraFields+'</div></details>':extraFields),
    async values=>{
      const name=values.name.trim();
      if(!name)throw Error("제품명을 입력해 주세요.");
      let detail=values.detail.trim();
      if(!detail)throw Error("재료·배합을 입력해 주세요.");
      // 재료·배합의 ‘원재료명 100g (20%)’ 줄에서 원재료 차감 기준(원재료명·g)을 만듭니다. 읽을 수 없는 줄이 있으면 기존 값을 유지합니다.
      const blend=detail.split(/\r?\n/).map(line=>line.trim()).filter(Boolean).map(line=>line.match(/^(.+?)\s*(\d+(?:\.\d+)?)\s*g\b/i));
      let parsed={materials:row?.materials||[],bad:null};
      if(blend.length&&blend.every(Boolean)){
        parsed=parseMaterialLines(blend.map(match=>match[1]+" "+match[2]+" g").join("\n"));
        if(parsed.bad)throw Error("재료·배합은 ‘원재료명 100g’ 형식으로 한 줄에 하나씩, 중복 없이 입력해 주세요: "+parsed.bad);
        if(parsed.materials.length>20)throw Error("원재료는 최대 20가지까지 입력할 수 있습니다.");
      }
      if(form.dataset.recipePercentUsed==='1'){
        const base=Number(values.recipeBagGrams),total=parsed.materials.reduce((sum,item)=>sum+item.grams,0);
        if(!blend.every(Boolean)||!(base>0)||Math.abs(total-base)>0.001)throw Error('배합비 합계가 100%가 되도록 원재료 중량을 확인해 주세요.');
      }
      if(officeRows("recipes").some(item=>item.id!==id&&item.name===name))throw Error("이미 등록되어 있습니다.");
      const record={id:row?.id||crypto.randomUUID(),type:"recipes",name,detail,note:row?.note||""};
      if(parsed.materials.length){record.unit=row?.unit||"봉";record.materials=parsed.materials;}
      for(const key of ["autoPack","autoNeeds","manualPack","manualNeeds"]){const value=(values[key]??"").trim();if(value)record[key]=value;}
      if(business==="2"){
        const actual=values.recipeActualGrams===""?undefined:Number(values.recipeActualGrams);
        if(actual!==undefined&&!(actual>0&&actual<=1000000&&Math.abs(actual*1000-Math.round(actual*1000))<1e-7))throw Error("실중량은 0보다 크고 소수점 셋째 자리까지 입력해 주세요.");
        if(actual!==undefined)record.actualGrams=actual;
      }else if(row?.actualGrams!==undefined)record.actualGrams=row.actualGrams;
      const cycle=parseCycleLines(values.cycleLines);
      if(cycle.bad)throw Error("한 바퀴 기준 원재료는 ‘원재료명 3팩 4kg 입수 4’ 형식으로 한 줄에 하나씩, 중복 없이 입력해 주세요: "+cycle.bad);
      if(cycle.lines.length){
        const turns=Number(values.cycleTurns);
        if(!Number.isInteger(turns)||turns<1||turns>20)throw Error("한 바퀴 기준 턴 수는 1~20 사이의 정수로 입력해 주세요.");
        record.cycleTurns=turns;record.cycleLines=cycle.lines;
      }
      await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(item=>item.id!==id),record]});
    });
  function estimate(){
    const output=form.querySelector('[data-recipe-estimate]'),lines=form.elements.detail.value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
    if(!lines.length){output.textContent='배합비 합계 0% · 1봉 원재료비 —';return;}
    const matches=lines.map(line=>line.match(/^(.+?)\s+(\d+(?:\.\d+)?)\s*g(?:\s*\([^\n]*\))?$/i));
    if(matches.some(match=>!match)){output.textContent='재료·배합의 중량을 확인해 주세요.';return;}
    const parsed=parseMaterialLines(matches.map(match=>match[1]+' '+match[2]+' g').join('\n'));
    if(parsed.bad){output.textContent='재료·배합의 중량과 중복을 확인해 주세요.';return;}
    const result=recipeMaterialEstimate(parsed.materials,activeBulkMaterials()),base=Number(form.elements.recipeBagGrams.value);
    const actual=business==="2"?Number(form.elements.recipeActualGrams?.value):0;
    output.textContent='배합 '+roundTo(result.grams,3)+'g'+(base>0?' · 배합비 합계 '+roundTo(result.grams/base*100,2)+'%':'')+' · '+(base>0&&Math.abs(result.grams-base)<0.001?'1봉 원재료비 ':'현재 배합 원재료비 ')+(result.cost===null?'원가 미등록: '+result.missing.join(', '):won(Math.round(result.cost))+' (부가세 제외)')+
      (actual>0&&result.cost!==null&&result.grams>0?' · 실중량 '+roundTo(actual,3)+'g 기준 1봉 원재료비 '+won(Math.round(result.cost*actual/result.grams))+' (부가세 제외)':'');
  }
  form.addEventListener('input',event=>{
    const base=Number(form.elements.recipeBagGrams.value),percent=Number(form.elements.recipeMaterialPercent.value),grams=Number(form.elements.recipeMaterialGrams.value);
    if(event.target.name==='recipeMaterialPercent'||event.target.name==='recipeBagGrams'){
      if(base>0&&form.elements.recipeMaterialPercent.value!==''&&percent>0)form.elements.recipeMaterialGrams.value=roundTo(base*percent/100,3);
    }else if(event.target.name==='recipeMaterialGrams'&&base>0&&form.elements.recipeMaterialGrams.value!=='')form.elements.recipeMaterialPercent.value=roundTo(grams/base*100,3);
    estimate();
  });
  form.addEventListener('click',event=>{
    if(!event.target.closest('[data-recipe-add-material]'))return;
    const error=form.querySelector('.form-error');
    try{
      const chosen=form.elements.recipeMaterial.value;
      if(!activeBulkMaterials().some(item=>item.name===chosen))throw Error('등록된 원재료를 선택해 주세요.');
      const base=Number(form.elements.recipeBagGrams.value),percent=Number(form.elements.recipeMaterialPercent.value);
      if(!(base>0))throw Error('1봉 기준 중량을 입력해 주세요.');
      if(!(percent>0&&percent<=100))throw Error('배합비는 0보다 크고 100 이하로 입력해 주세요.');
      form.elements.detail.value=addRecipeMaterial(form.elements.detail.value,chosen,form.elements.recipeMaterialGrams.value);
      form.dataset.recipePercentUsed='1';
      form.elements.recipeMaterial.value='';form.elements.recipeMaterialGrams.value='';form.elements.recipeMaterialPercent.value='';error.textContent='';estimate();
    }catch(problem){error.textContent=problem.message;}
  });
  estimate();
}
// 지비: 자동 턴 원재료 수량을 원재료별로 따로 입력합니다(팩·kg). 저장하면 자동 기준 표와 원재료비가 이 값으로 계산됩니다.
function editAutoNeeds(id){
  const row=officeRows("recipes").find(item=>item.id===id);
  if(!row?.materials?.length)return notify("재료·배합을 먼저 등록해 주세요.");
  const oldList=[];
  for(const line of String(row.autoNeeds||"").split(/\r?\n/)){
    const match=line.trim().match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/);
    if(match)oldList.push({name:match[1],pack:Number(match[2]),kg:Number(match[3])});
  }
  const key=value=>rawStockKey(value);
  const items=row.materials.map((material,index)=>{
    const old=oldList.find(item=>key(item.name)===key(material.name))||(oldList.length===row.materials.length?oldList[index]:null);
    const cycle=(row.cycleLines||[]).find(line=>key(line.name)===key(material.name));
    const perPack=cycle?.packKg||(old&&old.pack>0?old.kg/old.pack:0);
    return {name:material.name,pack:old?.pack??"",kg:old?.kg??"",perPack};
  });
  const packs=Number((String(row.autoPack||"").match(/1턴\s*약\s*([\d,.]+)\s*봉/)||[])[1]?.replaceAll?.(",","")||"");
  const input=(name,value,label)=>'<label>'+label+'<input name="'+name+'" type="number" min="0" max="1000000" step="0.001" inputmode="decimal" value="'+esc(String(value))+'"></label>';
  const form=formDialog("자동 턴 원재료 수량 · "+esc(row.name),
    '<p class="wide muted">1턴에 쓰는 원재료별 수량을 직접 입력합니다. 팩을 넣으면 kg가, kg를 넣으면 팩이 자동으로 계산됩니다(팩 무게를 아는 원재료만).</p>'+
    items.map((item,index)=>'<div class="wide recipe-row" data-per-pack="'+item.perPack+'">'+input("pack"+index,item.pack,esc(item.name)+" · 팩")+input("kg"+index,item.kg,"kg")+'</div>').join("")+
    input("turnPacks",packs||"","1턴 생산 봉수 (봉)")+
    '<p class="wide" data-need-total aria-live="polite"></p>',
    async values=>{
      const lines=[];let total=0;
      items.forEach((item,index)=>{
        const pack=values["pack"+index]===""?0:Number(values["pack"+index]),kg=values["kg"+index]===""?0:Number(values["kg"+index]);
        if(!pack&&!kg)return;
        if(!(pack>0)||!(kg>0))throw Error(item.name+"의 팩과 kg를 모두 입력해 주세요.");
        lines.push(item.name+" "+roundTo(pack,4)+"팩 ("+roundTo(kg,4)+"kg)");total+=kg;
      });
      if(!lines.length)throw Error("원재료 수량을 한 가지 이상 입력해 주세요.");
      const record={...row,autoNeeds:lines.join("\n")+"\n합계 "+roundTo(total,4)+"kg"};
      if(record.autoNeeds.length>2000)throw Error("수량 내용이 너무 깁니다.");
      const turnPacks=values.turnPacks===""?0:Number(values.turnPacks);
      if(turnPacks>0){
        const text=String(row.autoPack||"");
        record.autoPack=/1턴\s*약\s*[\d,.]+\s*봉/.test(text)?text.replace(/1턴\s*약\s*[\d,.]+\s*봉/,"1턴 약 "+roundTo(turnPacks,1).toFixed(1)+"봉"):(text?text+" ":"")+"(1턴 약 "+roundTo(turnPacks,1).toFixed(1)+"봉)";
      }
      await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(item=>item.id!==id),record]});
    });
  const totalText=()=>{
    let sum=0;items.forEach((_,index)=>{sum+=Number(form.elements["kg"+index].value)||0;});
    form.querySelector("[data-need-total]").textContent="합계 "+roundTo(sum,4)+"kg";
  };
  form.addEventListener("input",event=>{
    const name=event.target.name||"",rowBox=event.target.closest("[data-per-pack]");
    if(rowBox){
      const perPack=Number(rowBox.dataset.perPack),index=name.replace(/\D/g,""),value=Number(event.target.value);
      if(perPack>0&&event.target.value!==""){
        if(name.startsWith("pack"))form.elements["kg"+index].value=roundTo(value*perPack,4);
        else form.elements["pack"+index].value=roundTo(value/perPack,4);
      }
    }
    totalText();
  });
  totalText();
}
function exportRecipes(){
  const rows=officeRows("recipes");
  if(!rows.length)return notify("내려받을 레시피가 없습니다.");
  download("제품레시피_"+day()+".xlsx",[recipeColumns,...rows.map(row=>[row.name,row.detail,row.unit||"",recipeMaterialText(row.materials),row.autoPack||"",row.autoNeeds||"",row.manualPack||"",row.manualNeeds||""])]);
}
const cycleLinesText=lines=>(lines||[]).map(line=>line.name+" "+line.packs+"팩 "+line.packKg+"kg 입수 "+line.perBox).join("\n");
function parseCycleLines(text){
  const lines=[],seen=new Set();
  for(const line of String(text??"").split(/\r?\n/).map(item=>item.trim()).filter(Boolean)){
    const match=line.match(/^(.+?)\s+(\d+(?:\.\d+)?)\s*팩\s+(\d+(?:\.\d+)?)\s*kg\s+입수\s*(\d+(?:\.\d+)?)$/i);
    const name=match?match[1].trim():"",packs=match?Number(match[2]):0,packKg=match?Number(match[3]):0,perBox=match?Number(match[4]):0;
    if(!name||name.length>120||!(packs>0)||!(packKg>0)||!(perBox>0)||seen.has(name))return {lines,bad:line};
    seen.add(name);lines.push({name,packs,packKg,perBox});
  }
  if(lines.length>20)return {lines,bad:"원재료는 최대 20가지입니다."};
  return {lines,bad:null};
}
const lapCounts=new Map();
const turnCounts=new Map();
function miniTable(heads,rows,foot){
  const num=index=>index>0?' class="num"':"";
  return '<table class="mini"><thead><tr>'+heads.map((head,index)=>'<th'+num(index)+'>'+head+'</th>').join("")+'</tr></thead><tbody>'+
    rows.map(cells=>'<tr>'+cells.map((cell,index)=>'<td'+num(index)+'>'+cell+'</td>').join("")+'</tr>').join("")+'</tbody>'+
    (foot?'<tfoot><tr>'+foot.map((cell,index)=>'<td'+num(index)+'>'+cell+'</td>').join("")+'</tr></tfoot>':"")+'</table>';
}
const emptyBlock='<p class="muted">입력된 내용이 없습니다.</p>';
// 지비: 왼쪽 배합 표의 봉수 = 1턴 원재료 합계(kg) × 턴 수 ÷ 배합 합계(예: 500g) 기준 1봉 중량.
function blendPackText(row,turns,gramsOverride){
  const grams=gramsOverride>0?gramsOverride:(row.materials||[]).reduce((sum,item)=>sum+item.grams,0);
  const lines=String(row.autoNeeds||"").split(/\r?\n/).map(line=>line.trim());
  const totalLine=lines.map(line=>line.match(/^합계\s+(\d+(?:\.\d+)?)kg$/)).find(Boolean);
  const kg=totalLine?Number(totalLine[1]):lines.reduce((sum,line)=>sum+Number((line.match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/)||[])[3]||0),0);
  return grams>0&&kg>0?(kg*turns*1000/grams).toFixed(1)+"봉":"—";
}
function blendTable(row){
  const items=row.materials||[];
  if(!items.length)return row.detail?'<div class="recipe-text">'+esc(row.detail)+'</div>':emptyBlock;
  const total=items.reduce((sum,item)=>sum+item.grams,0);
  return miniTable(["원재료","중량","비율"],items.map(item=>[esc(item.name),roundTo(item.grams)+"g",roundTo(item.grams/total*100,1)+"%"]),[business==="2"&&row.autoNeeds?'<span data-blend-pack>합계 : '+blendPackFor(row,recipeView(row).kind,recipeView(row).count)+'</span>':"합계",roundTo(total)+"g","100%"]);
}
// 지비: 기본 원가(판매상품 기본 레시피)와 실제 원가(자동 턴수 = 실제 생산 레시피)를 따로 계산합니다. 직접 입력한 값이 있으면 그 값을 씁니다. 모두 부가세 제외, 원 단위.
function recipeBaseCost(row){
  if(!row)return null;
  if(row.baseCostOverride>0)return {cost:row.baseCostOverride,source:"직접 입력"};
  if(!(row.materials||[]).length)return null;
  const result=recipeMaterialEstimate(row.materials,activeBulkMaterials());
  return result.cost===null?{cost:null,missing:result.missing}:{cost:Math.round(result.cost),source:"자동 계산"};
}
function recipeActualCost(row){
  if(!row)return null;
  if(row.actualCostOverride>0)return {cost:row.actualCostOverride,source:"직접 입력"};
  const lines=String(row.autoNeeds||"").split(/\r?\n/).map(line=>line.trim().match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/)).filter(Boolean);
  // 실제중량(g)이 있으면 1턴 원재료 kg 합계 ÷ 실제중량으로 1턴 봉수를 계산하고, 없으면 저장된 "1턴 약 N봉"을 씁니다.
  const kgTotal=lines.reduce((sum,match)=>sum+Number(match[3]),0);
  const packs=row.actualGrams>0?kgTotal*1000/row.actualGrams:Number((String(row.autoPack||"").match(/1턴\s*약\s*([\d,.]+)\s*봉/)||[])[1]?.replaceAll?.(",","")||0);
  if(!lines.length||!(packs>0))return null;
  let sum=0;
  for(const [index,match] of lines.entries()){
    const unit=needUnitPrice(row,match[1],index,lines.length);
    if(unit===null)return {cost:null,missing:[match[1]]};
    sum+=Number(match[3])*unit;
  }
  return {cost:Math.round(sum/packs),source:"자동 계산"};
}
const costText=result=>!result?"—":result.cost===null?"원가 미등록":won(result.cost);
// 상품에 연결된 레시피의 1개당 기본·실제 원가(상품 1개 = 레시피 recipeBags봉). 연결이 없으면 null.
function productRecipeCosts(product){
  const recipe=product?.recipeId?officeRows("recipes").find(item=>item.id===product.recipeId):null;
  if(!recipe)return null;
  const bags=Number(product.recipeBags)>0?Number(product.recipeBags):1;
  const scale=result=>result&&result.cost!==null?Math.round(result.cost*bags):null;
  return {recipe,bags,base:scale(recipeBaseCost(recipe)),actual:scale(recipeActualCost(recipe))};
}
// 지비: 자동·수동 기준 표에 원재료비(원재료별 kg × 도매가)와 합계 금액을 함께 보여 줍니다. 이름이 조금 다른 원재료는 비슷한 이름 또는 한 바퀴 기준의 같은 순서로 찾습니다.
function needUnitPrice(row,name,index,count){
  const mats=activeBulkMaterials().filter(item=>Number.isFinite(Number(item.price))&&item.price!==""&&item.price!==null);
  const key=value=>rawStockKey(value);
  const find=value=>{
    const exact=mats.find(item=>key(item.name)===key(value));
    if(exact)return exact;
    const near=mats.filter(item=>key(item.name).startsWith(key(value))||key(value).startsWith(key(item.name)));
    return near.length===1?near[0]:null;
  };
  const found=find(name)||(row.cycleLines?.length===count&&row.cycleLines[index]?find(row.cycleLines[index].name):null);
  return found?Number(found.price):null;
}
function needsTable(text,turns=1,row=null,kind=""){
  const lines=String(text||"").split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
  const rows=[],extra=[];let total="";
  const withCost=business==="2"&&row;
  const count=lines.filter(line=>/\s\d+(?:\.\d+)?팩\s*\(/.test(line)).length;
  let costSum=0,costMissing=false,packSum=0;
  for(const line of lines){
    let match=line.match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/);
    if(match){
      const cells=[esc(match[1]),roundTo(Number(match[2])*turns,4)+"팩",roundTo(Number(match[3])*turns,4)+"kg"];
      if(withCost){
        // 지비: 좁은 화면에서 원재료비 열이 잘리지 않도록 팩·무게를 한 칸에 합칩니다.
        const unit=needUnitPrice(row,match[1],rows.length,count);
        let costCell="—";
        if(unit===null)costMissing=true;else{const cost=Number(match[3])*turns*unit;costSum+=cost;costCell=won(Math.round(cost));}
        packSum+=Number(match[2])*turns;rows.push([cells[0],cells[1],cells[2],costCell]);continue;
      }
      rows.push(cells);continue;
    }
    match=line.match(/^합계\s+(\d+(?:\.\d+)?)kg$/);
    if(match){total=roundTo(Number(match[1])*turns,4)+"kg";continue;}
    extra.push(line);
  }
  if(!rows.length)return text?'<div class="recipe-text">'+esc(text)+'</div>':emptyBlock;
  let foot=total?["합계","",total]:null;
  if(withCost){const pk=kind==="auto"&&row?.autoNeeds&&row.actualGrams>0?blendPackText(row,turns,row.actualGrams):(turnPackText(row?.[kind+"Pack"],turns).match(/약\s*([\d,.]+봉)/)||["",""])[1];foot=["합계"+(pk?" : "+esc(pk):""),roundTo(packSum,4)+"팩",total,costMissing?"원가 미등록 포함":won(Math.round(costSum))];}
  const packs=Number((String(row?.[kind+"Pack"]||"").match(/1턴\s*약\s*([\d,.]+)\s*봉/)||[])[1]?.replaceAll?.(",","")||0);
  const perPack=withCost&&!costMissing&&packs>0?'<p class="recipe-cost">'+(kind==="manual"?"수동":"자동")+' 기준 1봉 원재료비 '+won(Math.round(costSum/(packs*turns)))+' (부가세 제외)</p>':"";
  return miniTable(withCost?["원재료","팩","중량","원재료비"]:["원재료","팩","무게"],rows,foot)+(withCost?"":perPack)+(extra.length?'<div class="recipe-text muted">'+esc(extra.join("\n"))+'</div>':"");
}
function turnPackText(text,turns){
  return String(text||"").replace(/1턴\s*약\s*([\d,.]+)\s*봉/g,(_,amount)=>turns+"턴 약 "+(Number(amount.replaceAll(",",""))*turns).toFixed(1)+"봉");
}
// 지비: 수동 기준은 자동 기준의 절반이라 따로 입력하지 않고 자동 기준에서 계산해 보여 줍니다.
const recipeKind=new Map();
function halfNeedsText(text){
  return String(text||"").split(/\r?\n/).map(line=>{
    line=line.trim();
    let match=line.match(/^(.+?)\s+(\d+(?:\.\d+)?)팩\s*\((\d+(?:\.\d+)?)kg\)$/);
    if(match)return match[1]+" "+roundTo(Number(match[2])/2,4)+"팩 ("+roundTo(Number(match[3])/2,4)+"kg)";
    match=line.match(/^합계\s+(\d+(?:\.\d+)?)kg$/);
    if(match)return "합계 "+roundTo(Number(match[1])/2,4)+"kg";
    return line;
  }).join("\n");
}
function derivedRecipe(row){
  if(business!=="2"||!row?.autoNeeds)return row;
  return {...row,manualNeeds:halfNeedsText(row.autoNeeds),manualPack:String(row.autoPack||"").replace(/1턴\s*약\s*([\d,.]+)\s*봉/,(_,amount)=>"1턴 약 "+(Number(amount.replaceAll(",",""))/2).toFixed(1)+"봉")};
}
// 지비: 상품명 옆의 턴수/바퀴수 선택과 숫자. 배합비율·실제비율 두 표가 함께 따라갑니다.
function recipeView(row){
  let kind=recipeKind.get(row.id)||"auto";
  if(kind==="cycle"&&!row.cycleLines?.length)kind="auto";
  const count=kind==="cycle"?(lapCounts.get(row.id)||1):(turnCounts.get(row.id+":"+kind)||1);
  return {kind,count};
}
function blendPackFor(row,kind,count){
  const grams=(row.materials||[]).reduce((sum,item)=>sum+item.grams,0);
  if(kind==="cycle"){
    const turns=row.cycleTurns||4,kg=(row.cycleLines||[]).reduce((sum,line)=>sum+line.packs*turns*count*line.packKg,0);
    return grams>0&&kg>0?(kg*1000/grams).toFixed(1)+"봉":"—";
  }
  if(kind==="manual"){
    const d=derivedRecipe(row);
    return (turnPackText(d.manualPack,count).match(/약\s*([\d,.]+봉)/)||["","—"])[1];
  }
  return blendPackText(row,count);
}
function recipeTurnControl(row){
  const {kind,count}=recipeView(row),hasCycle=Boolean(row.cycleLines?.length);
  const select='<select name="recipe-turn-kind" data-id="'+esc(row.id)+'" aria-label="'+esc(row.name)+' 보기 기준"><option value="auto"'+(kind==="auto"?" selected":"")+'>자동 턴수</option><option value="manual"'+(kind==="manual"?" selected":"")+'>수동 턴수</option>'+(hasCycle?'<option value="cycle"'+(kind==="cycle"?" selected":"")+'>바퀴수</option>':'')+'</select>';
  const input=kind==="cycle"
    ?'<input type="number" name="lap-count" data-id="'+esc(row.id)+'" min="1" max="999" step="1" inputmode="numeric" value="'+count+'" aria-label="'+esc(row.name)+' 바퀴 수">'
    :'<input type="number" name="recipe-turn-count" data-kind="'+kind+'" data-id="'+esc(row.id)+'" min="1" max="999" step="1" inputmode="numeric" value="'+count+'" aria-label="'+esc(row.name+' 턴 수')+'">';
  return '<div class="recipe-turn-control">'+select+'<label class="lap-input">'+input+'</label></div>';
}
function turnBlock(row,kind,label){
  row=derivedRecipe(row);
  const own=business==="2";
  // 지비: 제목을 선택 상자로 만들어 자동 턴수·수동 턴수를 고릅니다(수동은 자동의 절반으로 계산).
  const pick=own&&row.autoNeeds;
  const hasCycle=Boolean(row.cycleLines?.length);
  if(pick){kind=recipeKind.get(row.id)||"auto";if(kind==="cycle"&&!hasCycle)kind="auto";label=kind==="manual"?"수동 기준":"자동 기준";}
  const turns=turnCounts.get(row.id+":"+kind)||1;
  const heading=pick?'<select name="recipe-turn-kind" data-id="'+esc(row.id)+'" aria-label="'+esc(row.name)+' 보기 기준"><option value="auto"'+(kind==="auto"?" selected":"")+'>자동 턴수</option><option value="manual"'+(kind==="manual"?" selected":"")+'>수동 턴수</option>'+(hasCycle?'<option value="cycle"'+(kind==="cycle"?" selected":"")+'>바퀴수</option>':'')+'</select>':'<h4>'+(own?label.replace(" 기준","")+" 턴수":label)+'</h4>';
  if(pick&&kind==="cycle"){
    const laps=lapCounts.get(row.id)||1;
    if(own)return '<section class="recipe-block recipe-turn-block">'+recipeCostCompare(row,"actual")+'<div data-lap-body>'+cycleTable(row,laps)+'</div></section>';
    return '<section class="recipe-block recipe-turn-block"><div class="lap-cell"><div class="recipe-block-heading">'+heading+'<label class="lap-input"><input type="number" name="lap-count" data-id="'+esc(row.id)+'" min="1" max="999" step="1" inputmode="numeric" value="'+laps+'" aria-label="'+esc(row.name)+' 바퀴 수"></label></div><div data-lap-body>'+cycleTable(row,laps)+'</div></div></section>';
  }
  if(pick)return '<section class="recipe-block recipe-turn-block">'+recipeCostCompare(row,"actual")+'<div data-turn-body>'+needsTable(row[kind+"Needs"],turns,row,kind)+'</div></section>';
  return '<section class="recipe-block recipe-turn-block"><div class="recipe-block-heading">'+heading+'<label class="lap-input">'+(own?"":"턴 수 ")+'<input type="number" name="recipe-turn-count" data-kind="'+kind+'" data-id="'+esc(row.id)+'" min="1" max="999" step="1" inputmode="numeric" value="'+turns+'" aria-label="'+esc(row.name+' '+label+' 턴 수')+'"></label><span class="muted" data-turn-pack>'+esc(turnPackText(row[kind+"Pack"],turns))+'</span></div>'+(own?recipeCostCompare(row,"actual"):"")+'<div data-turn-body>'+needsTable(row[kind+"Needs"],turns,row,kind)+'</div></section>';
}
function cycleTable(row,laps=1){
  const turns=row.cycleTurns||4,items=row.cycleLines.map(line=>{const packs=line.packs*turns*laps;return {name:line.name,packs,boxes:packs/line.perBox,kg:packs*line.packKg};});
  if(business==="2"){
    // 지비: 자동·수동 턴수와 같은 표(원재료·수량·원재료비)로 보여 줍니다.
    let cost=0,missing=false;
    const rows=items.map((item,i)=>{const unit=needUnitPrice(row,item.name,i,items.length);let cell="—";if(unit===null)missing=true;else{const c=item.kg*unit;cost+=c;cell=won(Math.round(c));}return [esc(item.name),roundTo(item.packs)+"팩",roundTo(item.kg)+"kg",cell];});
    const kgTotal=items.reduce((sum,item)=>sum+item.kg,0),grams=row.actualGrams>0?row.actualGrams:(row.materials||[]).reduce((sum,m)=>sum+m.grams,0);
    return miniTable(["원재료","팩","중량","원재료비"],rows,["합계"+(grams>0&&kgTotal>0?" : "+(kgTotal*1000/grams).toFixed(1)+"봉":""),roundTo(items.reduce((sum,item)=>sum+item.packs,0))+"팩",roundTo(kgTotal,4)+"kg",missing?"원가 미등록 포함":won(Math.round(cost))]);
  }
  return miniTable(["원재료","팩","박스","무게"],items.map(item=>[esc(item.name),roundTo(item.packs)+"팩",roundTo(item.boxes)+"박스",roundTo(item.kg)+"kg"]),
    ["합계","",roundTo(items.reduce((sum,item)=>sum+item.boxes,0))+"박스",roundTo(items.reduce((sum,item)=>sum+item.kg,0))+"kg"]);
}
function cycleBlock(row){
  if(!row.cycleLines?.length)return '<h4>한 바퀴 기준</h4>'+emptyBlock;
  const laps=lapCounts.get(row.id)||1;
  return '<div class="lap-cell"><div class="recipe-block-heading"><h4>'+(business==="2"?"바퀴수":"한 바퀴 기준")+'</h4><label class="lap-input">'+(business==="2"?"":"바퀴 수 ")+'<input type="number" name="lap-count" data-id="'+esc(row.id)+'" min="1" max="999" step="1" inputmode="numeric" value="'+laps+'" aria-label="'+esc(row.name)+' 바퀴 수"></label></div>'+
    '<div data-lap-body>'+cycleTable(row,laps)+'</div></div>';
}
// 지비: 혼합 원재료 중 가장 빠른 소비기한을 레시피 상품명 밑에 보여 줍니다.
function recipeExpiryLine(row){
  const dated=(row.materials||[]).filter(item=>/^\d{4}-\d{2}-\d{2}$/.test(item.expiry||"")).sort((a,b)=>a.expiry.localeCompare(b.expiry));
  if(!dated.length)return '<p class="recipe-expiry muted">소비기한 미입력</p>';
  const first=dated[0],left=Math.ceil((new Date(first.expiry+"T00:00:00")-new Date(new Date().toDateString()))/864e5);
  const note=left<0?" · 기한 지남":left<=30?" · "+left+"일 남음":"";
  return '<p class="recipe-expiry"><b>소비기한 '+esc(first.expiry)+'</b> <small>('+esc(first.name)+note+(dated.length<(row.materials||[]).length?" · 일부 원재료 미입력":"")+')</small></p>';
}
// 지비: 레시피 카드 맨 위에 기본 원가·실제 원가·차이를 나란히 보여 줍니다.
function recipeCostCompare(row,which="blend"){
  const base=recipeBaseCost(row),actual=recipeActualCost(row);
  const part=(label,result,field="")=>'<span><b>'+label+'</b>'+(label==="배합비율"||label==="실제비율"?'('+costText(result)+')':' '+costText(result))+(result?.source==="직접 입력"?' <small>(직접 입력)</small>':"")+field+'</span>';const blendTotal=roundTo((row.materials||[]).reduce((sum,item)=>sum+item.grams,0));const blendField=' <label class="cost-gram"><input type="number" aria-label="배합중량" name="recipe-blend-grams" data-id="'+esc(row.id)+'" min="1" max="1000000" step="any" inputmode="decimal" value="'+blendTotal+'">g</label>';const actualField=' <label class="cost-gram"><input type="number" aria-label="실제중량" name="recipe-actual-grams" data-id="'+esc(row.id)+'" min="1" max="1000000" step="any" inputmode="decimal" placeholder="'+blendTotal+'" value="'+esc(row.actualGrams??"")+'">g</label>';
  const gap=base&&actual&&base.cost!==null&&actual.cost!==null?actual.cost-base.cost:null;
  return which==="actual"?'<div class="recipe-actual">'+part("실제비율",actual,actualField)+'</div>':'<p class="recipe-compare">'+part("배합비율",base,blendField)+'</p>';
}
function recipeCard(row){
  const block=(title,body,sub="")=>'<section class="recipe-block">'+(title?'<div class="recipe-block-heading"><h4>'+title+'</h4>'+(sub?'<span class="muted">'+esc(sub)+'</span>':"")+'</div>':"")+body+'</section>';
  const total=(row.materials||[]).reduce((sum,item)=>sum+item.grams,0);
  const estimate=total?recipeMaterialEstimate(row.materials,activeBulkMaterials()):null;
  // 지비: "재료·배합" 제목과 표 아래 글씨를 없애고, 그 자리(제목)에 1봉 원재료비를 보여 줍니다.
  const ownBlend=business==="2"&&estimate?block("",recipeCostCompare(row,"blend")+blendTable(row)):null;
  return '<article class="recipe-card2"><header><h3>'+esc(row.name)+(total?' '+roundTo(total)+'g':"")+'</h3>'+(business==="2"&&row.autoNeeds?recipeTurnControl(row):"")+(business==="2"?recipeExpiryLine(row):"")+'<div class="buttons">'+
    '<button class="short" data-action="office-edit" data-type="recipes" data-id="'+esc(row.id)+'">수정</button> '+
    '<button class="short danger" data-action="office-remove" data-type="recipes" data-id="'+esc(row.id)+'">삭제</button></div></header>'+
    '<div class="recipe-blocks recipe-paired">'+
      '<div class="recipe-pair">'+(ownBlend??block("재료·배합",blendTable(row)+(estimate?'<p>1봉 원재료비 '+(estimate.cost===null?'원가 미등록: '+esc(estimate.missing.join(', ')):won(Math.round(estimate.cost))+' (부가세 제외)')+'</p>'+(business==="2"&&row.actualGrams>0&&estimate.cost!==null?'<p>실중량 '+roundTo(row.actualGrams,3)+'g 기준 1봉 원재료비 '+won(Math.round(estimate.cost*row.actualGrams/estimate.grams))+' (부가세 제외)</p>':''):'')))+(business==="2"&&row.autoNeeds?turnBlock(row,"auto","자동 기준"):turnBlock(row,"manual","수동 기준"))+'</div>'+
      (business==="2"&&row.autoNeeds?"":'<div class="recipe-pair">'+turnBlock(row,"auto","자동 기준")+'<section class="recipe-block">'+cycleBlock(row)+'</section></div>')+
    '</div></article>';
}
const roundTo=(value,digits=2)=>Math.round(value*10**digits)/10**digits;
function cycleRows(){
  return officeRows("recipes").filter(row=>row.cycleLines?.length).flatMap(row=>{
    const turns=row.cycleTurns||4;
    return row.cycleLines.map(line=>{
      const packs=line.packs*turns,boxes=packs/line.perBox;
      return {recipe:row.name,turns,name:line.name,turnPacks:line.packs,packs,perBox:line.perBox,packKg:line.packKg,boxes,kg:packs*line.packKg};
    });
  });
}
function cyclePanels(){
  const rows=cycleRows();
  if(!rows.length)return "";
  const detail=officeTable(["제품","원재료","1턴 팩","한 바퀴 팩","박스 입수","!박스 수량","!필요 kg","!필요 박스(올림)"],rows.map(row=>[
    esc(row.recipe)+' <small class="muted">'+row.turns+'턴 = 1바퀴</small>',esc(row.name),roundTo(row.turnPacks)+"팩",roundTo(row.packs)+"팩",row.perBox,roundTo(row.boxes),roundTo(row.kg)+"kg",Math.ceil(row.boxes-1e-9)]));
  const totals=new Map();
  for(const row of rows){const item=totals.get(row.name)||{boxes:0,kg:0};item.boxes+=row.boxes;item.kg+=row.kg;totals.set(row.name,item);}
  const list=officeTable(["원재료","!박스 수량 합계","!필요 kg 합계","!필요 박스(올림)"],[...totals].sort((a,b)=>b[1].kg-a[1].kg).map(([name,item])=>[
    esc(name),roundTo(item.boxes),roundTo(item.kg)+"kg",Math.ceil(item.boxes-1e-9)]));
  return officePanel("한 바퀴 기준 필요 수량 · 제품별",detail)+
    officePanel("원재료별 필요 수량 목록 · 전 제품 1바퀴씩",list,'<button type="button" data-action="print-page">인쇄</button>');
}
// 지비: 제품을 선택 상자로 골라 선택한 레시피 하나만 보여 줍니다(기본은 오리지날믹스넛).
let recipePick="";
function pickedRecipe(rows){
  return rows.find(item=>item.id===recipePick)||rows.find(item=>item.name.replace(/\s/g,"")==="오리지날믹스넛")||rows.find(item=>item.name.includes("오리지날"))||rows[0];
}
function recipesView(){
  const rows=officeRows("recipes");
  if(business==="2"&&rows.length){
    const chosen=pickedRecipe(rows);
    return officeHeading(officeLabels.recipes||"제품 레시피",
        '<button type="button" class="primary" data-action="office-edit" data-type="recipes">레시피 등록</button>'+(business==="2"?"":btn("엑셀 가져오기","recipe-import")+btn("엑셀 다운로드","recipe-export")))+
      officePanel("제품 레시피 · "+rows.length+"개",'<div class="recipe-cards2">'+recipeCard(chosen)+'</div>',
        '<select name="recipe-pick" aria-label="제품 선택">'+rows.map(item=>'<option value="'+esc(item.id)+'"'+(item.id===chosen.id?" selected":"")+'>'+esc(item.name)+'</option>').join("")+'</select>');
  }
  return officeHeading(officeLabels.recipes||"제품 레시피",
      '<button type="button" class="primary" data-action="office-edit" data-type="recipes">레시피 등록</button>'+(business==="2"?"":btn("엑셀 가져오기","recipe-import")+btn("엑셀 다운로드","recipe-export")))+
    officePanel("제품 레시피 · "+rows.length+"개",rows.length?'<div class="recipe-cards2">'+rows.map(recipeCard).join("")+'</div>':'<p class="empty">등록된 레시피가 없습니다.</p>');
}

function editOfficeRecord(type,id) {
  if(type==="recipes")return editRecipe(id);
  const row=officeRows(type).find(item=>item.id===id);
  const [nameLabel,detailLabel,noteLabel]=officeRecordFields[type];
  const recipe=type==="recipes";
  const recipeField=(label,name,value="")=>'<label class="wide">'+label+
    '<textarea name="'+name+'" rows="5" maxlength="2000" required>'+esc(value)+'</textarea></label>';
  const detail=recipe?recipeField(detailLabel,"detail",row?.detail)
    : type==="matches"?select(detailLabel,"detail",[["","상품 선택"],...store.products.map(p=>[p.sku,p.name+" ("+p.sku+")"])],row?.detail)
    : type==="support"?select(detailLabel,"detail",["접수","처리중","완료"],row?.detail)
    : field(detailLabel,"detail",row?.detail);
  const note=recipe?recipeField(noteLabel,"note",row?.note):field(noteLabel,"note",row?.note,false,0,type==="support");
  const stockFields=recipe?select("원재료 차감 기준 단위","recipeUnit",productionUnits,row?.unit||"봉")+
    '<label class="wide">원재료 차감 기준 (g)<textarea name="recipeMaterials" rows="4" maxlength="4000">'+
    esc((row?.materials||[]).map(item=>item.name+" | "+item.grams).join("\n"))+'</textarea></label>':"";
  formDialog(recipe?(row?"레시피 수정":"레시피 등록"):(row?"기록 수정":"기록 등록"),
    field(nameLabel,"name",row?.name,false,0,true)+detail+note+stockFields,async values=>{
      const record={id:row?.id||crypto.randomUUID(),type,name:values.name.trim(),detail:values.detail.trim(),note:values.note.trim()};
      if(!record.name||(recipe&&(!record.detail||!record.note))||(type==="support"&&!record.note))throw Error("필수 항목을 입력해 주세요.");
      if(recipe&&values.recipeMaterials.trim()){
        const lines=values.recipeMaterials.split(/\r?\n/).filter(line=>line.trim());
        const materials=lines.map(line=>{
          const fields=line.split("|");
          if(fields.length!==2)throw Error("원재료 차감 기준은 ‘사입 품목명 | 사용량(g)’ 형식으로 입력해 주세요.");
          const name=rawStockKey(fields[0]), amount=fields[1].trim();
          const grams=Number(amount);
          if(!name||name.length>120||!/^\d+(?:\.\d{1,3})?$/.test(amount)||grams<=0||grams>1000000){
            throw Error("원재료 품목명과 사용량(g, 소수점 세 자리까지)을 확인해 주세요.");
          }
          return {name,grams};
        });
        if(materials.length>20||new Set(materials.map(item=>item.name)).size!==materials.length){
          throw Error("원재료는 중복 없이 최대 20가지까지 입력할 수 있습니다.");
        }
        record.unit=values.recipeUnit;
        record.materials=materials;
      }
      if(type==="support"&&!store.orders.some(o=>o.number===record.name))throw Error("통합 주문에 등록된 주문번호를 입력해 주세요.");
      if(type==="matches"&&!store.products.some(p=>p.sku===record.detail))throw Error("관리 상품을 선택해 주세요.");
      if(type!=="support"&&officeRows(type).some(item=>item.id!==id&&item.name===record.name))throw Error("이미 등록되어 있습니다.");
      await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(item=>item.id!==id),record]});
    });
}
function officeProductLabel(o) {
  const product=store.products.find(p=>p.sku===o.sku);
  return o.sku ? o.sku+" · "+(product?.name||o.name) : o.name;
}
function officeReport(id) {
  const [groupLabel,group]=officeReports[id];
  const dateReport=id==="dailyFreight";
  const labels=groupLabel.split(" · ").concat(dateReport?["주문 수","구매자 결제 배송비","배송비 합계","차액"]:["주문 수","판매 수량","판매금액"]);
  const groups=new Map();
  for(const o of periodOrders(id).filter(o=>!["취소","반품"].includes(o.status))) {
    const parts=group(o),key=JSON.stringify(parts);
    if(!groups.has(key))groups.set(key,{parts,orders:new Set(),qty:0,gross:0,expense:0,paid:0});
    const row=groups.get(key);
    row.orders.add(JSON.stringify([o.channel,o.number]));
    row.qty+=o.qty;
    row.gross+=info(o).gross;
    row.expense+=o.shipping;
    row.paid+=o.shippingPaid||0;
  }
  const rows=[...groups.values()].sort((a,b)=>a.parts.join(" ").localeCompare(b.parts.join(" "),"ko")).map(row=>
    [...row.parts,row.orders.size,...(dateReport?[row.paid,row.expense,row.paid-row.expense]:[row.qty,row.gross])]);
  return {labels,rows};
}
function officeReportView(id) {
  const {labels,rows}=officeReport(id);
  return officeHeading(officeLabels[id],btn("엑셀 다운로드","office-download",true))+rangeControl(id)+
    officePanel(officeLabels[id],officeTable(labels,rows.map(row=>row.map(cell=>typeof cell==="number"?fmt.format(cell):esc(cell)))));
}
const sellerSites = {
  "쿠팡":"https://wing.coupang.com/","네이버":"https://sell.smartstore.naver.com/",
  "11번가":"https://soffice.11st.co.kr/","옥션":"https://www.esmplus.com/","지마켓":"https://www.esmplus.com/"
};
const costName=value=>String(value??"").trim().normalize("NFC").replace(/\s/g,"");
function parseCostSheet(source, raw, mix, products){
  const numeric=value=>value!==""&&value!==undefined&&Number.isFinite(Number(value));
  if(!raw.some(row=>row[1]==="품목"&&row[4]==="도매가")||
    !products.some(row=>row[2]==="코드"&&row[4]==="더팜스"))throw Error("원재료원가·전체상품 시트의 열 이름을 확인해 주세요.");
  const materials=raw.filter(row=>["과세","면세"].includes(row[2])&&numeric(row[3])&&numeric(row[4]))
    .map(row=>({name:costName(row[1]),tax:row[2],boxKg:Number(row[3]),price:Number(row[4])}));
  const materialNames=new Set(materials.map(item=>item.name));
  const aliases={"구운캐슈넛":"구운캐슈너트","스톤초코락":"스톤초코볼","해바라기씨":"해바라기씨(불가리아)","땅콩분태":"볶음땅콩분태"};
  const recipes=[];
  let recipe;
  for(const row of mix){
    if(numeric(row[1])&&row[2]&&numeric(row[6])){
      recipe={name:costName(row[2]),grams:Number(row[6]),lines:[],offers:[]};
      recipes.push(recipe);
    }
    if(!recipe)continue;
    if(row[2]&&[row[3],row[4],row[5],row[6]].every(numeric)){
      const rawName=costName(row[2]), name=aliases[rawName]||rawName;
      if(!materialNames.has(name))throw Error("믹스넛제품 "+row.sheetRow+"행 원재료 '"+rawName+"'의 단가를 찾을 수 없습니다.");
      recipe.lines.push({name,grams:Number(row[5])});
    }
    const offer=/[xX](\d+)$/.exec(row[30]||"");
    if(offer&&row.slice(31,36).length===5&&row.slice(31,36).every(numeric)){
      const [sale,cost,fee,vat,production]=row.slice(31,36).map(Number);
      recipe.offers.push({name:row[30],packs:Number(offer[1]),sale,cost,fee,vat,production});
    }
  }
  for(const row of recipes){
    if(!row.lines.length||Math.abs(row.lines.reduce((sum,line)=>sum+line.grams,0)-row.grams)>0.00001){
      throw Error(row.name+"의 표시 중량과 원재료 배합 합계가 다릅니다.");
    }
  }
  const catalog=products.filter(row=>row[2]&&row[4]&&row[2]!=="코드").map(row=>{
    const name=row[4].trim(), normalized=costName(name);
    const weights=[...normalized.matchAll(/(\d+(?:\.\d+)?)(kg|g)/gi)];
    const grams=weights.reduce((total,[,value,unit])=>total+Number(value)*(unit.toLowerCase()==="kg"?1000:1),0);
    const item=normalized.replace(/^(?:더팜스|그린마켓|오메가넛츠|에브리데이넛츠)/,"").split(/\d/)[0];
    const blend=item==="씨드믹스"?"씨앗믹스":item;
    const recipe=recipes.some(row=>row.name===blend)?blend:"";
    const single=({생아몬드:"아몬드",볶음알땅콩:"볶음땅콩"})[item]||aliases[item]||item;
    const material=!recipe&&materialNames.has(single)?single:"";
    return {sku:row[2].trim(),name,grams,recipe,material};
  });
  if(!materials.length||!recipes.length||!catalog.length||catalog.some(row=>!row.grams))throw Error("원재료·레시피·상품 중량 자료를 확인해 주세요.");
  return {source,materials,recipes,catalog};
}
function costSheetModel(sheet){
  const prices=new Map(sheet.materials.map(row=>[row.name,row.price]));
  const recipeCosts=new Map(sheet.recipes.map(row=>[row.name,row.lines.reduce((sum,line)=>sum+prices.get(line.name)*line.grams/1000,0)]));
  const recipes=new Map(sheet.recipes.map(row=>[row.name,row]));
  const products=new Map();
  const catalog=sheet.catalog.map(row=>{
    const cost=row.recipe?(recipes.get(row.recipe).actualCost??recipeCosts.get(row.recipe))*row.grams/recipes.get(row.recipe).grams:
      row.material?prices.get(row.material)*row.grams/1000:null;
    const entry={...row,cost};
    if(!products.has(row.sku))products.set(row.sku,[]);
    products.get(row.sku).push(entry);
    return entry;
  });
  return {prices,recipeCosts,products,catalog};
}
function catalogProductMatches(product,products){
  const rows=products.get(product.sku)||[];
  return rows.length===1?rows:rows.filter(row=>costName(row.name)===costName(product.name));
}
function catalogProductCost(product,products){
  const candidates=catalogProductMatches(product,products);
  const costs=new Set(candidates.map(row=>row.cost===null?null:Math.round(row.cost)));
  return costs.size===1?[...costs][0]:null;
}
function planCostImport(source,sheet){
  const {products}=costSheetModel(sheet);
  const existing=new Set(source.products.map(p=>p.sku));
  let updated=0,added=0;
  const nextProducts=source.products.map(product=>{
    const cost=catalogProductCost(product,products);
    if(cost===null||product.cost===cost)return product;
    updated++;
    return {...product,cost};
  });
  for(const [sku,rows] of products){
    if(existing.has(sku)||rows.length!==1||rows[0].cost===null)continue;
    nextProducts.push({sku,name:rows[0].name,cost:Math.round(rows[0].cost),units:0,limit:0});
    added++;
  }
  const records=source.officeRecords||[];
  const knownRecipes=new Set(records.filter(row=>row.type==="recipes").map(row=>costName(row.name)));
  const nextRecipes=sheet.recipes.filter(row=>!knownRecipes.has(row.name)).map(row=>({
    id:crypto.randomUUID(),type:"recipes",name:row.name,unit:"봉",
    detail:row.lines.map(line=>line.name+" "+line.grams+"g").join(" · "),
    note:sheet.source+" · "+row.grams+"g 기준",
    materials:row.lines
  }));
  return {data:{...source,costSheet:sheet,products:nextProducts,officeRecords:[...records,...nextRecipes]},
    updated,added,recipes:nextRecipes.length};
}
// 제품 레시피 화면에서 내려받은 엑셀(제품명, 재료·배합, 원재료 차감 기준 단위, 원재료 차감 기준 (g))을 가져와 레시피를 등록·갱신합니다.
async function importRecipeWorkbook(file){
  if(!/\.xlsx$/i.test(file.name)||file.size>8000000)throw Error("8MB 이하의 제품 레시피(.xlsx)를 선택해 주세요.");
  const source=store,target=business;
  const rows=await readWorkbook(await file.arrayBuffer());
  const header=(rows[0]||[]).map(value=>String(value).trim());
  const need=["제품명","재료·배합","원재료 차감 기준 단위","원재료 차감 기준 (g)"];
  const [nameCol,blendCol,unitCol,gramCol]=need.map(label=>header.indexOf(label));
  const [autoPackCol,autoNeedCol,manualPackCol,manualNeedCol]=recipeColumns.slice(4).map(label=>header.indexOf(label));
  const extra=row=>{
    const out={};
    for(const [key,col,max] of [["autoPack",autoPackCol,200],["autoNeeds",autoNeedCol,2000],["manualPack",manualPackCol,200],["manualNeeds",manualNeedCol,2000]]){
      const value=col<0?"":String(row[col]??"").trim();
      if(value&&value.length<=max)out[key]=value;
    }
    return out;
  };
  if([nameCol,blendCol,unitCol,gramCol].some(index=>index<0))throw Error("제품 레시피 엑셀 형식이 아닙니다. 첫 줄에 "+need.join(", ")+" 열이 필요합니다.");
  if(switching||store!==source||business!==target)throw Error("사업자 자료가 바뀌었습니다. 파일을 다시 선택해 주세요.");
  const parsed=[],problems=[];
  for(const row of rows.slice(1)){
    const name=String(row[nameCol]??"").trim();
    if(!name)continue;
    const line=row.sheetRow||"?";
    const unit=String(row[unitCol]??"").trim();
    const materials=[],seen=new Set();
    for(const text of String(row[gramCol]??"").split(/\r?\n/).map(item=>item.trim()).filter(Boolean)){
      const match=text.match(/^(.+?)\s+(\d+(?:\.\d+)?)\s*g$/i);
      const grams=match?Math.round(Number(match[2])*1000)/1000:NaN;
      const material=match?rawStockKey(match[1]):"";
      if(!material||!(grams>0)||grams>1000000||seen.has(material)){problems.push(line+"행 "+name+": ‘"+text+"’ 형식 확인");break;}
      seen.add(material);materials.push({name:material,grams});
    }
    const detail=String(row[blendCol]??"").trim();
    if(!productionUnits.includes(unit))problems.push(line+"행 "+name+": 단위는 봉, kg, 개, 박스 중 하나여야 합니다.");
    else if(!materials.length)problems.push(line+"행 "+name+": 원재료 차감 기준 (g)이 비어 있습니다.");
    else if(!detail||detail.length>2000)problems.push(line+"행 "+name+": 재료·배합을 확인해 주세요.");
    else parsed.push({name,unit,detail,materials,...extra(row)});
  }
  if(problems.length)throw Error(problems.slice(0,3).join(" / ")+(problems.length>3?" 외 "+(problems.length-3)+"건":""));
  if(!parsed.length)throw Error("가져올 제품 레시피가 없습니다.");
  if(new Set(parsed.map(item=>costName(item.name))).size!==parsed.length)throw Error("같은 제품명이 두 번 이상 있습니다.");
  const records=source.officeRecords||[];
  const existing=new Map(records.filter(row=>row.type==="recipes").map(row=>[costName(row.name),row]));
  const note="제품 레시피 엑셀 · "+file.name;
  let added=0,updated=0,renamed=0;
  const byId=new Map();
  const appended=[];
  for(const item of parsed){
    const old=existing.get(costName(item.name));
    if(old){
      updated++;
      const before=new Set((old.materials||[]).map(material=>material.name));
      renamed+=item.materials.filter(material=>!before.has(material.name)).length;
      byId.set(old.id,{...old,name:old.name,unit:item.unit,detail:item.detail,note:old.note&&old.note.trim()?old.note:note,materials:item.materials,
        ...Object.fromEntries(["autoPack","autoNeeds","manualPack","manualNeeds"].filter(key=>item[key]).map(key=>[key,item[key]]))});
    }else{
      added++;
      appended.push({id:crypto.randomUUID(),type:"recipes",name:item.name,unit:item.unit,detail:item.detail,note,materials:item.materials,
        ...Object.fromEntries(["autoPack","autoNeeds","manualPack","manualNeeds"].filter(key=>item[key]).map(key=>[key,item[key]]))});
    }
  }
  const next=[...records.map(row=>byId.get(row.id)||row),...appended];
  if(next.filter(row=>row.type==="recipes").length>1000)throw Error("레시피가 너무 많습니다.");
  formDialog("제품 레시피 엑셀 적용",'<p class="wide">'+parsed.length+'개 제품 레시피 · 신규 '+added+'개 등록, 기존 '+updated+'개 갱신</p>'+
    (renamed?'<p class="wide muted">갱신하는 레시피에서 원재료 이름이 달라지는 항목 '+renamed+'개 (예: 원가시트의 이름 → 엑셀의 이름)</p>':"")+
    '<p class="wide muted">'+esc(parsed.map(item=>item.name).join(", "))+'</p>'+
    '<p class="wide muted">이미 등록된 생산 기록과 원재료 재고는 바뀌지 않습니다. 이후 생산 등록부터 새 원재료 차감 기준이 적용됩니다.</p>',
    async ()=>{
      if(store!==source||business!==target)throw Error("사업자 자료가 바뀌었습니다. 파일을 다시 선택해 주세요.");
      await commit({...store,officeRecords:next});
    },"현재 사업자에 적용","제품 레시피를 적용했습니다.");
}

async function importCostWorkbook(file){
  if(!/\.xlsx$/i.test(file.name)||file.size>8000000)throw Error("8MB 이하의 원가시트(.xlsx)를 선택해 주세요.");
  const source=store,target=business;
  const bytes=await file.arrayBuffer();
  const sheets=await Promise.all(["원재료원가","믹스넛제품","전체상품"].map(name=>readWorkbook(bytes,name)));
  if(switching||store!==source||business!==target)throw Error("사업자 자료가 바뀌었습니다. 파일을 다시 선택해 주세요.");
  const sheet=parseCostSheet(file.name,...sheets);
  const previousMaterials=new Map((source.costSheet?.materials||[]).map(item=>[item.name,item]));
  for(const material of sheet.materials){
    const previous=previousMaterials.get(material.name);
    if(!previous)continue;
    if(previous.archived)material.archived=true;
    const date=previous.price===material.price?previous.priceUpdatedOn:day();
    if(date)material.priceUpdatedOn=date;
  }
  const plan=planCostImport(source,sheet);
  if(plan.data.products.length>3000)throw Error("사업자당 상품은 최대 3,000개까지 등록할 수 있습니다.");
  formDialog("원가시트 적용",'<p class="wide">'+sheet.materials.length+'개 원재료 · '+sheet.recipes.length+
    '개 레시피 · 카탈로그 '+sheet.catalog.length+'행</p><p class="wide">상품 '+plan.added+'개 등록 (기준재고 0), '+plan.updated+
    '개 원가 수정, 레시피 '+plan.recipes+'개 등록</p><p class="wide muted">중복 코드의 신규 상품, 배합 미연결 상품과 기존 주문의 원가는 그대로 둡니다.</p>',
    async ()=>{
      if(store!==source||business!==target)throw Error("사업자 자료가 바뀌었습니다. 파일을 다시 선택해 주세요.");
      await commit(plan.data);
    },"현재 사업자에 적용","원가시트를 적용했습니다.");
}
const materialVat=(tax,price)=>tax==="과세"?Math.round(price/10):0;
const rowVat=row=>row.tax==="과세"?row.vat??materialVat(row.tax,row.price):0;
const splitVat=(tax,gross)=>{const net=tax==="과세"?Math.round(gross/1.1):gross;return {price:net,vat:gross-net};};
function costSheetView(){
  const sheet=store.costSheet;
  const heading=officeHeading("원재료·레시피 원가",btn("원가시트 (.xlsx) 가져오기","cost-import",true)+officeLink("recipes","제품 레시피")+officeLink("profit","판매 손익"));
  if(!sheet)return heading+'<div class="note">원재료원가, 믹스넛제품, 전체상품 시트가 들어 있는 엑셀 파일을 선택하세요.</div>';
  const {prices,recipeCosts,products,catalog}=costSheetModel(sheet);
  const scenarioFee=currentFee();
  const price=value=>fmt.format(Math.round(value))+"원";
  const percent=(part,total)=>total?(100*part/total).toFixed(1)+"%":"—";
  const panels={
    recipes:officePanel("제품 레시피 · "+sheet.recipes.length+"개",'<div class="recipe-cards2 wide">'+sheet.recipes.map(row=>{
      const actualLines=row.actualLines||[],actualGrams=actualLines.reduce((sum,line)=>sum+line.grams,0);
      const actualCost=actualLines.reduce((sum,line)=>sum+(prices.get(line.name)??0)*line.grams/1000,0);
      const block=(title,body)=>'<section class="recipe-block"><h4>'+title+'</h4>'+body+'</section>';
      return '<article class="recipe-card2"><header><h3>'+esc(row.name)+' <small class="muted">기준 '+fmt.format(row.grams)+'g</small></h3>'+
        '<div class="cost-summary"><span>기준원재료비 <b>'+price(recipeCosts.get(row.name))+'</b></span>'+(row.actualCost!==undefined?'<span>실제원재료가 <b>'+price(row.actualCost)+'</b></span>':"")+'</div></header>'+
        '<div class="recipe-blocks">'+
        block("기준 배합",miniTable(["원재료","중량","비율","원재료비"],row.lines.map(line=>[esc(line.name),fmt.format(line.grams)+"g",percent(line.grams,row.grams),price((prices.get(line.name)??0)*line.grams/1000)]),["합계",fmt.format(row.grams)+"g","100%",price(recipeCosts.get(row.name))]))+
        block("실제 배합",'<form class="recipe-blend-form" data-recipe="'+esc(row.name)+'"><textarea name="blend" rows="'+Math.max(3,Math.min(8,actualLines.length||3))+'" maxlength="2000" placeholder="한 줄에 한 원재료, 예: 찹쌀땅콩 100 g" aria-label="'+esc(row.name)+' 실제 배합">'+esc(recipeMaterialText(actualLines))+'</textarea>'+
          '<button class="short" type="submit">저장</button></form>'+(actualLines.length?'<p class="muted">합계 '+fmt.format(actualGrams)+'g · 원재료비 '+price(actualCost)+'</p>':""))+
        block("실제원재료가",'<form class="recipe-actual-form" data-recipe="'+esc(row.name)+'"><input type="number" name="actual" min="0" max="1000000000" step="1" inputmode="numeric" value="'+(row.actualCost??"")+'" placeholder="비우면 기준원재료비" aria-label="'+esc(row.name)+' 실제원재료가 (원)">'+
          '<button class="short" type="submit">저장</button></form>')+
        '</div></article>';
    }).join("")+'</div>'),
    materials:officePanel("원재료 기준정보 · "+sheet.materials.length+"개",officeTable(["원재료명","과세 여부","박스 kg","도매가 / kg (부가세 제외)","부가세 / kg","부가세 포함가 / kg","도매가 변경 (부가세 포함가 입력)","최종 수정일"],sheet.materials.map(row=>{
      const vat=rowVat(row),name=esc(row.name);
      return [name,row.archived?esc(row.tax):'<select name="material-tax" data-material="'+name+'" aria-label="'+name+' 과세 여부">'+options(["과세","면세"],row.tax)+'</select>',
      fmt.format(row.boxKg),price(row.price),price(vat),price(row.price+vat),
      row.archived?"삭제됨":'<form class="bulk-price-form" data-material="'+name+'" data-tax="'+esc(row.tax)+'"><input type="number" name="price" min="0" max="1000000000" step="1" required inputmode="numeric" placeholder="포함가 입력 후 Enter" aria-label="'+name+' 새 부가세 포함가 (원/kg)">'+
        '</form>',esc(row.priceUpdatedOn??"—")];
    }))),
    offers:officePanel("판매 시나리오 원가율",officeTable(["옵션","판매가","원본 원가","원재료비","원재료 원가율","판매수수료 ("+scenarioFee.rate+"%)","부가세","생산비","수익","수익률"],
      sheet.recipes.flatMap(row=>row.offers.map(offer=>{
        const cost=(row.actualCost??recipeCosts.get(row.name))*offer.packs;
        const fee=Math.round(offer.sale*scenarioFee.rate/100),profit=offer.sale-cost-fee-offer.vat-offer.production;
        return [esc(offer.name),price(offer.sale),price(offer.cost),price(cost),percent(cost,offer.sale),price(fee),price(offer.vat),price(offer.production),
          '<span class="'+(profit<=0?"danger":"")+'">'+price(profit)+'</span>','<span class="'+(profit<=0?"danger":"")+'">'+percent(profit,offer.sale)+'</span>'];
      })))),
    catalog:officePanel("카탈로그 단위원가 · "+catalog.length+"행",officeTable(["SKU","상품명","중량","기준원재료비","연결 확인"],catalog.map(row=>[
      esc(row.sku),esc(row.name),fmt.format(row.grams)+"g",row.cost===null?"—":price(row.cost),
      [products.get(row.sku).length>1?"중복 코드":"",row.cost===null?"배합 확인 필요":""].filter(Boolean).join(" · ")||"—"
    ])))
  };
  const offerCount=sheet.recipes.reduce((total,row)=>total+row.offers.length,0);
  const jump=[["recipes","제품 레시피 "+sheet.recipes.length],["materials","원재료 "+sheet.materials.length],["offers","판매 시나리오 "+offerCount],["catalog","카탈로그 "+catalog.length]];
  return heading+feeChannelSelect()+
    '<div class="jump-bar" role="group" aria-label="바로가기">'+jump.map(([id,label])=>'<button type="button" data-action="scroll-to" data-target="cost-'+id+'">'+label+'</button>').join("")+'</div>'+
    jump.map(([id])=>panels[id].replace('<section class="panel">','<section class="panel" id="cost-'+id+'">')).join("");
}
const bulkMaterialColumns=["원재료명","과세 여부","박스 중량(kg)","도매가(원/kg, 부가세 제외)","가격 변경일 (KST)"];
const bulkMaterialValues=item=>[item.name,item.tax,item.boxKg,item.price,item.priceUpdatedOn??""];
function activeBulkMaterials(){
  return (store.costSheet?.materials||[]).filter(item=>!item.archived);
}
async function fillBulkPriceDates(){
  const costSheet=store.costSheet;
  const missing=activeBulkMaterials().filter(item=>!item.priceUpdatedOn).length;
  if(!missing)return;
  const priceUpdatedOn=day();
  const materials=costSheet.materials.map(item=>item.archived||item.priceUpdatedOn?item:{...item,priceUpdatedOn});
  await commit({...store,costSheet:{...costSheet,materials}});
  notify(missing+"개 원재료의 가격 변경일을 "+priceUpdatedOn+"로 기록했습니다.");
}
function bulkMaterialsView(){
  const materials=activeBulkMaterials();
  return officeHeading(pageLabel('bulkMaterials',"벌크 원재료 목록"),officeLink("purchases","사입 목록")+
    (materials.some(item=>!item.priceUpdatedOn)?btn("빈 변경일 오늘로 입력","bulk-material-fill-date"):"")+
    (materials.length?btn("엑셀 다운로드","bulk-material-xlsx"):""))+
    officePanel("벌크 원재료 · "+fmt.format(materials.length)+"개",officeTable([...bulkMaterialColumns,"가격 업데이트","작업"],materials.map(item=>{
      const name=esc(item.name);
      return [name,esc(item.tax),fmt.format(item.boxKg),won(item.price),esc(item.priceUpdatedOn??"—"),
        '<form class="bulk-price-form" data-material="'+name+'"><input type="number" name="price" min="0" max="1000000000" step="1" required inputmode="numeric" placeholder="새 도매가" aria-label="'+name+' 새 도매가 (원/kg)">'+
        '<button class="short" type="submit">업데이트</button></form>',
        '<button class="short" data-action="bulk-material-edit" data-name="'+name+'">수정</button> '+
        '<button class="short danger" data-action="bulk-material-delete" data-name="'+name+'">삭제</button>'];
    })));
}
async function saveBulkMaterial(source,target,item,replacement,keepVat){
  if(store!==source||business!==target)throw Error("사업자 자료가 바뀌었습니다. 목록을 다시 열어 주세요.");
  const sheet=source.costSheet;
  const priceChanged=replacement.price!==item.price;
  let material=priceChanged?{...replacement,priceUpdatedOn:day()}:replacement;
  if(!keepVat&&replacement.vat!==undefined&&replacement.vat===item.vat&&(priceChanged||replacement.tax!==item.tax)){material={...material};delete material.vat;}
  const costSheet={...sheet,materials:sheet.materials.map(row=>row===item?material:row)};
  let products=source.products;
  if(priceChanged){
    const previousCatalog=costSheetModel(sheet).products;
    const nextCatalog=costSheetModel(costSheet).products;
    products=source.products.map(product=>{
      const before=catalogProductCost(product,previousCatalog);
      const after=catalogProductCost(product,nextCatalog);
      return before!==null&&after!==null&&before!==after&&after!==product.cost
        ?{...product,cost:after}:product;
    });
  }
  await commit({...source,costSheet,products});
}
async function updateChannelFee(input){
  const channel=input.dataset.channel,raw=input.value.trim();
  const rate=raw===""?undefined:Number(raw);
  if(rate!==undefined&&(!Number.isFinite(rate)||rate<0||rate>100||Math.abs(Math.round(rate*100)-rate*100)>1e-6))throw Error("수수료율은 0~100% 사이로, 소수 둘째 자리까지 입력해 주세요.");
  const rest=(store.channelFees||[]).filter(row=>row.channel!==channel);
  const channelFees=rate===undefined?rest:[...rest,{channel,rate}];
  await commit({...store,channelFees});
  notify(rate===undefined?channel+" 수수료율 등록을 지웠습니다. 기본 "+defaultFeeRate+"%를 씁니다.":channel+" 수수료율을 "+rate+"%로 저장했습니다.");
}
async function updateRecipeBlend(form){
  const sheet=store.costSheet,recipe=sheet?.recipes.find(row=>row.name===form.dataset.recipe);
  if(!recipe)throw Error("원가시트를 다시 열어 주세요.");
  const parsed=parseMaterialLines(form.elements.blend.value);
  if(parsed.bad)throw Error("실제 배합 형식을 확인해 주세요: "+parsed.bad+" (예: 찹쌀땅콩 100 g)");
  if(parsed.materials.length>20)throw Error("원재료는 최대 20가지까지 입력할 수 있습니다.");
  const names=new Map(sheet.materials.filter(item=>!item.archived).map(item=>[costName(item.name),item.name]));
  const lines=parsed.materials.map(line=>({name:names.get(costName(line.name)),grams:line.grams}));
  const unknown=parsed.materials.find((line,index)=>!lines[index].name);
  if(unknown)throw Error("원재료 기준정보에 없는 원재료입니다: "+unknown.name);
  if(new Set(lines.map(line=>line.name)).size!==lines.length)throw Error("같은 원재료가 두 번 들어 있습니다.");
  const next={...recipe};if(lines.length)next.actualLines=lines;else delete next.actualLines;
  await commit({...store,costSheet:{...sheet,recipes:sheet.recipes.map(row=>row===recipe?next:row)}});
  notify(lines.length?recipe.name+" 실제 배합을 저장했습니다.":"실제 배합을 지웠습니다.");
}
async function updateRecipeActual(form){
  const sheet=store.costSheet,recipe=sheet?.recipes.find(row=>row.name===form.dataset.recipe);
  if(!recipe)throw Error("원가시트를 다시 열어 주세요.");
  const raw=form.elements.actual.value.trim(),value=raw===""?undefined:form.elements.actual.valueAsNumber;
  if(value!==undefined&&(!Number.isInteger(value)||value<0||value>1e9))throw Error("실제원재료가는 0~1,000,000,000원 사이의 정수로 입력해 주세요.");
  if(value===recipe.actualCost){notify("현재 값과 같습니다.");return;}
  const next={...recipe};if(value===undefined)delete next.actualCost;else next.actualCost=value;
  const costSheet={...sheet,recipes:sheet.recipes.map(row=>row===recipe?next:row)};
  const before=costSheetModel(sheet).products,after=costSheetModel(costSheet).products;
  let changed=0;
  const products=store.products.map(product=>{
    const was=catalogProductCost(product,before),now=catalogProductCost(product,after);
    if(was!==null&&now!==null&&was!==now&&now!==product.cost){changed++;return {...product,cost:now};}
    return product;
  });
  await commit({...store,costSheet,products});
  notify((changed?"상품 "+changed+"개의 등록 단위원가를 새 원재료가로 바꿨습니다. ":"")+(value===undefined?"실제원재료가를 지우고 기준원재료비를 씁니다.":recipe.name+" 실제원재료가를 "+won(value)+"으로 저장했습니다."));
}
async function updateMaterialTax(select){
  const item=activeBulkMaterials().find(row=>row.name===select.dataset.material);
  if(!item)throw Error("원재료 목록을 다시 열어 주세요.");
  if(item.tax===select.value)return;
  await saveBulkMaterial(store,business,item,{...item,tax:select.value});
  notify(item.name+" 과세 여부를 "+select.value+"로 저장했습니다.");
}
async function updateBulkPrice(form){
  const item=activeBulkMaterials().find(row=>row.name===form.dataset.material);
  if(!item)throw Error("원재료 목록을 다시 열어 주세요.");
  const input=form.elements.price.valueAsNumber;
  const gross=form.dataset.tax!==undefined;
  if(!Number.isInteger(input)||input<0||input>1e9)throw Error((gross?"부가세 포함가":"도매가")+"는 0~1,000,000,000원 사이의 정수로 입력해 주세요.");
  const {price,vat}=gross?splitVat(item.tax,input):{price:input,vat:undefined};
  if(price===item.price&&(!gross||vat===rowVat(item))){notify("현재 도매가와 같습니다.");return;}
  const next={...item,price};
  if(vat===undefined||item.tax!=="과세")delete next.vat;else next.vat=vat;
  await saveBulkMaterial(store,business,item,next,true);
  notify(gross?"도매가 "+won(price)+" + 부가세 "+won(vat)+" 저장했습니다.":"도매가와 변경일을 저장했습니다.");
}
function editBulkMaterial(name,remove){
  const item=activeBulkMaterials().find(row=>row.name===name);
  if(!item)return;
  const source=store,target=business,sheet=source.costSheet;
  const save=replacement=>saveBulkMaterial(source,target,item,replacement);
  if(remove){
    formDialog("벌크 원재료 삭제",'<p class="wide">'+esc(name)+'을(를) 벌크 원재료 목록과 사입 등록의 품목 후보에서 제외합니다. 기존 사입·레시피 기록은 유지됩니다.</p>',
      ()=>save({...item,archived:true}),"삭제","벌크 원재료 목록에서 삭제했습니다.");
    return;
  }
  const refersToItem=materials=>materials?.some(row=>costName(row.name)===costName(name));
  const nameInUse=sheet.recipes.some(row=>refersToItem(row.lines))||sheet.catalog.some(row=>row.material===name)||
    source.officeRecords?.some(row=>row.type==="recipes"&&refersToItem(row.materials))||
    source.purchases?.some(row=>costName(row.name)===costName(name))||
    source.production?.some(row=>refersToItem(row.recipe?.materials));
  const form=formDialog("벌크 원재료 수정",field("원재료명","name",name,false,0,true)+
    select("과세 여부","tax",["과세","면세"],item.tax)+
    '<label>박스 중량 (kg)<input type="number" name="boxKg" min="0.001" max="1000000" step="0.001" required value="'+item.boxKg+'"></label>'+
    field("도매가 (원/kg, 부가세 제외)","price",item.price,true,0,true)+
    '<p class="wide muted">도매가를 저장하면 연결된 상품의 등록 단위원가와 예상 순익이 다시 계산됩니다.</p>'+
    (nameInUse?'<p class="wide muted">기존 기록에 연결된 원재료는 이름으로 연결을 유지합니다.</p>':""),
    async values=>{
      const nextName=nameInUse?name:costName(values.name);
      const boxKg=Number(values.boxKg),price=Number(values.price);
      if(!nextName||sheet.materials.some(row=>row!==item&&costName(row.name)===nextName))throw Error("원재료명이 비어 있거나 중복됩니다.");
      if(!Number.isFinite(boxKg)||boxKg<=0||!Number.isInteger(price)||price<0)throw Error("박스 중량과 도매가를 확인해 주세요.");
      await save({...item,name:nextName,tax:values.tax,boxKg,price});
    });
  form.elements.name.readOnly=!!nameInUse;
}
const officeViews = {
  purchaseStatement,
  creditLedger,
  purchaseSupplies,
  stockHistory,
  schedule,
  bulkMaterials:bulkMaterialsView,
  costSheet:costSheetView,
  salesManagement:()=>officeHeading(tabs.salesManagement[0])+
    officePanel("매출 조회",'<div class="buttons">'+officeLink("statistics","일자별 판매 현황")+
      officeLink("dailyFreight","일자별 배송비 현황")+officeLink("marketSales","판매처별 매출 현황")+officeLink("skuSales","상품별 매출 현황")+
      officeLink("marketSkuSales","판매처별 상품매출 현황")+officeLink("profit","판매 손익")+'</div>'),
  purchaseOrders:()=>purchaseOrderView(),

  ...Object.fromEntries(Object.keys(officeOrderViews).map(id=>[id,()=>officeOrderView(id)])),
  ...Object.fromEntries(Object.keys(officeRecordFields).map(id=>[id,()=>id==="recipes"?recipesView():officeRecordsView(id)])),
  ...Object.fromEntries(Object.keys(officeReports).map(id=>[id,()=>officeReportView(id)])),
  printFolder:()=>head("폴더 설정","인쇄파일과 상품집계표를 저장할 폴더를 사업자별로 지정합니다.",officeLink("export","인쇄파일 내보내기"))+
    '<div id="print-folder" class="panel" aria-live="polite"></div>',
  collectionSetup:()=>officeHeading("주문수집 열설정",btn("표시 열 변경","office-columns",true))+
    officePanel("수집 결과에 표시할 열",officeTable(["열 이름"],(store.collectionColumns||collectionColumns).map(label=>[esc(label)])),officeLink("results","수집 결과확인")),
  profile:()=>officeHeading("내정보 관리",btn("사업자명 수정","business-name",true))+
    officePanel("현재 사업자",officeTable(["사업자명"],[[esc(names[business])]])),
  preferences:()=>officeHeading("환경설정",btn("좌측 메뉴 표시 전환","office-sidebar"))+
    officePanel("화면 설정",officeTable(["설정","값"],[["좌측 메뉴",compactSidebar?"숨김":"표시"]])),
  marketAdmin:()=>officeHeading("마켓관리자",officeLink("setup","판매처 연결 관리"))+
    officePanel("현재 사업자의 판매처",officeTable(["판매처","판매자센터"],businessChannels().map(channel=>[
      esc(channel),Object.hasOwn(sellerSites,channel)?'<a class="button" href="'+esc(sellerSites[channel])+'" target="_blank" rel="noopener noreferrer">판매자센터 열기</a>':officeLink("setup","연결 설정")
    ]))),
  customers:()=>{
    const customers=new Map();
    for(const o of store.orders) {
      if(!o.customer)continue;
      const orders=customers.get(o.customer)||new Set();
      orders.add(JSON.stringify([o.channel,o.number]));
      customers.set(o.customer,orders);
    }
    return officeHeading("고객관리",officeLink("orders","통합 주문"))+
      officePanel("주문에 등록한 고객명",officeTable(["고객명","주문 수"],[...customers].map(([name,orders])=>[esc(name),fmt.format(orders.size)])));
  },
  privacy:()=>officeHeading("개인정보 폐기",btn("배송 완료 기록의 개인정보 폐기","office-privacy"))+
    '<div class="note">종료일을 지정해 발송완료·취소·반품 주문의 고객명과 배송메모를 폐기하고 주문·정산 자료를 보관합니다.</div>',
  guide:()=>officeHeading("사용설명서")+
    officePanel("주문 처리",'<div class="settings">'+officeLink("collect","1. 판매처 주문 수집")+officeLink("export","2. 인쇄파일 내보내기")+officeLink("invoices","3. 송장번호 가져오기")+officeLink("shippingWork","4. 발송처리")+officeLink("dispatch","5. 송장번호 전송")+'</div>')+
    officePanel("운영 관리",'<div class="settings">'+officeLink("stock","상품과 재고 관리")+officeLink("purchases","사입 기록")+officeLink("statistics","통계 조회와 엑셀 다운로드")+'</div>'),
  about:()=>officeHeading("마켓데스크 정보")+
    '<div class="note">마켓데스크는 사업자별 주문·배송·재고·사입·판매 통계를 관리하는 웹 도구입니다.</div>'
};
function purchaseOrderAmounts(items){
  return items.reduce((sum,item)=>{const supply=Math.round(item.qty*item.price);sum.supply+=supply;sum.vat+=item.tax==="과세"?Math.round(supply/10):0;return sum;},{supply:0,vat:0});
}
async function purchaseOrderPdf(record){
  const width=1240,height=1754,perPage=19,pages=[];
  for(let offset=0;offset<record.items.length;offset+=perPage){
    const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;
    const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,width,height);ctx.fillStyle='#111827';
    const text=(value,x,y,size=23,align='left',max=1000,bold=false)=>{ctx.font=(bold?'bold ':'')+size+'px sans-serif';ctx.textAlign=align;ctx.fillText(String(value??''),x,y,max);};
    text('발 주 서',620,105,42,'center',1000,true);
    text('발주번호  '+record.name,80,180);text('발주일  '+record.date,700,180);
    text(supplierWord()+'  '+record.supplier,80,230);text('납기일  '+(record.dueDate||'-'),700,230);
    text('연락처  '+(record.contact||'-'),80,280);text('납품 장소  '+(record.address||'-'),700,280,23,'left',450);
    const xs=[80,170,750,980,1160],top=325,rowHeight=53;
    ctx.fillStyle='#e5e7eb';ctx.fillRect(80,top,1080,rowHeight);ctx.fillStyle='#111827';
    ['번호','품목명','규격','수량'].forEach((label,i)=>text(label,(xs[i]+xs[i+1])/2,top+34,20,'center',xs[i+1]-xs[i]-8,true));
    record.items.slice(offset,offset+perPage).forEach((item,i)=>{const y=top+rowHeight*(i+1);ctx.strokeStyle='#d1d5db';ctx.strokeRect(80,y,1080,rowHeight);const vals=[offset+i+1,item.name,item.spec,item.qty];vals.forEach((v,j)=>text(v,(xs[j]+xs[j+1])/2,y+34,20,'center',xs[j+1]-xs[j]-8));});
    text('비고  '+(record.note||'-'),80,1550,21,'left',1080);text((pages.length+1)+' / '+Math.ceil(record.items.length/perPage),620,1680,20,'center');
    const blob=await new Promise(resolve=>canvas.toBlob(resolve,'image/jpeg',0.93));if(!blob)throw Error('PDF 이미지를 만들 수 없습니다.');pages.push(new Uint8Array(await blob.arrayBuffer()));
  }
  const encoder=new TextEncoder(),parts=[],offsets=[0];let length=0;
  const add=value=>{const bytes=typeof value==='string'?encoder.encode(value):value;parts.push(bytes);length+=bytes.length;};
  const obj=(id,content)=>{offsets[id]=length;add(id+' 0 obj\n');add(content);add('\nendobj\n');};
  add('%PDF-1.4\n');obj(1,'<< /Type /Catalog /Pages 2 0 R >>');
  obj(2,'<< /Type /Pages /Count '+pages.length+' /Kids ['+pages.map((_,i)=>(3+i*3)+' 0 R').join(' ')+'] >>');
  pages.forEach((bytes,i)=>{const n=3+i*3,img=n+1,content=n+2,stream='q\n595 0 0 842 0 0 cm\n/Im0 Do\nQ\n';
    obj(n,'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im0 '+img+' 0 R >> >> /Contents '+content+' 0 R >>');
    offsets[img]=length;add(img+' 0 obj\n<< /Type /XObject /Subtype /Image /Width '+width+' /Height '+height+' /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length '+bytes.length+' >>\nstream\n');add(bytes);add('\nendstream\nendobj\n');
    obj(content,'<< /Length '+encoder.encode(stream).length+' >>\nstream\n'+stream+'endstream');
  });
  const xref=length;add('xref\n0 '+offsets.length+'\n0000000000 65535 f \n');for(let i=1;i<offsets.length;i++)add(String(offsets[i]).padStart(10,'0')+' 00000 n \n');
  add('trailer\n<< /Size '+offsets.length+' /Root 1 0 R >>\nstartxref\n'+xref+'\n%%EOF');return new Blob(parts,{type:'application/pdf'});
}
function savePurchaseOrderPdf(blob,record){const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download='발주서_'+record.name.replace(/[\\/:*?"<>|]/g,'_')+'.pdf';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);}
function purchaseOrderView(){
  const rows=officeRows("purchaseOrder").slice().sort((a,b)=>b.date.localeCompare(a.date)).map(row=>{
    const amounts=purchaseOrderAmounts(row.items);
    return ['<button class="short" data-action="office-purchase-pdf" data-id="'+esc(row.id)+'" aria-label="'+esc(row.name)+' PDF 보기">PDF</button>',esc(row.name),esc(row.date),esc(row.supplier),esc(row.dueDate||"—"),esc(row.items.map(x=>x.name).join(", ")),won(amounts.supply+amounts.vat),esc(row.status),'<button class="short" data-action="office-purchase-order" data-id="'+esc(row.id)+'">상세·수정</button>'];
  });
  return officeHeading(pageLabel('purchaseOrders',"발주관리"),btn("발주하기","office-purchase-order",true)+btn("레시피로 발주","office-recipe-purchase-order"))+officePanel("발주서 목록",officeTable(["PDF","발주번호","발주일",supplierWord(),"납기일","품목","합계","상태","작업"],rows));
}
function editPurchaseOrder(id,recipeMode=false){
  const row=officeRows("purchaseOrder").find(item=>item.id===id);
  const supplierNames=[...new Set([...officeRows("suppliers").map(x=>x.name),...(store.purchases||[]).map(x=>x.supplier).filter(Boolean)])];
  const line=(item={},i)=>'<tr><td><input name="itemName'+i+'" maxlength="120" value="'+esc(item.name||"")+'" aria-label="품목명"></td><td><input name="itemSpec'+i+'" maxlength="120" value="'+esc((item.spec||"").replace(/\s*\/박스$/, ""))+'" aria-label="규격"><input type="hidden" name="itemUnit'+i+'" value="'+esc(item.unit||"")+'"></td><td><input type="number" name="itemQty'+i+'" min="0.001" max="1000000" step="0.001" value="'+(item.qty??"")+'" aria-label="수량"></td><td><input type="number" name="itemPrice'+i+'" min="0" max="1000000000" step="1" value="'+(item.price??"")+'" aria-label="단가"></td><td><select name="itemTax'+i+'" aria-label="과세 구분">'+options(["과세","면세"],item.tax||"과세")+'</select></td><td data-po-amount>—</td><td><button type="button" class="short" data-po-remove>삭제</button></td></tr>';
  const recipeField=recipeMode?'<label class="wide">레시피 선택<select name="purchaseRecipe"><option value="">레시피를 선택하세요</option>'+officeRows("recipes").map(recipe=>'<option value="'+esc(recipe.id)+'">'+esc(recipe.name)+'</option>').join("")+'</select><span data-recipe-notice>선택한 레시피의 원재료가 발주 품목에 추가됩니다.</span></label><label>바퀴 수<input name="purchaseLaps" type="number" min="0.001" max="999" step="0.001" value="1" inputmode="decimal"></label>':"";
  const fields=recipeField+'<label>발주번호<input name="number" maxlength="120" required value="'+esc(row?.name||('PO-'+day().replaceAll('-','')+'-'+crypto.randomUUID().slice(0,6).toUpperCase()))+'"></label>'+
    '<label>발주일<input type="date" name="date" required value="'+esc(row?.date||day())+'"></label>'+
    '<label>'+supplierWord()+'<input name="supplier" list="purchase-order-suppliers" maxlength="120" required value="'+esc(row?.supplier||"")+'"><datalist id="purchase-order-suppliers">'+supplierNames.map(name=>'<option value="'+esc(name)+'">').join("")+'</datalist></label>'+
    '<label>납기일<input type="date" name="dueDate" value="'+esc(row?.dueDate||"")+'"></label>'+
    field("연락처","contact",row?.contact||"")+field("납품 장소","address",row?.address||"")+
    '<label>상태<select name="status">'+options(["작성","발주완료","입고완료","취소"],row?.status||"작성")+'</select></label>'+field("비고","note",row?.note||"")+
    '<div class="wide"><div class="panelhead"><h2>발주 품목</h2><button type="button" data-po-add>품목 추가</button></div><div class="table-wrap"><table class="purchase-order-items"><thead><tr>'+th(["품목명","규격","수량","단가","과세","금액","작업"])+'</tr></thead><tbody>'+(row?.items||[{}]).map(line).join("")+'</tbody></table></div><p data-po-total></p></div>';
  let next=(row?.items||[{}]).length;
  const form=formDialog(row?"발주서 상세·수정":"발주서 작성",fields,async values=>{
    if([...form.querySelectorAll('.purchase-order-items tbody tr')].some(tr=>{const name=tr.querySelector('[name^="itemName"]').value.trim(),qty=tr.querySelector('[name^="itemQty"]').value,price=tr.querySelector('[name^="itemPrice"]').value;return (name||qty||price)&&(!name||!qty||price==="");}))throw Error("입력한 품목의 품목명, 수량, 단가를 모두 입력해 주세요.");
    const items=[...form.querySelectorAll('.purchase-order-items tbody tr')].map(tr=>{
      const get=prefix=>tr.querySelector('[name^="'+prefix+'"]')?.value.trim()||"";
      return {name:get("itemName"),spec:get("itemSpec"),unit:get("itemUnit"),qty:Number(get("itemQty")),price:Number(get("itemPrice")),tax:get("itemTax")};
    }).filter(item=>item.name);
    if(!items.length)throw Error("품목을 한 개 이상 입력해 주세요.");
    if(items.some(item=>!Number.isFinite(item.qty)||item.qty<=0||item.qty>1e6||Math.abs(Math.round(item.qty*1000)-item.qty*1000)>1e-7||!Number.isInteger(item.price)||item.price<0||item.price>1e9))throw Error("품목 수량과 단가를 확인해 주세요.");
    if(officeRows("purchaseOrder").some(x=>x.id!==id&&x.name===values.number.trim()))throw Error("이미 사용 중인 발주번호입니다.");
    const record={id:row?.id||crypto.randomUUID(),type:"purchaseOrder",name:values.number.trim(),date:values.date,dueDate:values.dueDate,supplier:values.supplier.trim(),contact:values.contact.trim(),address:values.address.trim(),note:values.note.trim(),status:values.status,items};
    const pdf=await purchaseOrderPdf(record);
    await commit({...store,officeRecords:[...(store.officeRecords||[]).filter(x=>x.id!==id),record]});
    savePurchaseOrderPdf(pdf,record);
  },"저장","발주서를 저장하고 PDF 다운로드를 시작했습니다.");
  function update(){let supply=0,vat=0;for(const tr of form.querySelectorAll('.purchase-order-items tbody tr')){const qty=Number(tr.querySelector('[name^="itemQty"]').value),price=Number(tr.querySelector('[name^="itemPrice"]').value),valid=qty>0&&tr.querySelector('[name^="itemPrice"]').value!==''&&Number.isFinite(price);const amount=valid?Math.round(qty*price):0;tr.querySelector('[data-po-amount]').textContent=valid?won(amount):'—';supply+=amount;if(tr.querySelector('[name^="itemTax"]').value==='과세')vat+=Math.round(amount/10);}form.querySelector('[data-po-total]').textContent='공급가액 '+won(supply)+' · 부가세 '+won(vat)+' · 합계 '+won(supply+vat);}
  form.addEventListener('input',event=>{
    if(event.target.name==='purchaseLaps'){
      const laps=Number(event.target.value),rows=[...form.querySelectorAll('[data-recipe-base]')];
      if(laps>0&&laps<=999&&rows.every(tr=>{const amount=Number(tr.dataset.recipeBase)*laps,qty=tr.dataset.recipeBoxes==='1'?Math.ceil(amount-1e-9):roundTo(amount,3);return qty>0&&qty<=1000000;})){
        rows.forEach(tr=>{tr.querySelector('[name^="itemQty"]').value=tr.dataset.recipeBoxes==='1'?Math.ceil(Number(tr.dataset.recipeBase)*laps-1e-9):roundTo(Number(tr.dataset.recipeBase)*laps,3);});
        if(rows.length)form.querySelector('[data-recipe-notice]').textContent=laps+'바퀴 기준으로 수량을 변경했습니다. 박스 수량은 올림됩니다.';
      }else if(rows.length){form.querySelector('[data-recipe-notice]').textContent='바퀴 수에 따른 품목 수량을 확인해 주세요.';}
    }
    update();
  });form.addEventListener('change',event=>{
    if(event.target.name==='purchaseRecipe'&&event.target.value){
      const recipe=officeRows('recipes').find(item=>item.id===event.target.value);
      const cycles=recipe?.cycleLines||[],materials=recipe?.materials||[],laps=Number(form.elements.purchaseLaps.value);
      const notice=form.querySelector('[data-recipe-notice]'),tbody=form.querySelector('.purchase-order-items tbody');
      if(!(laps>0&&laps<=999)){notice.textContent='바퀴 수는 0보다 크고 999 이하로 입력해 주세요.';event.target.value='';return;}
      const aliases={"구운캐슈넛":"구운캐슈너트","스톤초코락":"스톤초코볼","해바라기씨":"해바라기씨(불가리아)","땅콩분태":"볶음땅콩분태"};
      const source=cycles.length?cycles:materials;
      const items=source.map(item=>{
        const name=aliases[item.name]||item.name;
        const match=activeBulkMaterials().find(material=>costName(material.name)===costName(name));
        const boxKg=Number(match?.boxKg)||Number(item.packKg)*Number(item.perBox)||0;
        const kg=cycles.length?item.packs*item.packKg*(recipe.cycleTurns||4):item.grams/1000;
        const boxes=boxKg>0,base=boxes?kg/boxKg:kg;
        const value=cycles.length?base*laps:base;
        const price=match&&Number.isFinite(Number(match.price))?Math.round(Number(match.price)*(boxes?boxKg:1)):'';
        return {name:match?.name||item.name,spec:boxes?boxKg+'kg':'',unit:boxes?'박스':'kg',base:cycles.length?base:undefined,boxes,qty:boxes?Math.ceil(value-1e-9):roundTo(value,3),price,tax:match?.tax||'과세'};
      });
      if(!items.length){notice.textContent='이 레시피에 등록된 원재료가 없습니다.';event.target.value='';return;}
      if(items.some(item=>!item.qty||item.qty>1000000)){notice.textContent='레시피의 원재료 수량을 확인해 주세요.';event.target.value='';return;}
      const emptyRows=[...tbody.rows].filter(tr=>!tr.querySelector('[name^="itemName"]').value.trim()&&!tr.querySelector('[name^="itemQty"]').value&&!tr.querySelector('[name^="itemPrice"]').value);
      if(tbody.rows.length-emptyRows.length+items.length>50){notice.textContent='발주 품목은 최대 50개까지 추가할 수 있습니다.';event.target.value='';return;}
      emptyRows.forEach(tr=>tr.remove());
      tbody.querySelectorAll('[data-recipe-base]').forEach(tr=>tr.removeAttribute('data-recipe-base'));
      items.forEach(item=>{tbody.insertAdjacentHTML('beforeend',line(item,next++));if(cycles.length){tbody.lastElementChild.dataset.recipeBase=item.base;tbody.lastElementChild.dataset.recipeBoxes=item.boxes?'1':'0';}});
      notice.textContent=recipe.name+' · '+(cycles.length?laps+'바퀴 기준':'한 바퀴 기준이 없어 재료·배합량')+'으로 '+items.length+'개 품목을 추가했습니다. 박스 수량은 올림됩니다. 규격과 단가를 확인해 주세요.';
      event.target.value='';
    }
    update();
  });
  form.addEventListener('click',event=>{if(event.target.closest('[data-po-add]')){if(form.querySelectorAll('.purchase-order-items tbody tr').length>=50)return;form.querySelector('.purchase-order-items tbody').insertAdjacentHTML('beforeend',line({},next++));update();}const remove=event.target.closest('[data-po-remove]');if(remove){remove.closest('tr').remove();update();}});
  update();
}
async function officeAction(action,item) {
  if(action==="purchase-pdf"){
    const row=officeRows("purchaseOrder").find(entry=>entry.id===item.dataset.id);
    if(!row)return notify("발주서를 찾을 수 없습니다.");
    const preview=window.open('about:blank','_blank');
    if(!preview)return notify("PDF를 열 수 없습니다. 브라우저의 팝업 허용 설정을 확인해 주세요.");
    try{const pdf=await purchaseOrderPdf(row);preview.location.href=URL.createObjectURL(pdf);}
    catch(error){preview.close();notify("PDF를 만들 수 없습니다: "+error.message);}
    return;
  }
  if(action==="purchase-order")return editPurchaseOrder(item.dataset.id);
  if(action==="recipe-purchase-order")return editPurchaseOrder(undefined,true);
  if(action==="edit")return editOfficeRecord(item.dataset.type,item.dataset.id);
  if(action==="remove"){
    const id=item.dataset.id;
    const row=officeRows(item.dataset.type).find(entry=>entry.id===id);
    if(row)formDialog("기록 삭제",'<p class="wide">'+esc(row.name)+' 기록을 삭제합니다.</p>',
      ()=>commit({...store,officeRecords:store.officeRecords.filter(entry=>entry.id!==id)}),"삭제","기록을 삭제했습니다.");
    return;
  }
  if(action==="apply-matches"){
    const rules=new Map(officeRows("matches").map(row=>[row.name,row.detail]));
    const products=new Map(store.products.map(product=>[product.sku,product]));
    const orders=store.orders.map(o=>{
      const product=!o.sku&&products.get(rules.get(o.marketSku));
      return product?{...o,sku:product.sku,cost:product.cost}:o;
    });
    const count=orders.filter((o,i)=>o!==store.orders[i]).length;
    if(!count)return notify("적용할 미매칭 주문이 없습니다.");
    await commit({...store,orders});
    notify(count+"건에 상품을 연결했습니다.");
    return;
  }
  if(action==="stock"){
    if(ledgerActive())return notify("재고 원장 사용 중에는 출고 시 자동으로 차감됩니다.");
    const id=page(),ids=selectedWorkflowIds();
    const eligible=o=>ids.has(o.id)&&officeOrderViews[id](o);
    const count=store.orders.filter(eligible).length;
    if(!count)return notify("주문을 선택해 주세요.");
    formDialog(officeLabels[id],'<p class="wide">'+count+'건의 재고 반영 상태를 변경합니다.</p>',
      ()=>commit({...store,orders:store.orders.map(o=>eligible(o)?{...o,stockOverride:id==="deduct"}:o)}),"변경");
    return;
  }
  if(action==="columns"){
    formDialog("주문수집 열설정",collectionColumns.map((label,i)=>'<label class="check"><input type="checkbox" name="col'+i+'"'+
      ((store.collectionColumns||collectionColumns).includes(label)?" checked":"")+'> '+label+'</label>').join(""),
      values=>commit({...store,collectionColumns:collectionColumns.filter((_,i)=>values["col"+i]==="on")}));
    return;
  }
  if(action==="download"){
    const id=page(),data=officeReport(id);
    if(!data.rows.length)return notify("내려받을 내역이 없습니다.");
    download(officeLabels[id]+"_"+day()+".xlsx",[data.labels,...data.rows]);
    return;
  }
  if(action==="privacy"){
    formDialog("고객명·배송메모 폐기",
      '<label>종료일<input name="end" type="date" max="'+day()+'" required></label>'+field("확인 문구 ‘폐기’","confirm","",false,0,true),
      async values=>{
        if(values.confirm!=="폐기")throw Error("확인 문구를 입력해 주세요.");
        await commit({...store,orders:store.orders.map(o=>{
          if(o.date>values.end||!["발송완료","취소","반품"].includes(o.status)||(store.flowVersion===2&&o.flow==="취소요청"))return o;
          const {customer,deliveryMemo,receiver,...order}=o;
          return order;
        })});
      },"폐기","선택 기간의 고객명과 배송메모를 폐기했습니다.");
    return;
  }
  if(action==="support"){location.hash="support";return editOfficeRecord("support");}
  if(action==="sidebar"){
    compactSidebar=!compactSidebar;
    try {sessionStorage.setItem("office-sidebar",compactSidebar?"hidden":"shown");} catch {}
    render();
    return;
  }
  if(action==="print-page"){try{window.print();}catch{notify("이 화면에서는 인쇄를 열 수 없습니다.");}return;}
  if(action==="workspace-close"){
    openOfficePages.clear();
    workspaceLayout="";
    location.hash="home";
    render();
    return;
  }
  if(action.startsWith("workspace-layout-")){
    workspaceLayout=action.substring("workspace-layout-".length);
    render();
    return;
  }
  if(action==="clear-export"){
    notify("엑셀 파일은 조회할 때 생성되며 저장된 임시 파일이 없습니다.");
    return;
  }
}
function officeWorkspace() {
  if(!workspaceLayout)return "";
  return '<nav class="office-workspace '+workspaceLayout+'" aria-label="열린 작업">'+
    [...openOfficePages].map(id=>officeLink(id,officeLabels[id]||tabs[id]?.[0]||tasks[id]?.[0])).join("")+'</nav>';
}
$("nav").addEventListener("click",event=>{
  const selected=event.target.closest("details");
  if(event.target.closest("summary"))for(const details of $("nav").querySelectorAll("details[open]")){
    if(details!==selected&&!details.contains(selected))details.open=false;
  }
  if(event.target.closest("a,button")&&selected)for(const details of $("nav").querySelectorAll("details[open]"))details.open=false;
});
document.addEventListener("click",event=>{
  if(!event.target.closest("#nav"))for(const details of $("nav").querySelectorAll("details[open]"))details.open=false;
});
$("nav").addEventListener("keydown",event=>{
  if(event.key!=="Escape")return;
  const details=event.target.closest("details");
  if(details){details.open=false;details.querySelector("summary").focus();}
});
$("content").addEventListener("input",event=>{
  if(event.target.id==="office-order-query")$("office-order-results").innerHTML=orderTable(officeOrderRows(page(),event.target.value),true);
});
$("content").addEventListener("change",event=>{
  const target=event.target;
  if(target.id==="schedule-month"&&/^\d{4}-\d{2}$/.test(target.value)){scheduleMonth=target.value;render();return;}
  if(target.id==="statement-file"){const file=target.files[0];target.value="";if(file)void readStatementFile(file);}
});
function updateStatementDraft(event){
  const target=event.target,draft=statementDraft;
  if(!draft)return;
  if(target.id==="statement-date")draft.date=target.value;
  else if(target.id==="statement-supplier")draft.supplier=target.value;
  else if(target.id==="statement-text")draft.text=target.value;
  else if(target.dataset.statementRow!==undefined){
    const row=draft.rows[Number(target.dataset.statementRow)],field=target.dataset.statementField;
    if(!row)return;
    row[field]=field==="use"?target.checked:target.value;
    if(field==="target"&&event.type==="change"){row.use=Boolean(row.target);render();return;}
    if(field==="use"||field==="target"){const button=$("content").querySelector('[data-action="statement-apply"]');
      const n=draft.rows.filter(r=>r.use&&r.target).length;button.disabled=!n;button.textContent="재고에 반영 ("+n+"건)";}
  }
}
$("content").addEventListener("input",updateStatementDraft);
$("content").addEventListener("change",updateStatementDraft);
if(location.hostname==="127.0.0.1"||location.hostname==="localhost"){demo=true;demoStores=makeDemoStores();}
render();
try{
  const saved=localStorage.getItem(lastPageKey);
  if(location.hash.length<=1&&saved){history.replaceState(null,"","#"+saved);if(page()==="home"&&saved!=="home")history.replaceState(null,"","#home");}
}catch{}
rememberPage();
$("logout")?.addEventListener("click",async()=>{try{await fetch("./api/logout",{method:"POST"});}catch{}location.reload();});
(async()=>{
  // 로그인한 계정의 사업자를 먼저 알아 와서 그 사업자로 시작합니다.
  try{
    const response=await fetch("./api/me",{cache:"no-store"});
    if(response.status===401){location.reload();return;}
    const me=response.ok?await response.json():null;
    if(me&&Object.hasOwn(defaultNames,me.business)){allowedBusiness=me.business;business=me.business;}
  }catch{}
  await load();
})().catch(error=>{
  $("content").innerHTML='<div class="note">'+esc(error.message)+' '+btn("다시 시도","retry")+'</div>';
  $("connection").textContent="연결 확인 필요";
  $("active-business").textContent="사업자 확인 필요";
});

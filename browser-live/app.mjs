import {feeds,decode,fresh,age,convert,fxValid,rank} from './market.mjs';
const $=id=>document.getElementById(id);
let asset='BTC',paused=false,fx=null,fxError='',sequence=0;
const quotes=new Map(),connections=new Map();
const fmt=(v,c)=>v===null||!Number.isFinite(v)?'—':new Intl.NumberFormat('en-US',{style:'currency',currency:c,maximumFractionDigits:2}).format(v);
const pct=v=>(v>0?'+':'')+v.toFixed(3)+'%';
const num=v=>v===null?'—':v.toFixed(8).replace(/0+$/,'').replace(/\.$/,'');
const key=(v,p)=>v+'|'+p;
function connect(venue){
  if(paused)return;
  const f=feeds[venue],old=connections.get(venue);
  const state={status:'Connecting',ws:null,poll:null,retry:null,last:0,attempt:(old?.attempt||0)+1,pending:new Map()};
  connections.set(venue,state);
  const ws=new WebSocket(f.url);state.ws=ws;
  const active=()=>connections.get(venue)===state&&!paused;
  const send=m=>{if(ws.readyState===WebSocket.OPEN)ws.send(JSON.stringify(m));};
  const poll=()=>{const now=Date.now();for(const [id,t] of state.pending)if(now-t>15000)state.pending.delete(id);
    for(const m of f.poll(sequence+=2)){state.pending.set(m.requestId,now);send(m);}};
  ws.onopen=()=>{if(!active())return;state.status='Awaiting quotes';state.attempt=0;f.subscribe().forEach(send);if(f.poll){poll();state.poll=setInterval(poll,4000);}};
  ws.onmessage=e=>{if(!active())return;try{
    const m=JSON.parse(e.data);
    if(m.event==='bts:request_reconnect'){ws.close();return;}
    if(f.poll){const sent=state.pending.get(m.requestId);if(!sent||Date.now()-sent>10000)return;state.pending.delete(m.requestId);}
    for(const q of decode(venue,m)){const k=key(venue,q.market),prev=quotes.get(k);if(q.sourceTime&&prev?.sourceTime&&q.sourceTime<prev.sourceTime)continue;quotes.set(k,q);state.last=Date.now();state.status='Receiving';}
  }catch{/* malformed data never becomes a price */}};
  ws.onerror=()=>{if(active())state.status='Connection error';};
  ws.onclose=()=>{clearInterval(state.poll);if(!active())return;state.status='Reconnecting';for(const p of f.markets)quotes.delete(key(venue,p));state.retry=setTimeout(()=>connect(venue),Math.min(30000,1000*2**Math.min(state.attempt,5)));};
}
async function refreshFX(){try{const r=await fetch('https://api.frankfurter.dev/v1/latest?base=EUR&symbols=USD',{signal:AbortSignal.timeout(10000)});if(!r.ok)throw Error();const d=await r.json();const candidate={usd:Number(d.rates.USD),date:d.date};if(!fxValid(candidate))throw Error();fx=candidate;fxError='';}catch{fxError='FX unavailable or expired';}}
function render(){
  const now=Date.now(),cc=$('currency').value,filter=$('market').value,fee=Math.max(0,Math.min(5,Number($('fee').value)||0));
  $('clock').textContent=new Date(now).toLocaleTimeString()+' local';
  const selected=Object.entries(feeds).flatMap(([venue,f])=>f.markets.filter(p=>p.startsWith(asset)&&(filter==='all'||p.endsWith(filter))).map(market=>({venue,market,q:quotes.get(key(venue,market))})));
  const valid=selected.map(x=>x.q).filter(q=>q&&fresh(q,now)&&!paused);
  const normalized=valid.map(q=>({...q,b:convert(q.bid,q.currency,cc,fx,now),a:convert(q.ask,q.currency,cc,fx,now)})).filter(q=>q.b!==null&&q.a!==null);
  const low=normalized.reduce((a,b)=>!a||b.a<a.a?b:a,null),high=normalized.reduce((a,b)=>!a||b.b>a.b?b:a,null);
  $('low').textContent=fmt(low?.a??null,cc);$('high').textContent=fmt(high?.b??null,cc);
  $('lowVenue').textContent=low?low.venue+' · '+low.market:'No fresh comparable quote';$('highVenue').textContent=high?high.venue+' · '+high.market:'No fresh comparable quote';
  const routes=rank(valid,asset,cc,fx,fee,now),best=routes[0];
  $('spread').textContent=best?pct(best.gross):'—';$('spread').className=best?(best.gross>0?'positive':'negative'):'';
  $('route').textContent=best?best.buy.venue+' → '+best.sell.venue+(best.crossCurrency?' · FX indicative':''):'No comparable venues';
  const fxOK=fxValid(fx,now);$('fx').textContent=fxOK?'€1 = $'+fx.usd.toFixed(5):'—';$('fxDate').textContent=fxOK?'Rate date: '+fx.date:fxError||'Waiting for FX';
  $('connection').textContent=paused?'Paused':valid.length?valid.length+' fresh '+asset+' markets':'Waiting for live quotes';
  const row=({venue,market,q})=>{const isFresh=q&&fresh(q,now)&&!paused,c=market.slice(4),mid=q?(q.bid+q.ask)/2:null;
    const val=(v,t)=>q?fmt(convert(v,c,t,fx,now),t):'—';
    const rate=t=>{const v=convert(1,c,t,fx,now);return v===null?'—':v.toFixed(5);};
    return '<tr class="'+(isFresh?'':'muted')+'"><td><b>'+venue+'</b><small>'+feeds[venue].region+'</small></td><td>'+market+'</td><td>'+fmt(q?.bid??null,c)+'</td><td>'+fmt(q?.ask??null,c)+'</td><td>'+val(mid,'USD')+'</td><td>'+val(mid,'EUR')+'</td><td>'+rate('USD')+'</td><td>'+rate('EUR')+'</td><td class="'+(isFresh?'positive':'stale')+'">'+(q?(paused?'Paused':(age(q,now)/1000).toFixed(1)+'s'+(isFresh?'':' · stale')):'Waiting')+'</td></tr>';};
  $('quotes').innerHTML=selected.map(row).join('');
  $('notice').textContent=paused?'Paused. Previously received prices are not ranked.':valid.length?'Live quotes received directly from exchanges. Unavailable and stale markets do not influence spreads.':'No fresh prices yet. Check feed health; your network or region may block an exchange.';
  $('routes').innerHTML=routes.length?routes.slice(0,12).map(r=>'<tr><td>'+r.buy.venue+' · '+r.buy.market+'</td><td>'+r.sell.venue+' · '+r.sell.market+'</td><td class="'+(r.gross>0?'positive':'negative')+'">'+pct(r.gross)+'</td><td class="'+(r.net>0?'positive':'negative')+'">'+pct(r.net)+'</td><td>'+num(r.qty)+' '+asset+'</td><td>'+(r.crossCurrency?'Reference FX':'Same currency')+'</td></tr>').join(''):'<tr><td colspan="6">Waiting for two fresh exchanges in comparable currency.</td></tr>';
  $('feeds').innerHTML=Object.entries(feeds).map(([name,f])=>{const s=connections.get(name),count=f.markets.filter(p=>{const q=quotes.get(key(name,p));return q&&fresh(q,now)&&!paused;}).length;return '<div class="feed"><b>'+name+'</b><small class="'+(count?'positive':'muted')+'">'+(paused?'Paused':(count?count+'/'+f.markets.length+' fresh':s?.status==='Receiving'?'No fresh quotes':s?.status||'Connecting'))+'</small></div>';}).join('');
}
document.querySelectorAll('[data-asset]').forEach(b=>b.addEventListener('click',()=>{asset=b.dataset.asset;document.querySelectorAll('[data-asset]').forEach(x=>x.setAttribute('aria-pressed',String(x===b)));render();}));
for(const id of ['currency','market','fee'])$(id).addEventListener('input',render);
$('pause').addEventListener('click',()=>{paused=!paused;$('pause').textContent=paused?'Resume feeds':'Pause feeds';if(paused){for(const s of connections.values()){clearInterval(s.poll);clearTimeout(s.retry);s.ws.close();}}else{quotes.clear();Object.keys(feeds).forEach(connect);refreshFX();}render();});
Object.keys(feeds).forEach(connect);refreshFX();setInterval(refreshFX,300000);setInterval(render,1000);render();

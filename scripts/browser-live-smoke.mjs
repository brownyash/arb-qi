import {feeds,decode,fresh} from '../browser-live/market.mjs';
const quotes=new Map();
let seq=0;
const sessions=Object.entries(feeds).map(([venue,f])=>new Promise(resolve=>{
 let ws,poll,timer;let done=false;
 const finish=()=>{if(done)return;done=true;clearInterval(poll);clearTimeout(timer);ws?.close();resolve();};
 try{
  ws=new WebSocket(f.url);
  ws.onopen=()=>{const send=x=>ws.send(JSON.stringify(x));f.subscribe().forEach(send);if(f.poll){const ask=()=>f.poll(seq+=2).forEach(send);ask();poll=setInterval(ask,4000);}};
  ws.onmessage=e=>{try{for(const q of decode(venue,JSON.parse(e.data))){if(fresh(q))quotes.set(venue+'|'+q.market,q);}}catch{}};
  ws.onerror=()=>console.log(venue+' connection error');ws.onclose=finish;
  timer=setTimeout(finish,20000);
 }catch{finish();}
}));
await Promise.all(sessions);
for(const q of quotes.values())console.log(q.venue,q.market,'bid',q.bid,'ask',q.ask,'received',new Date(q.received).toISOString());
for(const asset of ['BTC','ETH']){
 const n=new Set([...quotes.values()].filter(q=>q.asset===asset).map(q=>q.venue)).size;
 console.log(asset+': '+n+' distinct venues');if(n<2)process.exitCode=1;
}

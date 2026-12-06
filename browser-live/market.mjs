export const pairs = ['BTC-USD','BTC-EUR','ETH-USD','ETH-EUR'];
export const feeds = {
  Kraken: {region:'Global',url:'wss://ws.kraken.com/v2',markets:pairs,
    subscribe:()=>[{method:'subscribe',params:{channel:'ticker',symbol:pairs.map(p=>p.replace('-','/')),event_trigger:'bbo',snapshot:true}}]},
  Coinbase: {region:'United States',url:'wss://ws-feed.exchange.coinbase.com',markets:pairs,
    subscribe:()=>[{type:'subscribe',product_ids:pairs,channels:['ticker','heartbeat']}]},
  Bitstamp: {region:'Europe',url:'wss://ws.bitstamp.net',markets:pairs,
    subscribe:()=>pairs.map(p=>({event:'bts:subscribe',data:{channel:'order_book_'+p.replace('-','').toLowerCase()}}))},
  Bitvavo: {region:'Netherlands',url:'wss://ws.bitvavo.com/v2',markets:['BTC-EUR','ETH-EUR'],
    subscribe:()=>[],poll:(id)=>['BTC-EUR','ETH-EUR'].map((market,i)=>({action:'getTickerBook',requestId:id+i,market}))}
};
const positive=x=>Number.isFinite(Number(x))&&Number(x)>0;
export function decode(venue,m,received=Date.now()){
  let rows=[];
  if(venue==='Kraken'&&m.channel==='ticker') rows=(m.data||[]).map(d=>[d.symbol?.replace('/','-'),d.bid,d.ask,d.bid_qty,d.ask_qty,Date.parse(d.timestamp)]);
  if(venue==='Coinbase'&&m.type==='ticker') rows=[[m.product_id,m.best_bid,m.best_ask,m.best_bid_size,m.best_ask_size,Date.parse(m.time)]];
  if(venue==='Bitstamp'&&m.event==='data'&&m.channel?.startsWith('order_book_')){
    const market=pairs.find(p=>'order_book_'+p.replace('-','').toLowerCase()===m.channel);
    const d=m.data||{};rows=[[market,d.bids?.[0]?.[0],d.asks?.[0]?.[0],d.bids?.[0]?.[1],d.asks?.[0]?.[1],d.microtimestamp?Number(d.microtimestamp)/1000:Number(d.timestamp)*1000]];
  }
  if(venue==='Bitvavo'&&m.action==='getTickerBook'&&m.response){
    const d=m.response;rows=[[d.market,d.bid,d.ask,d.bidSize,d.askSize,NaN]];
  }
  return rows.filter(([p,b,a])=>feeds[venue].markets.includes(p)&&positive(b)&&positive(a)&&Number(b)<=Number(a)).map(([market,bid,ask,bidSize,askSize,time])=>({venue,market,asset:market.slice(0,3),currency:market.slice(4),bid:Number(bid),ask:Number(ask),bidSize:positive(bidSize)?Number(bidSize):null,askSize:positive(askSize)?Number(askSize):null,sourceTime:Number.isFinite(time)&&time>0?time:null,received}));
}
export function age(q,now=Date.now()){return Math.max(0,now-q.received,q.sourceTime===null?0:now-q.sourceTime);}
export function fresh(q,now=Date.now()){return age(q,now)<=15000&&(q.sourceTime===null||q.sourceTime<=now+5000);}
export function fxValid(fx,now=Date.now()){return !!fx&&positive(fx.usd)&&Number.isFinite(Date.parse(fx.date))&&now-Date.parse(fx.date)<=5*86400000&&Date.parse(fx.date)<=now;}
export function convert(value,from,to,fx,now=Date.now()){
  if(from===to)return value;
  if(!fxValid(fx,now))return null;
  return from==='EUR'?value*fx.usd:value/fx.usd;
}
export function rank(quotes,asset,currency,fx,fee=0.25,now=Date.now()){
  const valid=quotes.filter(q=>q.asset===asset&&fresh(q,now)).map(q=>({...q,b:convert(q.bid,q.currency,currency,fx,now),a:convert(q.ask,q.currency,currency,fx,now)})).filter(q=>q.b!==null&&q.a!==null);
  const routes=[];
  for(const buy of valid)for(const sell of valid){
    if(buy.venue===sell.venue)continue;
    const gross=(sell.b/buy.a-1)*100;
    const net=(sell.b*(1-fee/100)/(buy.a*(1+fee/100))-1)*100;
    routes.push({buy,sell,gross,net,crossCurrency:buy.currency!==sell.currency,qty:buy.askSize!==null&&sell.bidSize!==null?Math.min(buy.askSize,sell.bidSize):null});
  }
  return routes.sort((a,b)=>b.gross-a.gross);
}

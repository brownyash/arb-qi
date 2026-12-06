import test from 'node:test';
import assert from 'node:assert/strict';
import {decode,rank,convert,fresh} from '../browser-live/market.mjs';
const now=Date.now(),iso=new Date(now).toISOString(),fx={usd:1.2,date:iso.slice(0,10)};
const k=decode('Kraken',{channel:'ticker',data:[{symbol:'BTC/USD',bid:99,ask:100,bid_qty:2,ask_qty:1,timestamp:iso}]},now)[0];
const c=decode('Coinbase',{type:'ticker',product_id:'BTC-USD',best_bid:'102',best_ask:'103',best_bid_size:'0.5',time:iso},now)[0];
test('parses public feeds and ignores invalid values',()=>{
 assert.equal(k.ask,100);assert.equal(c.bid,102);
 assert.equal(decode('Bitstamp',{event:'data',channel:'order_book_ethusd',data:{bids:[['100','2']],asks:[['101','3']],microtimestamp:now*1000}},now)[0].askSize,3);
 assert.equal(decode('Bitvavo',{action:'getTickerBook',response:{market:'ETH-EUR',bid:'100',ask:'101',bidSize:'4',askSize:'5'}},now)[0].bidSize,4);
 assert.equal(decode('Kraken',{channel:'ticker',data:[{symbol:'BTC/USD',bid:102,ask:100}]}).length,0);
});
test('ranks distinct venues; fee and depth quantity correct',()=>{
 const r=rank([k,c],'BTC','USD',fx,.25,now)[0];
 assert.ok(Math.abs(r.gross-2)<1e-9);assert.ok(r.net<r.gross);assert.equal(r.qty,.5);
 assert.equal(rank([k],'BTC','USD',fx,.25,now).length,0);
});
test('expired or future quotes and missing FX never rank',()=>{
 assert.equal(fresh({...k,received:now-16000},now),false);
 assert.equal(fresh({...k,sourceTime:now+6000},now),false);
 assert.equal(rank([{...k,received:now-16000},c],'BTC','USD',fx,0,now).length,0);
 assert.equal(convert(100,'EUR','USD',null,now),null);
 assert.equal(convert(100,'EUR','USD',fx,now),120);
});

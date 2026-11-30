/* Market Council add-on 26 (30 Nov 2026): RESEARCH > BIG HIT TRACKER. Small drug companies with a final-stage trial
   result due soon, and the full results record, failures included (state/bighit.json, built nightly by
   ops/engine/bighit.py, plain code). Paper only: this screen has no buy or sell tickets. */
(function(){
"use strict";
var M=window.MCX,MC=window.MC;if(!M||!MC)return;var esc=MC.esc,$=MC.$,DOT=" "+String.fromCharCode(183)+" ";
M.extra.bighit="state/bighit.json";
var css=document.createElement("style");css.textContent=
".p26i{border-top:1px solid var(--bd);padding:10px 0;font-size:13px;line-height:1.45;overflow-wrap:anywhere}.p26i:first-child{border-top:0}.p26m{font-size:12px;color:var(--dim);margin-top:3px;line-height:1.4}"+
".p26i a{color:var(--tx)}.p26k{display:inline-block;font-size:10px;letter-spacing:.04em;border:1px solid var(--bd);border-radius:3px;padding:1px 5px;margin-left:6px;color:var(--dim)}"+
".p26k.up{color:var(--ok,#3c9);border-color:currentColor}.p26k.dn{color:var(--wn,#e85);border-color:currentColor}";
document.head.appendChild(css);
var MON=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
function day(s){var p=String(s||"").split("-");return p.length===3?Number(p[2])+" "+MON[Number(p[1])-1]+" "+Number(p[0]):esc(s||"");}
function pct(x){return x==null?"-":(x>=0?"+":"")+(100*x).toFixed(1)+"%";}
function usd(x){return x==null?"-":x>=1e9?"$"+(x/1e9).toFixed(1)+"bn":x>=1e6?"$"+(x/1e6).toFixed(1)+"m":"$"+Math.round(x/1e3)+"k";}
function px(x){return x==null?"-":"$"+Number(x).toFixed(2);}
function name(c){return String(c.name||"").replace(/ (Class [A-Z] )?(Common|Ordinary|American Deposit).*$/i,"");}
function trials(c){return (c.trials||[]).map(function(t){return '<div class="p26m"><a href="https://clinicaltrials.gov/study/'+encodeURIComponent(t.nct)+'" target="_blank" rel="noopener">'+esc(t.title)+'</a></div>';}).join("");}
function head(c,tag,cls){return '<b>'+esc(c.ticker)+'</b> '+esc(name(c))+'<span class="p26k '+(cls||"")+'">'+esc(tag)+'</span>';}
function waiting(c){var w=c.window||{},l=c.last||{};
return '<div class="p26i">'+head(c,c.delayed?"DELAYED":"WAITING")+'<div style="margin-top:4px">'+(String(w.from)<=new Date().toISOString().slice(0,10)?"Result possible now, until ":"Result possible "+day(w.from)+" to ")+day(w.to)+' (estimate)</div>'+
(c.delayed?'<div class="p26m">First estimate: '+day((c.first_window||{}).from)+" to "+day((c.first_window||{}).to)+'</div>':"")+(c.possible?'<div class="p26m" style="color:var(--tx)">Possible result, not clear ('+day(c.possible.date)+"): "+esc(c.possible.title)+'</div>':"")+trials(c)+
'<div class="p26m">'+esc((c.cash||{}).text||"Cash: not known")+'</div><div class="p26m">Listed '+day(c.listed)+" at "+px(c.price_listed)+" (close of "+day(c.price_day)+")"+(c.price_listed_adj&&Math.abs(c.price_listed_adj/c.price_listed-1)>0.01?", "+px(c.price_listed_adj)+" after a share split or similar change":"")+DOT+"last close "+px(l.price)+" ("+day(l.day)+')</div>'+
'<div class="p26m">When listed: worth '+usd(c.cap)+DOT+usd(c.traded)+" of shares traded that day"+(c.traded<5e6?" (thin: buying and selling can cost a lot)":"")+'</div></div>';}
function closed(c){var r=c.result,x=c.reaction,w=r?r.wording:"",tag=r?(w==="positive"?"HEADLINE: POSITIVE":w==="negative"?"HEADLINE: NEGATIVE":w==="mixed"?"HEADLINE: MIXED":"RESULT OUT"):c.status==="stopped"?"TRIAL STOPPED":String(c.status||"").toUpperCase();
var url=r&&String(r.url||"").indexOf("https://www.nasdaq.com/")===0?r.url:"";
var h='<div class="p26i">'+head(c,tag,w==="positive"?"up":w==="negative"||c.status==="stopped"?"dn":"");
if(r)h+='<div style="margin-top:4px">'+(url?'<a href="'+esc(url)+'" target="_blank" rel="noopener">'+esc(r.title)+'</a>':esc(r.title))+'</div><div class="p26m">Headline of '+day(r.date)+'. Read by word rules, not checked.</div>';
if(x)h+='<div class="p26m">'+day(x.day)+": "+pct(x.move)+" in the day, from "+px(x.before)+" to "+px(x.close)+". Already "+pct(x.at_open)+" at the open; "+pct(x.after_open)+' from the open to the close.</div>';
else if(r)h+='<div class="p26m">Price move: recorded once two trading days are in.</div>';
if(c.note)h+='<div class="p26m">'+esc(c.note)+'</div>';
return h+trials(c)+'<div class="p26m">Listed '+day(c.listed)+" at "+px(c.price_listed)+DOT+"closed "+day(c.closed)+'</div></div>';}
function paint(){var el=$("v-bighit");if(!el)return;var d=(M.X||{}).bighit;
if(!d||!d.cases){el.innerHTML=M.blk("BIG HIT TRACKER",'<span class="stg paper">PAPER ONLY</span>','<div class="p26m">The first list has not been built yet. It is built every weekday night after the US market closes.</div>',"");return;}
var s=d.summary||{},b=s.by_status||{},wd=s.wording||{},wait=d.cases.filter(function(c){return c.status==="waiting";}),done=d.cases.filter(function(c){return c.status!=="waiting";});
wait.sort(function(p,q){return p.window.from<q.window.from?-1:p.window.from>q.window.from?1:p.ticker<q.ticker?-1:1;});
done.sort(function(p,q){return String(p.closed)<String(q.closed)?1:-1;});
var h=M.blk("BIG HIT TRACKER",'<span class="stg paper">PAPER ONLY</span>','<div style="font-size:13px;line-height:1.5">Small drug companies with a final-stage trial result due soon. One result can move a share a lot in either direction, and most of the move is often over before the market opens. <b>This is not a buy list.</b> Nobody here knows which results will be good.</div>',
M.upd(d.as_of));
h+=M.blk("BIG NEWS AHEAD",'<span class="stg paper">'+wait.length+' WAITING</span>',wait.map(waiting).join("")||'<div class="p26m">No company is waiting for a result right now.</div>',"In order of the first possible date. The order says nothing about the chance of success.");
h+=M.blk("RESULTS RECORD",'<span class="stg paper">'+(s.cases||0)+' COUNTED</span>','<div style="font-size:13px;line-height:1.5">'+(s.listed||0)+" listed so far: "+(b.waiting||0)+" waiting, "+(b.reported||0)+" reported, "+(b.stopped||0)+" stopped, "+(b["no result found"]||0)+" with no result found, "+(b["no longer listed"]||0)+' no longer listed.</div>'+
'<div class="p26m">Counted results by headline: '+(wd.positive||0)+" positive, "+(wd.negative||0)+" negative, "+(wd.mixed||0)+" mixed, "+(wd.unclear||0)+' unclear.</div><div class="p26m">'+esc(s.note||"")+'</div>'+
(s.median_move!=null?'<div style="font-size:13px;margin-top:6px">Middle result: '+pct(s.median_move)+" in the day"+DOT+pct(s.median_at_open)+" at the open"+DOT+pct(s.median_after_open)+' after the open</div>':"")+done.map(closed).join(""),
"Companies are saved before their result and never removed, so failures stay next to the winners.");
h+=M.blk("HOW IT WORKS","",'<div class="p26m">'+esc(d.method||"")+'</div>',"");
el.innerHTML=h;}
var prevRender=M.render;M.render=function(){if(prevRender)prevRender.apply(this,arguments);paint();};
var prevShow=MC.onShow;MC.onShow=function(t){if(prevShow)prevShow(t);if(t==="bighit"){M.reload();paint();}};
})();

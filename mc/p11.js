/* Market Council add-on 11: WHAT TO DO NOW. The numbered action list (BUY, SELL, SWAP, HOLD) from state/actions.json,
   worked out by plain code (ops/engine/actions.py) from the cards, the Forecaster, the order plans, the cash, the fees
   and your standing decisions; plus the two questions "What should I do with [amount] now?" and "Should I sell
   [ticker]?". A sell question about a holding and this month's money are answered at once from the file; any other
   amount goes to the inbox as a question, and the same code answers it within a few minutes. Nothing here places an
   order. */
(function(){
"use strict";
var M=window.MCX,MC=window.MC;if(!M||!MC)return;var esc=MC.esc,$=MC.$;
M.extra.acts="state/actions.json";M.extra.amsg="state/messages.json";
var API="https://api.github.com/repos/benipkun/market-council-state",DOT=String.fromCharCode(183),DASH=String.fromCharCode(8212),NL=String.fromCharCode(10);
var view=null,note="",asked=null;
function money(v){return v==null?DASH:"$"+Number(v).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});}
function pct(v){return v==null?DASH:Math.round(100*v)+"%";}
var TAG={BUY:"live",SELL:"stale",SWAP:"lvl",HOLD:"paper"};
function line(a){var s=[],f=a.forecast||{},p=a.portfolio||{},e=a.evidence||{};
if(f.tp_first!=null)s.push((f.unproven_live?"Base rate (the Forecaster is unproven live): ":"Forecaster: ")+pct(f.tp_first)+" take-profit first, "+pct(f.stop_first)+" stop first by "+esc(f.due||DASH)+(f.beat_index!=null?", "+pct(f.beat_index)+" to beat the index fund over "+esc(f.beat_over||""):""));
if(a.expected_usd!=null)s.push("Expected after fees <b style=\"color:var(--tx)\">"+(a.expected_usd<0?"-":"+")+money(Math.abs(a.expected_usd))+"</b>"+(a.index_usd!=null?" "+DOT+" same money in the index fund "+(a.index_usd<0?"-":"+")+money(Math.abs(a.index_usd)):"")+(a.if_take_profit!=null?" "+DOT+" at take-profit "+money(a.if_take_profit)+" "+DOT+" at stop "+money(a.if_stop):" "+esc(a.expected_note||"")));
if(a.type==="SWAP"&&a.why_better)s.push("Why "+esc((a.buy||{}).ticker)+" over "+esc((a.sell||{}).ticker)+": "+esc(a.why_better));
var pp=[];if(p.largest)pp.push("largest holding after"+(M.X.dec&&M.X.dec.keeps&&Object.keys(M.X.dec.keeps).length?" (apart from your conviction holding)":"")+": "+esc(p.largest.t)+" "+pct(p.largest.share));if(p.bad_year!=null&&p.bad_year_now!=null)pp.push("loss in a bad year (1 in 10) "+(100*p.bad_year).toFixed(1)+"% (now "+(100*(p.bad_year_now||0)).toFixed(1)+"%)");
if(p.share!=null&&p.cap!=null)pp.push(pct(p.share)+" of the portfolio against your "+pct(p.cap)+" limit");if(p.bad_year_at_cap!=null)pp.push("bad year "+(100*p.bad_year).toFixed(1)+"% as held, "+(100*p.bad_year_at_cap).toFixed(1)+"% at the limit");
if(p.bad_year_if_sold!=null)pp.push("bad year if sold "+(100*p.bad_year_if_sold).toFixed(1)+"%");if(pp.length&&!a.decision)s.push("Portfolio: "+pp.join(" "+DOT+" "));
if(e.text)s.push("Evidence: "+esc(e.text));
if(a.drivers&&a.drivers.length)s.push("Why this card (from the company file): "+a.drivers.map(function(d,i){var u=d.url||"";var h=/^https?:/.test(u)?u:"https://github.com/benipkun/market-council-state/blob/main/"+u;return (i+1)+". "+(u?'<a href="'+esc(h)+'" target="_blank" rel="noopener">'+esc(d.text)+'</a>':esc(d.text));}).join(" "));
(a.disagree||[]).forEach(function(d){s.push('<span style="color:var(--wn)">The parts disagree: '+esc(d)+'</span>');});
if(a.effect)s.push(esc(a.effect));(a.closest||[]).forEach(function(c){s.push("Closest idea: "+esc(c));});if(a.valid_until)s.push("Card valid until "+esc(a.valid_until)+". "+esc(a.exit_rule||""));
var flags=(a.flags||[]).map(function(x){return '<span class="stg '+(x==="unproven"?"stale":"paper")+'" style="margin-left:6px">'+esc(x.toUpperCase())+'</span>';}).join("");
return '<div class="q" style="margin-top:8px"><span class="stg '+(TAG[a.type]||"paper")+'">'+(a.n||"")+". "+a.type+'</span>'+flags+(a.head?'<div style="font-size:15px;color:var(--tx);font-weight:800;margin:4px 0;white-space:normal">'+esc(a.head)+'</div>':"")+'<div style="font-size:'+(a.head?'12px;color:var(--dim);font-weight:400':'13px;color:var(--tx);font-weight:700')+';margin:4px 0;white-space:normal">'+esc(a.line||"")+'</div>'+
s.map(function(x){return '<div class="src" style="white-space:normal">'+x+'</div>';}).join("")+fbBtns(a)+'</div>';}
/* Ben, 17 Nov 2026: Reject (gone for 14 days) or Move to bottom (last for 7 days) on every pick; Undo on a moved one */
function fbT(a){return (a.buy&&a.buy.ticker)||a.ticker;}
function fbBtns(a){var t=fbT(a);if(!t||["BUY","SELL","SWAP"].indexOf(a.type)<0)return "";var st=fbNote[t];
return '<div class="gap" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">'+(a.later?'<button class="btn sm" data-p11f="undo|'+esc(t)+'">Undo: back to its place</button>':
'<button class="btn sm" data-p11f="reject|'+esc(t)+'">Reject</button><button class="btn sm" data-p11f="later|'+esc(t)+'">Move to bottom</button>')+(st?'<span class="src">'+esc(st)+'</span>':"")+'</div>';}
var fbNote={};
function sendFb(ch,t){var tok=MC.store(MC.K.tok);if(!tok){fbNote[t]="Add your token in the Log tab first.";M.render();return;}
var ts=new Date().toISOString().replace(/[-:]/g,"").slice(0,15)+"Z",obj={kind:"pick_feedback",ticker:t,choice:ch,at:new Date().toISOString().slice(0,19)+"Z"};
fbNote[t]="Sending"+String.fromCharCode(8230);M.render();
fetch(API+"/contents/answers/pick-"+ts+"-"+t.replace(/[^A-Z0-9]/g,"")+".json",{method:"PUT",headers:{"Authorization":"Bearer "+tok,"Accept":"application/vnd.github+json","Content-Type":"application/json"},
body:JSON.stringify({message:"Market Council: "+ch+" "+t,content:btoa(JSON.stringify(obj))})}).then(function(r){
fbNote[t]=r.ok?(ch==="reject"?"Rejected. The list is redone without it in a few minutes; the cash goes to the next idea.":ch==="later"?"Moved to the bottom. The list is redone in a few minutes.":"Undone. The list is redone in a few minutes."):"Could not be sent ("+r.status+").";
if(r.ok)[90,180,300].forEach(function(x){setTimeout(M.reload,x*1000);});M.render();}).catch(function(){fbNote[t]="Could not be sent. Check your connection.";M.render();});}
document.addEventListener("click",function(e){var b=e.target.closest&&e.target.closest("[data-p11f]");if(!b)return;var p=b.getAttribute("data-p11f").split("|");
if(p[0]==="reject"&&!window.confirm("Reject "+p[1]+"? It leaves the action list for 14 days."))return;sendFb(p[0],p[1]);});
function list(acts){return (acts||[]).map(line).join("");}
function reply(){if(!asked)return "";var L=((M.X.amsg||{}).messages||[]),q=null,r=null;
L.forEach(function(m){if(m.from==="ben"&&m.text===asked.text&&m.at>=asked.at)q=m;});if(q)L.forEach(function(m){if(m.reply_to===q.id)r=m;});
if(!r)return '<div class="src gap">Asked '+esc(asked.text)+'. The answer appears here in a few minutes.</div>';
return '<div class="q gap"><b style="color:var(--tx)">'+esc(asked.text)+'</b>'+String(r.text||"").split(NL).map(function(x){return '<div class="src" style="white-space:normal">'+esc(x)+'</div>';}).join("")+'</div>';}
function box(a){var held=Object.keys(a.sell_answers||{}).sort(),inp=a.inputs||{};
return '<div class="gap" style="display:flex;flex-wrap:wrap;gap:6px;align-items:center"><span style="font-size:12.5px">What should I do with</span>'+
'<input id="p11-amt" type="text" inputmode="decimal" placeholder="amount" style="width:110px;min-height:40px"> <select id="p11-cur" style="min-height:40px"><option>HUF</option><option>USD</option></select>'+
'<button class="btn sm" data-p11="amt">now?</button></div>'+
'<div class="gap" style="display:flex;flex-wrap:wrap;gap:6px;align-items:center"><span style="font-size:12.5px">Should I sell</span><select id="p11-t" style="min-height:40px">'+held.map(function(t){return "<option>"+esc(t)+"</option>";}).join("")+'</select>'+
'<button class="btn sm" data-p11="sell">?</button>'+"</div>"+monthBox(a,inp)+
(note?'<div class="src">'+esc(note)+'</div>':"");}
function monthBox(a,inp){if(!inp.monthly_huf)return "";var m=a.month||{},h=Number(inp.monthly_huf).toLocaleString("en-US")+" HUF",st='<div class="src gap" style="white-space:normal">',now=new Date().toISOString().slice(0,7);
/* the status belongs to the month it was worked out in: on the 1st, last month's deposit must not count */
if(m.added&&String(m.on||"").slice(0,7)===now)return st+"<b>This month's "+h+" is already in your cash:</b> "+(MC.pfVisible()?"$"+Number(m.usd).toFixed(2)+" ":"")+"added on "+esc(M.sd(m.on))+". "+(((a.final||{}).lines||[]).length?"Today's list already uses it.":"Today's list buys nothing with it, so it stays as cash.")+"</div>";
return st+(a.month&&m.expected_usd==null?"<b>The app cannot check this month's "+h+" right now</b> (no exchange rate). ":"<b>This month's "+h+" has not been added yet</b>, as of the last update. ")+"It never goes in by itself. Once the dollars are in your broker, record the exact amount. If you just recorded it, wait for the next update and do not send it again."+(m.usd>0&&String(m.on||"").slice(0,7)===now&&MC.pfVisible()?" Added so far: $"+Number(m.usd).toFixed(2)+".":"")+'</div><div class="gap" style="display:flex;flex-wrap:wrap;gap:6px">'+
'<button class="btn sm" data-log="1" data-act="deposit">Record the deposit</button>'+((a.monthly_answer||[]).length&&!m.added?'<button class="btn sm" data-p11="month">Show buying ideas for it</button>':"")+"</div>";}
function finalBlk(a){var f=a.final;if(!f)return "";var ls=f.lines||[];
return '<div class="q" style="margin-top:6px;border-left:4px solid var(--ac);padding-left:10px"><div style="font-size:18px;font-weight:800;color:var(--tx)">'+esc(f.headline)+(f.stale?' <span class="stg stale">STALE</span>':"")+'</div>'+
(f.reason?'<div style="font-size:13px;margin-top:4px;white-space:normal">'+esc(f.reason)+'</div>':"")+ls.map(function(x){return '<div style="font-size:13px;margin-top:6px;white-space:normal;color:var(--tx)">'+esc(x)+'</div>';}).join("")+
(f.withdrawn||[]).map(function(x){return '<div style="font-size:13px;margin-top:6px;white-space:normal;color:var(--wn)">'+esc(x)+'</div>';}).join("")+
(f.dropped||[]).map(function(x){return '<div style="font-size:13px;margin-top:6px;white-space:normal;color:var(--wn)">'+esc(x)+'</div>';}).join("")+
(f.stale?'<div style="font-size:12px;color:var(--wn);margin-top:6px">'+esc(f.stale_note||"The last run failed its contradiction check; this is the last good answer.")+'</div>':"")+
'</div>';}
function html(){var a=M.X.acts;if(!a||!a.actions)return "";
/* old or unconfirmed data: no instruction at all, only the pause and why (p28.js works it out on the phone) */
var ps=M.paused?M.paused():"";if(ps)return M.blk("WHAT TO DO NOW",'<span class="stg stale">'+M.PAUSED+"</span>",ps+monthBox({inputs:a.inputs,month:a.month},a.inputs||{}),"Last worked out "+M.upd(a.as_of)+".");
var top=a.actions[0]||{},v=view,cnt=a.actions.filter(function(x){return !x.decision;}).length;
var acts=a.final?a.actions.filter(function(x){return x.type!=="HOLD";}):a.actions;
/* the badge and the details follow the answer at the top, also when it is the last good (STALE) one */
if(a.final){var ks=a.final.action_keys||[];acts=acts.filter(function(x){return ks.indexOf(x.key)>=0;});cnt=(a.final.lines||[]).length;top={type:cnt?"BUY":"HOLD"};}
var body=v?'<div class="fl" style="margin-top:10px;font-weight:800;font-size:11px;letter-spacing:.06em">'+esc(v.head)+'</div>'+list(v.acts)+'<div class="gap"><button class="btn sm" data-p11="back">Back to today\'s list</button></div>':finalBlk(a)+(acts.length?'<div class="fl" style="margin-top:10px;font-weight:800;font-size:11px;letter-spacing:.06em">THE DETAILS</div>'+list(acts):"")+((a.swap_options||[]).length?'<div class="fl" style="margin-top:10px;font-weight:800;font-size:11px;letter-spacing:.06em">OTHER SWAPS: SELL THIS, BUY THIS INSTEAD</div>'+list(a.swap_options):"");
return M.blk("WHAT TO DO NOW",'<span class="stg '+(top.type==="HOLD"&&!top.ticker?"paper":"live")+'">'+cnt+' ACTION'+(cnt===1?"":"S")+'</span>'+((a.stale||[]).length?'<span class="stg stale" style="margin-left:6px">STALE DATA</span>':""),
body+box(a)+reply(),
"Worked out "+M.upd(a.as_of)+" from the books of "+esc(String(a.books_as_of||"").slice(0,16))+". "+esc(a.foot||""));}
function paint(){var el=$("p11-host");if(el){var h=html();if(el.__h!==h){var v=($("p11-amt")||{}).value;el.innerHTML=h;el.__h=h;if(v&&$("p11-amt"))$("p11-amt").value=v;}}}
function send(text){var tok=MC.store(MC.K.tok);if(!tok){note="Add your token in the Log tab first.";paint();return;}
var ts=new Date().toISOString().replace(/[-:]/g,"").slice(0,15)+"Z";asked={text:text,at:new Date().toISOString().slice(0,19)};note="Sending"+String.fromCharCode(8230);paint();
fetch(API+"/contents/inbox/queue/"+ts+"-ask.md",{method:"PUT",headers:{"Authorization":"Bearer "+tok,"Accept":"application/vnd.github+json","Content-Type":"application/json"},body:JSON.stringify({message:"Market Council: question",content:btoa("ask: "+text+NL)})})
.then(function(r){note=r.ok?"Sent. Your own system's code works out the answer; it appears below in a few minutes.":"Could not be sent ("+r.status+").";paint();if(r.ok)[60,120,180,300].forEach(function(s){setTimeout(M.reload,s*1000);});})
.catch(function(){note="Could not be sent. Check your connection.";paint();});}
document.addEventListener("click",function(e){var b=e.target.closest?e.target.closest("[data-p11]"):null;if(!b)return;var a=M.X.acts||{},k=b.getAttribute("data-p11");note="";
if(k==="back"){view=null;asked=null;}
else if(k==="sell"){var t=($("p11-t")||{}).value;view={head:"Should I sell "+t+"?",acts:(a.sell_answers||{})[t]||[]};}
else if(k==="month"){view={head:"What to do with this month's "+Number((a.inputs||{}).monthly_huf).toLocaleString("en-US")+" HUF",acts:a.monthly_answer||[]};}
else if(k==="amt"){var raw=String(($("p11-amt")||{}).value||"").replace(/\s/g,""),cur=($("p11-cur")||{}).value||"HUF";
raw=/^\d{1,3}([.,]\d{3})+$/.test(raw)?raw.replace(/[.,]/g,""):raw.replace(",",".");var v=parseFloat(raw);
if(!(v>0)){note="Type an amount first.";}else{view=null;send("What should I do with "+(cur==="USD"?"$"+v:v+" HUF")+" now?");return;}}
paint();});
/* a card the action list buys shows its action line on top, so the card and the list say the same thing */
var prevTop=M.cardTop;
M.cardTop=function(c){var h=prevTop?prevTop(c):"",v=c&&c.verdict;if(v&&v.buy&&!(M.paused&&M.paused()))h='<div class="q"><span class="stg live">ACTION '+esc(String(v.n||""))+' IN TODAY\'S LIST</span> '+esc(v.line||"")+'</div>'+h;return h;};
var prev=M.slots["td-dec"];
M.slots["td-dec"]=function(){setTimeout(paint,0);var h=prev?prev():"";return '<div id="p11-host"></div>'+h;};
MC.hooks.push(paint);
M.reload();
})();

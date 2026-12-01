/* Market Council add-on 27 (1 Dec 2026): FOR AND AGAINST. Reasons for and against every idea, Ben's own ideas first
   (state/reasons.json, built by ops/engine/reasons.py, plain code). RESEARCH > FOR & AGAINST lists all of them, and each
   share's panel shows its own. No score, no verdict, no tickets. Conviction holdings are left out by the engine. */
(function(){
"use strict";
var M=window.MCX,MC=window.MC;if(!M||!MC)return;var esc=MC.esc,$=MC.$,DOT=" "+String.fromCharCode(183)+" ",OPEN={};
M.extra.reasons="state/reasons.json";
var css=document.createElement("style");css.textContent=
".p27r{border-top:1px solid var(--bd);padding:7px 0;font-size:13px;line-height:1.45;overflow-wrap:anywhere}.p27m{font-size:11.5px;color:var(--dim);margin-top:2px;line-height:1.4}"+
".p27h{font-weight:800;font-size:12px;letter-spacing:.04em;margin:12px 0 4px}.p27r a{color:var(--tx)}.p27d{border-top:1px solid var(--bd);padding:10px 0}.p27d summary{cursor:pointer;font-size:13.5px;line-height:1.5}";
document.head.appendChild(css);
function when(s){return /^\d{4}-\d\d-\d\d/.test(String(s||""))?M.sd(s)+" "+String(s).slice(0,4):esc(s||"date not given");}
function row(r){var t=esc(r.text);
if(String(r.url||"").indexOf("https://")===0)t='<a href="'+esc(r.url)+'" target="_blank" rel="noopener">'+t+"</a>";
return '<div class="p27r">'+t+'<div class="p27m">'+esc(r.source)+DOT+when(r.as_of)+"</div></div>";}
function side(name,xs){return '<div class="p27h">'+name+"</div>"+(xs.map(row).join("")||'<div class="p27m">Nothing in your records yet. That is not a sign either way.</div>');}
function body(x){var px=Number(x.price);
return (x.idea?'<div class="q me"><b>Your idea (not counted as evidence):</b> '+esc(x.idea)+"</div>":"")+
(px>0?'<div class="p27m">Latest saved price: $'+px.toFixed(2)+(x.price_as_of?" ("+when(x.price_as_of)+")":"")+". A price inside a note below can be older.</div>":"")+
(x.note?'<div class="p27m" style="color:var(--wn)">'+esc(x.note)+"</div>":"")+
side("FOR",x["for"]||[])+side("AGAINST",x.against||[])+
((x.missing||[]).length?'<div class="p27h">NOT KNOWN</div>'+x.missing.map(function(m){return '<div class="p27m">'+esc(m)+"</div>";}).join(""):"");}
var WARN="Not a score: one strong reason can outweigh several weak ones, and reasons can overlap. You decide.";
function kept(t){var k=M.X&&M.X.dec&&M.X.dec.keeps;return !!(k&&k[t]);}
function panel(t){try{return panel0(t);}catch(e){return "";}}   /* a bad list never hides the decision card under it */
function panel0(t){var d=(M.X||{}).reasons,x=!kept(t)&&d&&d.items&&d.items[t];
return x?M.blk("FOR AND AGAINST "+esc(t),x.mine?'<span class="stg lvl">YOUR IDEA</span>':"",body(x),WARN+" "+M.upd(d.as_of)):"";}
var prev=M.slots["pp-dec"];M.slots["pp-dec"]=function(t){return panel(t)+(prev?prev(t):"");};
function paint(){try{paint0();}catch(e){var el=$("v-reasons");if(el)el.innerHTML=M.blk("FOR AND AGAINST","",'<div class="p27m">The lists cannot be shown right now.</div>',"");}}
function paint0(){var el=$("v-reasons");if(!el)return;var d=(M.X||{}).reasons;
if(d&&d.failed){el.innerHTML=M.blk("FOR AND AGAINST","",'<div class="p27m">The last run could not build the lists, so none are shown.</div>',M.upd(d.as_of));return;}
if(!d||!d.items){el.innerHTML=M.blk("FOR AND AGAINST","",'<div class="p27m">The lists have not been built yet. The next full engine run builds them.</div>',"");return;}
var all=Object.keys(d.items).filter(function(k){return !kept(k);}).map(function(k){return d.items[k];}).sort(function(a,b){return a.ticker<b.ticker?-1:1;});
function group(name,xs,sub){return M.blk(name,'<span class="stg lvl">'+xs.length+"</span>",xs.map(function(x){
return '<details class="p27d" data-p27="'+esc(x.ticker)+'"'+(OPEN[x.ticker]?" open":"")+"><summary><b>"+esc(x.ticker)+"</b>"+(x.idea?DOT+esc(x.idea.length>70?x.idea.slice(0,70)+"...":x.idea):"")+"</summary>"+body(x)+"</details>";}).join("")||'<div class="p27m">None.</div>',sub);}
el.innerHTML=group("YOUR IDEAS",all.filter(function(x){return x.mine;}),"Ideas you back, your theses and the shares you picked yourself.")+
group("ALL OTHER IDEAS",all.filter(function(x){return !x.mine;}),"In alphabetical order, not by quality.")+
M.blk("HOW IT WORKS","",'<div class="p27m">'+WARN+"</div>"+'<div class="p27m">'+esc(d.method||"")+"</div>",M.upd(d.as_of));}
document.addEventListener("toggle",function(e){var t=e.target&&e.target.dataset?e.target.dataset.p27:null;if(t)OPEN[t]=e.target.open;},true);
var prevRender=M.render;M.render=function(){if(prevRender)prevRender.apply(this,arguments);paint();};
var prevShow=MC.onShow;MC.onShow=function(t){if(prevShow)prevShow(t);if(t==="reasons"){M.reload();paint();}};
})();

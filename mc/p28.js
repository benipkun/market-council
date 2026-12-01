/* Market Council add-on 28 (1 Dec 2026): TODAY > the pipeline status bar, and PAUSED - OLD DATA. Everything is worked
   out here on the phone, from the saved times and limits in state/health.json, so an open screen changes to LATE, DOWN
   or UNKNOWN by itself when the pipeline, the health check or the connection stops. Places no orders. */
(function(){
"use strict";
var M=window.MCX,MC=window.MC;if(!M||!MC)return;var esc=MC.esc,PATH="state/health.json",H=3600000,DAY=24*H,MIN=60000;
M.extra.health=PATH;
M.PAUSED="PAUSED "+String.fromCharCode(8211)+" OLD DATA";
/* a read from the records counts as fresh for this long; the open app reads them again every 5 minutes */
var FRESH=12*MIN;
function ms(s){var t=s?new Date(s).getTime():NaN;return isNaN(t)?null:t;}
function iso(t){return new Date(t).toISOString().slice(0,10);}
/* hours from a to b without weekends and, when given, without the days the US market is closed (all in UTC) */
function hours(a,b,skip){var sum=0,c=a,n=0;while(c<b&&n++<400){var next=Math.min(b,(Math.floor(c/DAY)+1)*DAY),w=new Date(c).getUTCDay();
if(w>0&&w<6&&(skip||[]).indexOf(iso(c))<0)sum+=next-c;c=next;}return n>=400?9999:sum/H;}
function marketOff(now,R){var d=iso(now);return (R.closed||[]).indexOf(d)>=0||((R.half||[]).indexOf(d)>=0&&new Date(now).getUTCHours()>=18);}
function judge(d,now,R){var t=ms(d.as_of),D=new Date(now),w=D.getUTCDay(),hr=D.getUTCHours(),lim=Number(d.limit_h),ev=Number(d.every_h);
var off=(d.hours&&(w<1||w>5||hr<d.hours[0]||hr>=d.hours[1]))||(d.market&&marketOff(now,R));
if(!(lim>0)||!(ev>0))return {s:"UNKNOWN",why:d.name+": its limit is missing"};
if(t!=null&&t>now+5*MIN)return {s:"UNKNOWN",why:d.name+": its saved time is in the future"};
/* no time: the health check's own verdict counts; a ticket still needs one */
if(t==null)return d.stale||!off?{s:d.stale?"LATE":"UNKNOWN",why:d.name+": "+(d.note||"no saved time")}:{s:"UNKNOWN",why:d.name+": no saved time"};
/* outside US market hours the last close is right; a normal night is 18 hours, or 21 after a half day */
if(d.market&&off){lim=22;off=false;}
if(off)return {s:"OK"};
var age=hours(t,now,d.market?R.closed:null),txt=d.name+": "+(age<48?age.toFixed(1)+" hours":Math.round(age/24)+" days")+" old, the limit is "+lim+" hours"+(d.market?"":" (weekdays only)");
return age>lim+ev?{s:"DOWN",why:txt}:(age>lim||d.stale)?{s:"LATE",why:age>lim?txt:d.name+": "+(d.note||"reported late")}:{s:"OK"};}
function next(R,now){var best=null,name="";Object.keys(R.runs||{}).forEach(function(n){(R.runs[n]||[]).forEach(function(hm){var p=String(hm).split(":");
for(var k=0;k<5;k++){var t=(Math.floor(now/DAY)+k)*DAY+Number(p[0])*H+Number(p[1])*MIN,w=new Date(t).getUTCDay();if(t>now&&w>0&&w<6){if(best==null||t<best){best=t;name=n;}break;}}});});
return best==null?null:{at:best,name:name};}
/* the whole decision, with no screen and no clock of its own, so it can be tested: h = health.json, seen = when the phone
   last really read it, now = the time */
function status(h,seen,now,files){
var out={state:"UNKNOWN",why:[],pause:[],last:null,next:null,checked:h?ms(h.as_of):null},R=h&&h.rules;
function unknown(w){out.state="UNKNOWN";out.why=[w];out.pause=[w];return out;}
if(h&&Array.isArray(h.data))h.data.forEach(function(d){if(d.id==="research")out.last=ms(d.as_of);});
if(R)out.next=next(R,now);
if(!h)return unknown("The status has not been read yet");
if(!seen||now-seen>FRESH||seen>now+MIN)return unknown("This phone could not read a new status from the records");
if(!R||!R.tickets||!R.tickets.length||!Array.isArray(h.data)||!h.data.length)return unknown("The status report is incomplete");
if(out.checked==null||out.checked>now+5*MIN)return unknown("The time of the status report is missing or in the future");
var rank={OK:0,UNKNOWN:1,LATE:2,DOWN:3},worst="OK",by={};
function add(s,w){if(rank[s]>rank[worst])worst=s;if(s!=="OK"&&w)out.why.push(w);}
/* the health check runs every half hour: late after a missed run, down after two */
var step=Number(R.check_min)||30,age=(now-out.checked)/MIN;
if(age>step*2+20)add("DOWN","The health check last reported "+Math.round(age)+" minutes ago");else if(age>step+20)add("LATE","The health check last reported "+Math.round(age)+" minutes ago");
h.data.forEach(function(d){var j=judge(d,now,R);by[d.id]=j;add(j.s,j.why);});
(h.jobs||[]).forEach(function(j){if(j.late||j.last_result==="failed")add("LATE",j.name+": "+(j.note||(j.late?"did not run when due":"the last run failed")));});
if(!h.ok&&worst==="OK")(h.problems||[]).forEach(function(p){if(p.alert)add("LATE",p.text);});
R.tickets.forEach(function(id){var j=by[id];if(!j){add("UNKNOWN","The report does not cover "+id);out.pause.push("The report does not cover "+id);}else if(j.s!=="OK")out.pause.push(j.why);});
/* when the checks have stopped, the saved ages cannot be trusted either */
if(age>step*2+20&&!out.pause.length)out.pause.push(out.why[0]);
/* a fresh report must not vouch for an old action list or old cards that this phone failed to read again */
Object.keys(files||{}).forEach(function(n){var f=files[n];if(!f||now-f>FRESH||f>now+MIN)out.pause.push("This phone could not read the "+n+" again");});
out.state=worst==="OK"?"RUNNING":worst;return out;}
M.pipeStatus=status;
function cur(){var F=MC.fresh||{};return status(M.X.health,F[PATH],Date.now(),{"action list":F["state/actions.json"],"decision cards":F["state/decisions.json"]});}
M.paused=function(){var s=cur();if(!s.pause.length)return "";
return '<div class="q" style="white-space:normal"><b style="color:var(--tx)">No current trade instruction.</b> '+s.pause.map(esc).join(". ")+'.</div>'+
'<div class="src" style="white-space:normal">Cards come back when the data is current again. <b>Orders you already placed at Revolut are not paused</b>: check them there.</div>';};
function t(x){return x==null?"unknown":esc(MC.when(new Date(x).toISOString()));}
function bar(){var s=cur(),good=s.state==="RUNNING";
return '<div class="msg" style="white-space:normal;margin-bottom:8px"><div><b>Pipeline</b> <span class="stg '+(good?"live":"stale")+'">'+s.state+'</span></div>'+
'<div class="src" style="white-space:normal">Last full research: '+t(s.last)+'. Next planned run: '+(s.next?t(s.next.at)+" ("+esc(s.next.name)+")":"unknown")+'. Last check: '+t(s.checked)+'.</div>'+
(s.why.length?'<div class="src" style="white-space:normal;color:var(--wn)">'+s.why.slice(0,4).map(esc).join(". ")+'.'+(s.why.length>4?" And "+(s.why.length-4)+" more, see SYSTEM.":"")+'</div>':"")+'</div>';}
function paint(){var el=MC.$("p28-bar");if(!el)return;var h=bar();if(el.__h!==h){el.innerHTML=h;el.__h=h;}}
var prev=M.slots["td-dec"];
M.slots["td-dec"]=function(){setTimeout(paint,0);return '<div id="p28-bar"></div>'+(prev?prev():"");};
MC.hooks.push(paint);
/* a screen left open: look again every 30 seconds and redraw the cards when the pause starts or ends */
var was=null;
setInterval(function(){paint();var p=M.paused();if(was!==null&&!was!==!p)M.render();was=p;},30000);
M.reload();
})();

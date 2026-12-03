"""Static reader template adapted from EvilIrving/mediabrief-daily for Forensics Brief."""

from __future__ import annotations

import json

SW_JS = """// Forensics Brief service worker: TXT stale-while-revalidate, HTML network-first.
const V='fb-v1';
self.addEventListener('install',e=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{const r=e.request;if(r.method!=='GET')return;const u=new URL(r.url);
 const txt=u.pathname.includes('/txt/'),page=r.mode==='navigate';if(!txt&&!page)return;
 e.respondWith(caches.open(V).then(async c=>{const hit=await c.match(r,{ignoreSearch:page});
  const net=fetch(r).then(x=>{if(x.ok||x.type==='opaque')c.put(r,x.clone());return x});
  if(txt&&hit){e.waitUntil(net.catch(()=>{}));return hit}
  return net.catch(()=>hit||Response.error())}))});
"""

INDEX_HTML_TEMPLATE = r"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__SITE_TITLE__</title><link rel="icon" href="data:,"><meta name="color-scheme" content="light dark">
<style>
:root{--bg:#FFF;--sf2:#F6F2E9;--bd:#D9D6CE;--ac:#6B5B4A;--act:#6B5B4A;--tx:#1E1D1B;--mu:#6E6C66;--dim:#9C9A91}
@media(prefers-color-scheme:dark){:root{--bg:#161513;--sf2:#22201C;--bd:#34312B;--ac:#B9A58C;--act:#C9B59C;--tx:#E6E2DA;--mu:#A09C93;--dim:#6E6A62}}
*{box-sizing:border-box}html,body{margin:0;height:100%}
body{font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--tx);display:flex;-webkit-font-smoothing:antialiased}
a{color:var(--act)}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
#side{width:360px;flex:none;border-right:1px solid var(--bd);overflow-y:auto;height:100%}
#top{position:sticky;top:0;background:var(--bg);z-index:2;border-bottom:1px solid var(--bd)}
#side h1{font-size:1.1rem;margin:0;padding:12px 14px 6px}
#fbar{padding:0 14px 8px;font-size:12px}#ftoggle{display:none}
.fr{display:flex;align-items:center;gap:6px;margin-top:5px;flex-wrap:wrap}.lb{color:var(--dim);font-size:11px}
.ch{display:inline-flex;gap:3px}
#fbar button{border:1px solid var(--bd);background:var(--bg);color:var(--mu);font:inherit;font-size:11.5px;padding:0 7px;line-height:20px;cursor:pointer;border-radius:0}
#fbar button:hover{border-color:var(--ac)}#fbar button.on{background:var(--ac);border-color:var(--ac);color:var(--bg)}
#fbar button.lnk{border:0;background:none;color:var(--dim);margin-left:auto;padding:0}
#fbar button:focus{outline:none}#fbar button:focus-visible{outline:1px dashed var(--ac)}
#f-src,#f-q{font:inherit;font-size:12px;border:1px solid var(--bd);background:var(--bg);color:var(--tx);height:24px;padding:0 5px;border-radius:0;outline:none;min-width:0}
#f-src{flex:1 1 40%;max-width:48%}#f-q{flex:1 1 30%}#f-src:focus,#f-q:focus{border-color:var(--ac)}
.grp{padding:8px 14px 3px;font-size:12px;font-weight:600;color:var(--mu);cursor:pointer;user-select:none;border-top:1px solid var(--bd)}
.grp i{font-style:normal;font-weight:400;color:var(--dim);font-size:11px}.grp .car{display:inline-block;width:12px;color:var(--dim)}
.grp:hover{background:var(--sf2)}
b.new{display:inline-block;font:600 9px/13px -apple-system,sans-serif;color:var(--bg);background:#B5562F;padding:0 3px;margin-right:4px;vertical-align:0}
.empty{color:var(--dim);font-size:13px;padding:20px 14px}
#side h1 small{color:var(--dim);font-weight:400;font-size:11px}
.day{font:10px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--dim);padding:10px 14px 2px}
.it{display:block;padding:5px 14px 5px 11px;border-left:3px solid transparent;text-decoration:none;color:var(--tx);content-visibility:auto;contain-intrinsic-size:auto 44px}
.it:focus{outline:none}.it:focus-visible{outline:1px dashed var(--ac);outline-offset:-2px}
.tabs button:focus{outline:none}.tabs button:focus-visible{outline:1px dashed var(--ac);outline-offset:1px}
.it:hover{background:var(--sf2)}.it.on{background:var(--sf2);border-left-color:var(--ac)}
.it .t{display:block;font-size:13.8px;line-height:19px;height:19px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.it .s{display:block;margin-top:1px;height:13px;white-space:nowrap;overflow:hidden;font:10px/13px ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--dim)}
.it.read .t{color:var(--mu);font-weight:400}.it.read .s::before{content:"✓ ";color:var(--ac)}
#main{flex:1;overflow-y:auto;height:100%}
#rd{max-width:720px;margin:0 auto;padding:0 28px 80px}
.hd{position:sticky;top:0;background:var(--bg);padding:10px 0 8px;border-bottom:1px solid var(--bd);z-index:1}
.hd .row{display:flex;align-items:center;gap:12px}.hd .row .meta{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hd a{text-decoration:none}
#rd h2{font-size:1.2rem;line-height:1.35;margin:0 0 4px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.meta{color:var(--mu);font-size:12.5px}.meta.mono{font-size:11px;color:var(--dim)}
.tabs{display:inline-flex;gap:3px;flex:none}
.tabs button{border:1px solid var(--bd);background:var(--bg);padding:2px 10px;font:inherit;font-size:13px;color:var(--mu);cursor:pointer;border-radius:0}
.tabs button:hover{border-color:var(--ac)}.tabs button.on{background:var(--ac);border-color:var(--ac);color:var(--bg)}
audio{display:block;width:100%;height:36px;margin:12px 0 0}
#txt>*{content-visibility:auto;contain-intrinsic-size:auto 120px}
#txt p{margin:0 0 1em}#txt h3,#txt h4,#txt h5,#txt h6{font-size:1.02em;font-weight:600;margin:1.6em 0 .5em;line-height:1.5}#txt h3{font-size:1.12em}
#txt ul,#txt ol{margin:0 0 1em;padding-left:1.4em}#txt li{margin:.25em 0}
#txt blockquote{margin:0 0 1em;padding:.1em 0 .1em 1em;border-left:3px solid var(--bd);color:var(--mu)}
#txt code{font:.88em ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--sf2);padding:.05em .3em}
#txt pre{background:var(--sf2);padding:.8em 1em;overflow:auto;white-space:pre;line-height:1.5}#txt pre code{background:none;padding:0}
#txt{white-space:normal;font-size:16.5px;line-height:1.85;letter-spacing:.01em;overflow-wrap:anywhere;padding-top:14px}
.rd-foot{display:flex;align-items:center;gap:8px;margin-top:40px;min-height:28px}
.copy-tab{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:0;background:none;color:var(--dim);cursor:pointer;padding:6px;margin:0;line-height:1;min-width:32px;min-height:32px}
.copy-tab:hover{color:var(--ac)}.copy-tab:focus{outline:none}.copy-tab:focus-visible{outline:1px dashed var(--ac);outline-offset:1px}
.copy-tab .copy-msg{font:10.5px ui-monospace,Menlo,monospace;color:var(--ac)}
.copy-tab.ok svg{display:none}
.hint{color:var(--dim);font:10.5px ui-monospace,Menlo,monospace;margin:0}
#back{display:none;background:none;border:0;color:var(--act);font:inherit;font-size:13px;padding:0 0 4px;cursor:pointer}
@media(max-width:760px){#ftoggle{display:inline-block}#fx{display:none}#fbar.open #fx{display:block}body{display:block}#side{width:auto;border:0}#main{display:none}
 body.reading #side{display:none}body.reading #main{display:block}#back{display:block}#rd{padding:16px 18px 60px}.hint{display:none}}
</style></head><body>
<nav id="side"><div id="top"><h1>__SITE_TITLE__ <small id="cnt"></small></h1>
<div id="fbar"><button id="ftoggle" type="button">筛选</button><div id="fx">
<div class="fr"><select id="f-src" aria-label="来源"></select><input id="f-q" type="search" placeholder="搜索标题或分类" autocomplete="off"><span class="ch"><button id="f-unread" type="button">仅未读</button></span></div>
<div class="fr"><span class="lb">排序</span><span class="ch" id="f-sort"></span><span class="lb">分组</span><span class="ch" id="f-group"></span><button id="f-reset" type="button" class="lnk">重置</button></div>
</div></div></div><div id="list"></div></nav>
<main id="main"><article id="rd"><p class="meta">选择左侧一条开始阅读。</p></article></main>
<script>
const RAW=__RAW_JSON__;
const ITEMS=RAW.map(r=>({id:r.i,title:r.t,title_zh:r.z,source:r.s,category:r.c||'',date:r.d,kind:r.k,link:r.l,audio:r.a,n:r.n,author:r.au,
 txt:(r.n||[]).map((sz,k)=>sz?{label:['总结','译文','原文'][k],code:'szo'[k],url:'txt/'+r.i+['.txt','.zh.txt','.orig.txt'][k],size:sz}:null).filter(Boolean)}));
if('serviceWorker' in navigator&&location.protocol!=='file:')addEventListener('load',()=>navigator.serviceWorker.register('sw.js').catch(()=>{}));
const idle=window.requestIdleCallback||(f=>setTimeout(f,300));
const $=s=>document.querySelector(s),esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const RK='fb_read',LK='fb_last',read=new Set(JSON.parse(localStorage.getItem(RK)||'[]')),cache={};
const key=i=>encodeURIComponent(i.id);let cur=-1,tab=0,copyBody=null,copyGen=0;
let PREF=localStorage.getItem('fb_tab')||'s';
const tabFor=i=>Math.max(0,(i.txt||[]).findIndex(x=>x.code===PREF));
function setPref(c){PREF=c;localStorage.setItem('fb_tab',c)}
const DAY=864e5,NOW=Date.now(),T=s=>Date.parse(s)||0;
ITEMS.forEach((i,n)=>{i.n_=n;i.added=RAW[n].x;i.type=RAW[n].y||'article'});
const NEW_DAYS=3,isNew=i=>i.added&&NOW-T(i.added)<NEW_DAYS*DAY&&!read.has(i.id);
const OPTS={sort:[['pub','发布时间'],['add','加入时间']],group:[['date','日期'],['source','来源'],['cat','分类']]};
const DEF={sort:'pub',group:'date',unread:0,src:'',q:''};
const pick=o=>Object.fromEntries(Object.entries(o||{}).filter(([k])=>k in DEF));
let V=Object.assign({},DEF,pick(JSON.parse(localStorage.getItem('fb_view')||'{}')));
const collapsed=new Set(JSON.parse(localStorage.getItem('fb_collapsed')||'[]'));
let VIEW=[],els={};
function hashStr(){const ps=Object.keys(DEF).filter(k=>V[k]!==DEF[k]).map(k=>k+'='+encodeURIComponent(V[k]));
 if(PREF!=='s')ps.push('tab='+PREF);return '#'+[cur>=0?key(ITEMS[cur]):'',...ps].join('&')}
function readHash(){const ps=location.hash.slice(1).split('&');let id='';const nv={};
 ps.forEach((p,k)=>{const m=p.indexOf('=');if(m<0){if(k===0)id=decodeURIComponent(p)}else nv[p.slice(0,m)]=decodeURIComponent(p.slice(m+1))});
 return {id,nv}}
function save(){localStorage.setItem('fb_view',JSON.stringify(V));history.replaceState(null,'',hashStr())}
function match(i,q,skipSrc){
 if(+V.unread&&read.has(i.id))return false;if(!skipSrc&&V.src&&i.source!==V.src)return false;
 if(q&&!((i.title_zh||'')+'\n'+(i.title||'')+'\n'+(i.source||'')+'\n'+(i.category||'')).toLowerCase().includes(q))return false;return true}
const row=i=>`<a class="it${read.has(i.id)?' read':''}${i.n_===cur?' on':''}" href="#${key(i)}" data-n="${i.n_}"><span class="t"${i.title_zh&&i.title_zh!==i.title?` data-alt="${esc(i.title)}"`:''}>${esc(i.title_zh||i.title)}</span><span class="s">${isNew(i)?'<b class="new">新</b>':''}${esc(i.source)}${i.category?' · '+esc(i.category):''}</span></a>`;
function renderBar(){const q=V.q.trim().toLowerCase();
 for(const k of ['sort','group'])$('#f-'+k).innerHTML=OPTS[k].map(([v,l])=>`<button data-k="${k}" data-v="${v}" class="${V[k]===v?'on':''}">${l}</button>`).join('');
 $('#f-unread').classList.toggle('on',!!+V.unread);
 const cnt={};ITEMS.forEach(i=>{if(match(i,q,true))cnt[i.source]=(cnt[i.source]||0)+1});
 const srcs=Object.keys(cnt).sort((a,b)=>cnt[b]-cnt[a]||a.localeCompare(b));if(V.src&&!cnt[V.src])srcs.unshift(V.src);
 $('#f-src').innerHTML=`<option value="">全部来源 (${srcs.reduce((a,s)=>a+(cnt[s]||0),0)})</option>`+srcs.map(s=>`<option value="${esc(s)}"${s===V.src?' selected':''}>${esc(s)} (${cnt[s]||0})</option>`).join('');
 if($('#f-q').value!==V.q)$('#f-q').value=V.q;
 const act=Object.keys(DEF).filter(k=>!['sort','group'].includes(k)&&V[k]!==DEF[k]).length;$('#ftoggle').textContent='筛选'+(act?` (${act})`:'')}
function renderList(){const q=V.q.trim().toLowerCase();let arr=ITEMS.filter(i=>match(i,q));
 const kf=V.sort==='add'?(i=>T(i.added)):(i=>T(i.date));arr.sort((a,b)=>kf(b)-kf(a)||T(b.date)-T(a.date));
 let h='',vis=[];
 if(V.group==='source'||V.group==='cat'){const g=new Map();const gk=V.group==='cat'?(i=>i.category||'未分类'):(i=>i.source||'未标注');
  arr.forEach(i=>{const k=gk(i);if(!g.has(k))g.set(k,[]);g.get(k).push(i)});
  [...g.entries()].sort((a,b)=>b[1].length-a[1].length||a[0].localeCompare(b[0])).forEach(([s,l])=>{const c=collapsed.has(s),nn=l.filter(isNew).length;
   h+=`<div class="grp${c?' closed':''}" data-src="${esc(s)}"><span class="car">${c?'▸':'▾'}</span>${esc(s)} <i>${l.length}${nn?` · <b class="new">新</b>${nn}`:''}</i></div>`;
   if(!c){l.forEach(i=>h+=row(i));vis.push(...l)}})}
 else{let d='';arr.forEach(i=>{const day=((V.sort==='add'?i.added:i.date)||'').slice(0,10);if(day!==d){d=day;h+=`<div class="day">${esc(day||'无日期')}${V.sort==='add'?' · 加入':''}</div>`}h+=row(i)});vis=arr}
 VIEW=vis.map(i=>i.n_);$('#list').innerHTML=h||'<p class="empty">没有符合条件的条目</p>';
 els={};document.querySelectorAll('#list .it').forEach(a=>els[+a.dataset.n]=a);
 $('#cnt').textContent=(arr.length===ITEMS.length?'':arr.length+' / ')+ITEMS.length+' 条';$('#side').dataset.count=arr.length;
 window.__refit&&window.__refit()}
function applyView(){renderBar();renderList();save()}
$('#fbar').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
 if(b.id==='ftoggle'){$('#fbar').classList.toggle('open');return}
 if(b.id==='f-unread'){V.unread=+V.unread?0:1}else if(b.dataset.k){V[b.dataset.k]=b.dataset.v}else if(b.id==='f-reset'){V=Object.assign({},DEF)}else return;applyView()});
$('#f-src').addEventListener('change',e=>{V.src=e.target.value;applyView()});
let qT;$('#f-q').addEventListener('input',e=>{clearTimeout(qT);qT=setTimeout(()=>{V.q=e.target.value;renderList();renderBar();save()},120)});
$('#list').addEventListener('click',e=>{const g=e.target.closest('.grp');if(!g)return;const s=g.dataset.src;collapsed.has(s)?collapsed.delete(s):collapsed.add(s);
 localStorage.setItem('fb_collapsed',JSON.stringify([...collapsed]));renderList()});
{const rn=readHash().nv;if(/^[szo]$/.test(rn.tab||''))setPref(rn.tab);const nv=pick(rn);if(Object.keys(nv).length)V=Object.assign({},DEF,nv)}
renderBar();renderList();
function show(n,push){if(n<0||n>=ITEMS.length)return;const i=ITEMS[n];
 if(cur>=0&&els[cur])els[cur].classList.remove('on');cur=n;tab=tabFor(i);if(els[n]){els[n].classList.add('on');els[n].scrollIntoView({block:'nearest'})}
 read.add(i.id);if(els[n]){els[n].classList.add('read');const nb=els[n].querySelector('b.new');nb&&nb.remove()}localStorage.setItem(RK,JSON.stringify([...read]));localStorage.setItem(LK,i.id);
 if(push!==false)history.replaceState(null,'',hashStr());
 document.body.classList.add('reading');render();$('#main').scrollTop=0}
function render(){const i=ITEMS[cur],t=i.txt||[];
 copyBody=null;const gen=++copyGen;
 $('#rd').innerHTML=`<div class="hd"><button id="back">← 返回列表</button><h2 title="${esc(i.title)}"${i.title_zh&&i.title_zh!==i.title?` data-alt="${esc(i.title)}" class="sw"`:''}>${esc(i.title_zh||i.title)}</h2>
 <div class="row"><div class="meta mono">${esc((i.date||'').slice(0,10))} · ${esc(i.source)}${i.category?' · '+esc(i.category):''}<span id="wc"></span>${i.author?' · '+esc(i.author):''}${i.link?` · <a href="${esc(i.link)}" target="_blank" rel="noopener" title="原链接">原链接 ↗</a>`:''}${i.audio?` · <a href="${esc(i.audio)}" target="_blank" rel="noopener" download>音频 ↗</a>`:''}</div>
 ${t.length>1?`<div class="tabs">${t.map((x,k)=>`<button data-k="${k}" class="${k===tab?'on':''}">${esc(x.label)}</button>`).join('')}</div>`:''}</div></div>
 ${i.audio?`<audio controls preload="none" src="${esc(i.audio)}"></audio>`:''}
 ${t.length?'<div id="txt">加载中…</div>':''}
 <div class="rd-foot"><button type="button" class="copy-tab" id="copy-tab" aria-label="复制全文" title="复制全文"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="5" y="1.5" width="6" height="3" rx=".8" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 2.8H4a1 1 0 0 0-1 1V13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V3.8a1 1 0 0 0-1-1h-1.5" fill="none" stroke="currentColor" stroke-width="1.2"/></svg><span class="copy-msg" hidden aria-live="polite">已复制</span></button>
 <p class="hint">快捷键：j/k 或 ↓/↑ 切换条目 · t 或 ←/→ 切换 总结/译文/原文</p></div>`;
 const H=$('#rd h2.sw');if(H){H.onmouseenter=()=>{H.dataset.cur=H.textContent;H.textContent=H.dataset.alt};H.onmouseleave=()=>{if(H.dataset.cur){H.textContent=H.dataset.cur;delete H.dataset.cur}}}
 $('#back').onclick=()=>document.body.classList.remove('reading');
 document.querySelectorAll('.tabs button').forEach(b=>b.onclick=()=>{tab=+b.dataset.k;setPref(ITEMS[cur].txt[tab].code);history.replaceState(null,'',hashStr());render()});
 $('#copy-tab').onclick=()=>copyTab();
 if(t.length){const u=t[tab].url,c=i.id,set=x=>{if(ITEMS[cur].id===c&&gen===copyGen){copyBody=clean(x,i);paint(copyBody)}};
  cache[u]?set(cache[u]):fetch(u).then(r=>r.ok?r.text():Promise.reject()).then(x=>{cache[u]=x;set(x);
   idle(()=>{const nx=ITEMS[cur+1],q=nx&&nx.txt[0];q&&!cache[q.url]&&fetch(q.url).then(r=>r.ok&&r.text()).then(y=>{if(y)cache[q.url]=y})})}).catch(()=>{if(ITEMS[cur].id===c&&gen===copyGen){copyBody=null;paint(location.protocol==='file:'?'本地直接打开受浏览器限制，请通过 python3 -m http.server -d site 8080 或在线页面访问。':'加载失败。')}})}}
const BLK=/^(#{1,6}\s|\s*```|\s*>|\s*[-*•]\s+|\s*\d+[.)、]\s+)/,BOLDLINE=/^\s*\*\*([^*]+)\*\*[：:]?\s*$/;
const inl=s=>esc(s).replace(/`([^`]+)`/g,'<code>$1</code>').replace(/\*\*([^*\n]+?)\*\*/g,'<strong>$1</strong>');
function md(x){const L=x.split('\n'),out=[];let i=0,m;
 while(i<L.length){const l=L[i];
  if(!l.trim()){i++;continue}
  if(/^\s*```/.test(l)){const b=[];i++;while(i<L.length&&!/^\s*```/.test(L[i]))b.push(L[i++]);i++;out.push('<pre><code>'+esc(b.join('\n'))+'</code></pre>');continue}
  if(m=l.match(/^(#{1,6})\s+(.*)/)){const n=Math.min(6,m[1].length+2);out.push(`<h${n}>${inl(m[2])}</h${n}>`);i++;continue}
  if(m=l.match(BOLDLINE)){out.push(`<h4>${inl(m[1])}</h4>`);i++;continue}
  if(/^\s*>/.test(l)){const b=[];while(i<L.length&&/^\s*>/.test(L[i]))b.push(L[i++].replace(/^\s*>\s?/,''));out.push('<blockquote>'+b.map(inl).join('<br>')+'</blockquote>');continue}
  if(/^\s*[-*•]\s+/.test(l)){const b=[];while(i<L.length&&/^\s*[-*•]\s+/.test(L[i]))b.push(L[i++].replace(/^\s*[-*•]\s+/,''));out.push('<ul>'+b.map(s=>'<li>'+inl(s)+'</li>').join('')+'</ul>');continue}
  if(m=l.match(/^\s*(\d+)[.)、]\s+/)){const st=+m[1],b=[];while(i<L.length&&/^\s*\d+[.)、]\s+/.test(L[i]))b.push(L[i++].replace(/^\s*\d+[.)、]\s+/,''));out.push(`<ol start="${st}">`+b.map(s=>'<li>'+inl(s)+'</li>').join('')+'</ol>');continue}
  const b=[l];i++;while(i<L.length&&L[i].trim()&&!BLK.test(L[i])&&!BOLDLINE.test(L[i]))b.push(L[i++]);
  out.push('<p>'+b.map(inl).join('<br>')+'</p>')}
 return out}
let paintTok=0;
function wcount(x){const c=(x.match(/[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]/g)||[]).length,w=(x.match(/[A-Za-z0-9]+(?:['’.-][A-Za-z0-9]+)*/g)||[]).length;return {c,w,m:Math.max(1,Math.ceil(c/400+w/230))}}
function paint(x){const el=$('#txt');if(!el)return;{const w=$('#wc');if(w){const r=wcount(x),n=r.c+r.w;w.textContent=` · ${n.toLocaleString('en-US')} 字 · 约 ${r.m} 分钟`}}const tok=++paintTok,bs=md(x);el.textContent='';
 const add=(a,b)=>el.insertAdjacentHTML('beforeend',bs.slice(a,b).join(''));
 add(0,30);let k=30;const more=()=>{if(tok!==paintTok||k>=bs.length)return;add(k,k+80);k+=80;idle(more)};idle(more)}
function clean(x,i){const L=x.split('\n'),T=(i.title||'').trim();let k=0;
 while(k<L.length&&k<6){const l=L[k].trim();if(!l||(i.link&&l===i.link)||(T&&l.startsWith(T))||/^https?:\/\/\S+$/.test(l)&&k<2)k++;else break}return L.slice(k).join('\n')}
function writeClip(text){
 if(navigator.clipboard&&window.isSecureContext)return navigator.clipboard.writeText(text);
 return new Promise((res,rej)=>{const ta=document.createElement('textarea');ta.value=text;ta.setAttribute('readonly','');
  ta.style.cssText='position:fixed;left:0;top:0;width:1px;height:1px;opacity:0';document.body.appendChild(ta);ta.focus();ta.select();ta.setSelectionRange(0,text.length);
  let ok=false;try{ok=document.execCommand('copy')}finally{ta.remove()}ok?res():rej(new Error('copy'))})}
async function copyTab(){const text=copyBody,btn=$('#copy-tab');if(text==null||!String(text).trim()||!btn)return;const gen=copyGen;
 try{await writeClip(text);if(gen!==copyGen||copyBody!==text)return;
  btn.classList.add('ok');const msg=btn.querySelector('.copy-msg');if(msg)msg.hidden=false;
  clearTimeout(copyTab._t);copyTab._t=setTimeout(()=>{if(gen!==copyGen)return;btn.classList.remove('ok');if(msg)msg.hidden=true},1600)}catch(e){}}
function fromHash(){const {id}=readHash();const n=ITEMS.findIndex(i=>i.id===id);if(n>=0&&n!==cur)show(n,false)}
const sw=(a,on)=>{const t=a&&a.querySelector('.t[data-alt]');if(!t)return;if(on&&!t.dataset.cur){t.dataset.cur=t.textContent;t.textContent=t.dataset.alt}else if(!on&&t.dataset.cur){t.textContent=t.dataset.cur;delete t.dataset.cur}};
$('#list').addEventListener('mouseover',e=>sw(e.target.closest('.it'),1));
$('#list').addEventListener('mouseout',e=>{const a=e.target.closest('.it');if(a&&!a.contains(e.relatedTarget))sw(a,0)});
let lp,lpA,lpDone=0;$('#list').addEventListener('touchstart',e=>{lpA=e.target.closest('.it');lpDone=0;lp=setTimeout(()=>{sw(lpA,1);lpDone=1},450)},{passive:true});
['touchend','touchcancel','touchmove'].forEach(v=>$('#list').addEventListener(v,()=>{clearTimeout(lp);if(lpDone)setTimeout(()=>sw(lpA,0),1200)},{passive:true}));
$('#list').addEventListener('contextmenu',e=>{if(lpDone)e.preventDefault()});
$('#list').addEventListener('click',e=>{if(lpDone){e.preventDefault();e.stopImmediatePropagation();lpDone=0}});
$('#list').addEventListener('click',e=>{const a=e.target.closest('.it');if(a){e.preventDefault();show(+a.dataset.n)}});
addEventListener('hashchange',fromHash);
addEventListener('keydown',e=>{if(e.metaKey||e.ctrlKey||e.altKey||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;const k=e.key;
 if(k==='j'||k==='ArrowDown'||k==='k'||k==='ArrowUp'){e.preventDefault();if(!VIEW.length)return;const p=VIEW.indexOf(cur),d=(k==='j'||k==='ArrowDown')?1:-1;show(VIEW[p<0?0:Math.max(0,Math.min(VIEW.length-1,p+d))])}
 else if((k==='t'||k==='ArrowRight'||k==='ArrowLeft')&&cur>=0){const L=(ITEMS[cur].txt||[]).length;if(L>1){tab=(tab+(k==='ArrowLeft'?L-1:1))%L;setPref(ITEMS[cur].txt[tab].code);history.replaceState(null,'',hashStr());render()}}
 else if(k==='Escape')document.body.classList.remove('reading')});
if(readHash().id)fromHash();else{const n=ITEMS.findIndex(i=>i.id===localStorage.getItem(LK));
 if(innerWidth>760)show(n>=0?n:(VIEW[0]??0),true);else if(n>=0&&els[n])els[n].scrollIntoView({block:'center'})}
</script>
<script type="module">
const FAM='-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif',REF=100,MIN=11,MAX=14;
let measure;
try{const P=await import('https://cdn.jsdelivr.net/npm/@chenglou/pretext@0.0.9/+esm');
 measure=(t,f)=>P.measureNaturalWidth(P.prepareWithSegments(t,f));window.__fitEngine='pretext'}
catch(e){const c=document.createElement('canvas').getContext('2d');measure=(t,f)=>{c.font=f;return c.measureText(t).width};window.__fitEngine='canvas'}
let cache=new Map();const allT=()=>[...document.querySelectorAll('#list .it .t')];
const wOf=t=>{const f=`600 ${REF}px ${FAM}`,k=t;if(!cache.has(k))cache.set(k,measure(t,f));return cache.get(k)};
function fit(){const ts=allT();const sample=ts[0];if(!sample)return;const avail=sample.clientWidth-2;
 for(const el of ts){const a=el.dataset.cur||el.textContent,z=el.dataset.alt||'';const w=Math.max(wOf(a),z?wOf(z):0);
  const fs=Math.floor(avail*REF/w*10)/10;el.style.fontSize=Math.max(MIN,Math.min(MAX,fs))+'px';
  if(fs<MIN){el.classList.add('clip');el.parentNode.title=a+(z?'\n'+z:'')}else{el.classList.remove('clip');el.parentNode.removeAttribute('title')}}window.__fitDone=(window.__fitDone||0)+1}
fit();
window.__refit=fit;
let lw=0;new ResizeObserver(()=>{const w=document.querySelector('#side').clientWidth;if(w!==lw){lw=w;fit()}}).observe(document.querySelector('#side'));
</script></body></html>
"""


def render_index_html(raw_rows: list[dict], site_title: str = "Forensics Brief") -> str:
    raw_json = json.dumps(raw_rows, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return (
        INDEX_HTML_TEMPLATE.replace("__SITE_TITLE__", site_title).replace("__RAW_JSON__", raw_json)
    )

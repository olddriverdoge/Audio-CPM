import http from 'http'; import fs from 'fs'; import path from 'path';
import puppeteer from 'puppeteer-core';
const ROOT='/home/user/Doubao/chats/38454051142355970/audiocpm-repo';
fs.writeFileSync(path.join(ROOT,'.dbg.html'),'<!doctype html><meta charset="utf-8"><body><script src="/frontend/js/fxlib.js"></script><script src="/frontend/js/scene-renderer.js"></script><script src="/frontend/js/scene2d.js"></script>');
const srv=http.createServer((q,s)=>{const p=path.join(ROOT,q.url.split('?')[0]);
 fs.readFile(p,(e,d)=>{if(e){s.statusCode=404;s.end();return;}
 s.setHeader('content-type',p.endsWith('.js')?'text/javascript':p.endsWith('.html')?'text/html':'image/jpeg');s.end(d);});});
await new Promise(r=>srv.listen(8914,r));
const b=await puppeteer.launch({executablePath:'/usr/local/bin/chromium',headless:true,args:['--no-sandbox','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const p=await b.newPage(); p.on('pageerror',e=>console.log('[E]',e.message));
await p.goto('http://127.0.0.1:8914/.dbg.html');
console.log(JSON.stringify(await p.evaluate(async()=>{
  const cv=document.createElement('canvas'); document.body.appendChild(cv);
  const r=new Scene2D(cv);
  const sc={v:'1.2',canvas:[720,720],tag:'forest',layers:[{id:'g',type:'base',src:'/packaging/tests/.gray.jpg',text_boxes:[],params:{},bindings:{}}],pool:[]};
  await r.load(sc,'/packaging/tests/.gray.jpg',{seed:3});
  r.layers=[{id:'cu',type:'particle',element:'star',tint:'#ffcc33',count:1,region:[0.3,0.3,0.7,0.8],params:{size:0.06,size_depth:0,life:9,sway:0.04,alpha:1,alpha_far:1},bindings:{}}];
  r.setAudio({bass:.6,mid:.6,high:.6,onset:.4});
  // 统计 drawImage 调用
  const g=r.ctx; const orig=g.drawImage.bind(g); let calls=0; let sizes=[];
  let alphas=[]; g.drawImage=function(...a){calls++; if(a.length>=5) sizes.push([Math.round(a[3]),Math.round(a[4])]); if(a.length>=9||a.length===5) alphas.push(+g.globalAlpha.toFixed(3)); return orig(...a);};
  r.drawAt(4);
  g.drawImage=orig;
  const d=r.ctx.getImageData(0,0,720,720).data; let mx=0,warm=0; for(let i=0;i<d.length;i+=4){const dd=d[i]-d[i+2]; if(dd>mx)mx=dd; if(dd>25&&d[i]>60)warm++;} return {calls, sizes: sizes.slice(-3), alphas: alphas.slice(-3), maxrb: mx, warm, layers:r.layers.length};
}),null,1));
await b.close(); srv.close(); process.exit(0);

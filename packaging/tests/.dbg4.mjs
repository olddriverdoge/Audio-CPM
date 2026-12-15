import http from 'http'; import fs from 'fs'; import path from 'path';
import puppeteer from 'puppeteer-core';
const ROOT='/home/user/Doubao/chats/38454051142355970/audiocpm-repo';
fs.writeFileSync(path.join(ROOT,'.dbg.html'),'<!doctype html><meta charset="utf-8"><body><script src="/frontend/js/fxlib.js"></script><script src="/frontend/js/scene-renderer.js"></script><script src="/frontend/js/scene2d.js"></script>');
const srv=http.createServer((q,s)=>{const p=path.join(ROOT,q.url.split('?')[0]);
 fs.readFile(p,(e,d)=>{if(e){s.statusCode=404;s.end();return;}
 s.setHeader('content-type',p.endsWith('.js')?'text/javascript':p.endsWith('.html')?'text/html':'image/jpeg');s.end(d);});});
await new Promise(r=>srv.listen(8913,r));
const b=await puppeteer.launch({executablePath:'/usr/local/bin/chromium',headless:true,args:['--no-sandbox','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const p=await b.newPage(); p.on('pageerror',e=>console.log('[E]',e.message));
await p.goto('http://127.0.0.1:8913/.dbg.html');
console.log(JSON.stringify(await p.evaluate(async()=>{
  const cv=document.createElement('canvas'); document.body.appendChild(cv);
  const r=new Scene2D(cv);
  const sc={v:'1.2',canvas:[720,720],tag:'forest',layers:[{id:'g',type:'base',src:'/packaging/tests/.gray.jpg',text_boxes:[],params:{},bindings:{}}],pool:[]};
  await r.load(sc,'/packaging/tests/.gray.jpg',{seed:3});
  const one={id:'cu',type:'particle',element:'pollen',custom:'金',tint:'#ffcc33',motion:'rise',count:1,region:[0.3,0.3,0.7,0.8],params:{size:0.05,size_depth:0,life:9,sway:0.04,alpha:0.95,alpha_far:0.95},bindings:{}};
  r.layers=[one]; r.setAudio({bass:.4,mid:.4,high:.4,onset:.2});
  const out={layers:r.layers.length, spr: !!r.img};
  r.drawAt(3);
  const d=r.ctx.getImageData(0,0,720,720).data;
  let sum=0,maxw=0,warm=0;
  for(let i=0;i<d.length;i+=4){sum+=d[i]+d[i+1]+d[i+2]; if(d[i]-d[i+2]>maxw)maxw=d[i]-d[i+2]; if(d[i]-d[i+2]>40&&d[i]>70)warm++;}
  out.sum=sum; out.maxw=maxw; out.warm=warm;
  // sprite 检查
  const s=document.createElement('canvas'); s.width=96;s.height=96;
  return out;
}),null,1));
await b.close(); srv.close(); process.exit(0);

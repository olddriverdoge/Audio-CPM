import http from 'http'; import fs from 'fs'; import path from 'path';
import puppeteer from 'puppeteer-core';
const ROOT='/home/user/Doubao/chats/38454051142355970/audiocpm-repo';
fs.writeFileSync(path.join(ROOT,'.dbg.html'), '<!doctype html><meta charset="utf-8"><body><script src="/frontend/js/scene-renderer.js"></script><script src="/frontend/js/scene2d.js"></script>');
const srv=http.createServer((q,s)=>{const p=path.join(ROOT,q.url.split('?')[0]);
 fs.readFile(p,(e,d)=>{if(e){s.statusCode=404;s.end();return;}
 s.setHeader('content-type',p.endsWith('.js')?'text/javascript':p.endsWith('.html')?'text/html':'image/jpeg');s.end(d);});});
await new Promise(r=>srv.listen(8912,r));
const b=await puppeteer.launch({executablePath:'/usr/local/bin/chromium',headless:true,args:['--no-sandbox','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const p=await b.newPage(); p.on('pageerror',e=>console.log('[E]',e.message));
await p.goto('http://127.0.0.1:8912/.dbg.html');
console.log(JSON.stringify(await p.evaluate(async()=>{
  const cv=document.createElement('canvas'); document.body.appendChild(cv);
  const r=new Scene2D(cv);
  const sc={v:'1.1',canvas:[720,720],tag:'x',layers:[
    {id:'g',type:'base',src:'/packaging/tests/.gray.jpg',text_boxes:[],params:{},bindings:{}},
    {id:'p',type:'particle',element:'leaf',count:1,motion:'fall',region:[0.30,0.15,0.70,0.85],
     params:{life:9,size:0.05,size_depth:0,sway:0.05,alpha:0.9,alpha_far:0.9},bindings:{}}],pool:[]};
  await r.load(sc,'/packaging/tests/.gray.jpg',{seed:11});
  r.setAudio({bass:.5,mid:.5,high:.5,onset:.3});
  const parts=r.layers.slice(); const out=[];
  for (const t of [1,2,3,4,5,6,7,8]) {
    r.layers=[]; r.drawAt(t); const base=r.ctx.getImageData(0,0,720,720).data;
    r.layers=parts; r.drawAt(t); const d=r.ctx.getImageData(0,0,720,720).data;
    let n=0,sx=0,sy=0,mn=1e9,mx=-1e9;
    for(let i=0;i<d.length;i+=4){const dv=Math.abs(d[i]-base[i])+Math.abs(d[i+1]-base[i+1])+Math.abs(d[i+2]-base[i+2]);
      if(dv>20){const q=i/4,y=(q/720)|0; sx+=q%720; sy+=y; n++; if(y<mn)mn=y; if(y>mx)mx=y;}}
    out.push({t,n,cy:n?+(sy/n).toFixed(1):0,y0:n?mn:0,y1:n?mx:0,life:r.layers[0].params.life});
  }
  return out;
}),null,1));
await b.close(); srv.close(); process.exit(0);

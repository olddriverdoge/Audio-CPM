import http from 'http'; import fs from 'fs'; import path from 'path';
import puppeteer from 'puppeteer-core';
const ROOT='/home/user/Doubao/chats/38454051142355970/audiocpm-repo';
fs.writeFileSync(path.join(ROOT,'.dbg.html'), '<!doctype html><meta charset="utf-8"><body><script src="/frontend/js/scene-renderer.js"></script><script src="/frontend/js/scene2d.js"></script>');
const srv=http.createServer((q,s)=>{const p=path.join(ROOT, q.url.split('?')[0]);
  fs.readFile(p,(e,d)=>{if(e){s.statusCode=404;s.end();return;}
  s.setHeader('content-type', p.endsWith('.js')?'text/javascript':p.endsWith('.html')?'text/html':'image/jpeg'); s.end(d);});});
await new Promise(r=>srv.listen(8911,r));
const b=await puppeteer.launch({executablePath:'/usr/local/bin/chromium',headless:true,args:['--no-sandbox','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const p=await b.newPage();
p.on('console',m=>console.log('[c]',m.text())); p.on('pageerror',e=>console.log('[E]',e.message));
await p.goto('http://127.0.0.1:8911/.dbg.html');
const out=await p.evaluate(async()=>{
  const cv=document.createElement('canvas'); document.body.appendChild(cv);
  const r=new Scene2D(cv);
  const sc={v:'1.1',canvas:[720,720],tag:'x',layers:[
    {id:'g',type:'base',src:'/packaging/tests/.gray.jpg',text_boxes:[],params:{},bindings:{}},
    {id:'p',type:'particle',element:'leaf',count:1,motion:'fall',region:[0.3,0.2,0.7,0.8],
     params:{life:9,size:0.05,size_depth:0,sway:0.05,alpha:0.9,alpha_far:0.9},bindings:{}}],pool:[]};
  await r.load(sc,'/packaging/tests/.gray.jpg',{seed:3});
  const info={nLayers:r.layers.length, lay:r.layers.map(l=>({el:l.element,count:l.count,p:l.params})), w:cv.width, img:!!r.img};
  try {
    r.setAudio({bass:0.5,mid:0.5,high:0.5,onset:0.2});
    r.drawAt(1);
    const d=r.ctx.getImageData(0,0,cv.width,cv.height).data;
    let mx=0,s=0; for(let i=0;i<d.length;i+=4){const v=d[i]*0.3+d[i+1]*0.6+d[i+2]*0.1; if(v>mx)mx=v; s+=v;}
    info.max=mx; info.mean=s/(d.length/4);
  } catch(e) { info.err = String(e); }
  return info;
});
console.log(JSON.stringify(out,null,1));
await b.close(); srv.close(); process.exit(0);

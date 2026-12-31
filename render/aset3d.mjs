// Render segmen animasi aset 3D chalidade di server (GitHub Actions).
// Aset 3D oleh chalidade, https://github.com/chalidade/character-3d
// Gratis termasuk komersial, wajib kredit, aset tidak boleh dijual ulang.
// Pakai: node aset3d.mjs seg.json  -> frame JPG di seg.outdir
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, existsSync } from 'node:fs';
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';

const seg = JSON.parse(await readFile(process.argv[2], 'utf8'));
const work = seg.workdir || 'work/aset3d';
mkdirSync(work, { recursive: true }); mkdirSync(seg.outdir, { recursive: true });
const RAW = 'https://raw.githubusercontent.com/chalidade/character-3d/main/';
async function dl(url, path) {
  if (existsSync(path)) return;
  const r = await fetch(url); if (!r.ok) throw new Error('unduh gagal ' + url + ' ' + r.status);
  writeFileSync(path, Buffer.from(await r.arrayBuffer()));
}
await dl(RAW + 'katalog.json', join(work, 'katalog.json'));
const katalog = JSON.parse(await readFile(join(work, 'katalog.json'), 'utf8')).aset;
const byId = Object.fromEntries(katalog.map(a => [a.id, a]));
const picked = seg.assets.map(id => byId[id]).filter(Boolean);
for (const f of ['character.js', 'materials.js', 'vehicle.js', 'building.js', 'furniture.js'])
  await dl(RAW + 'src/' + f, join(work, f));
await dl('https://cdn.jsdelivr.net/npm/three@0.180.0/build/three.module.js', join(work, 'three.module.js'));
await dl('https://cdn.jsdelivr.net/npm/three@0.180.0/examples/jsm/loaders/GLTFLoader.js', join(work, 'GLTFLoader.js'));
await dl('https://cdn.jsdelivr.net/npm/three@0.180.0/examples/jsm/utils/BufferGeometryUtils.js', join(work, 'BufferGeometryUtils.js'));
for (const a of picked) {
  await dl(RAW + a.file, join(work, a.file.split('/').pop()));
  if (a.gerak) await dl(RAW + a.gerak, join(work, a.gerak.split('/').pop()));
}
const html = `<!doctype html><meta charset=utf-8><style>body{margin:0}</style>
<script type="importmap">{"imports":{"three":"/three.module.js","three/addons/loaders/GLTFLoader.js":"/GLTFLoader.js"}}</script>
<canvas id=c width=${seg.w} height=${seg.h}></canvas>
<script type="module">
import * as THREE from 'three';
import { Character } from '/character.js';
import { Vehicle } from '/vehicle.js';
import { Building } from '/building.js';
import { Furniture } from '/furniture.js';
const seg=${JSON.stringify(seg)}, picked=${JSON.stringify(picked)};
const renderer=new THREE.WebGLRenderer({canvas:document.getElementById('c'),antialias:true,preserveDrawingBuffer:true});
renderer.shadowMap.enabled=true;
const night=seg.night, scene=new THREE.Scene();
scene.background=new THREE.Color(night?0x1b2340:0x87b5d6); scene.fog=new THREE.Fog(night?0x1b2340:0x87b5d6,26,60);
const cam=new THREE.PerspectiveCamera(42,seg.w/seg.h,0.1,100);
scene.add(new THREE.HemisphereLight(night?0x8fa8ff:0xcfe8ff,0x5a6a44,night?0.75:1.1));
const sun=new THREE.DirectionalLight(night?0xbdd0ff:0xfff2d8,night?1.4:2.4);
sun.position.set(6,10,6);sun.castShadow=true;sun.shadow.mapSize.set(1024,1024);
sun.shadow.camera.left=-12;sun.shadow.camera.right=12;sun.shadow.camera.top=12;sun.shadow.camera.bottom=-12;scene.add(sun);
const ground=new THREE.Mesh(new THREE.CircleGeometry(32,48),new THREE.MeshStandardMaterial({color:night?0x3d5a3a:0x7fae56,roughness:1}));
ground.rotation.x=-Math.PI/2;ground.receiveShadow=true;scene.add(ground);
const road=new THREE.Mesh(new THREE.PlaneGeometry(44,3.4),new THREE.MeshStandardMaterial({color:0x4a4a52,roughness:1}));
road.rotation.x=-Math.PI/2;road.position.set(0,0.01,2.7);road.receiveShadow=true;scene.add(road);
const slots={karakter:[[0,1.1],[-1.7,0.6],[1.8,0.8]],hantu:[[3.2,-2.4]],hewan:[[1.5,2.3]],bangunan:[[-1.2,-6.8],[5.2,-7.4]],lapak:[[-4.2,-4.6]],kendaraan:[[2.7,0.5]],properti:[[-4.3,-1.2]],perabot:[[-2.6,-2.2]],perintilan:[[2.2,-1.6]],baju:[[0,1.1]]};
const idx={},actors=[];
for(const a of picked){
 const Cls=a.kelas==='Vehicle'?Vehicle:a.kelas==='Furniture'?Furniture:a.kelas==='Building'?Building:Character;
 let obj;
 if(a.gerak&&Cls===Character){const owner=await Character.load('/'+a.gerak.split('/').pop());obj=await Character.load('/'+a.file.split('/').pop(),{clips:owner});}
 else obj=await Cls.load('/'+a.file.split('/').pop());
 const sl=slots[a.jenis]||[[0,0]],si=idx[a.jenis]=(idx[a.jenis]||0);idx[a.jenis]++;
 const pos=sl[Math.min(si,sl.length-1)];
 if(obj.position&&obj.position.set)obj.position.set(pos[0],0,pos[1]);
 if(a.jenis==='kendaraan')obj.object.rotation.y=-0.7;
 if(a.jenis==='bangunan')obj.object.rotation.y=0.22;
 scene.add(obj.object);actors.push({a,obj});
}
window.__ready=true;let lastT=0,acted=false;
window.__frame=function(t){
 const dt=Math.min(0.05,Math.max(0.001,t-lastT||0.033));lastT=t;
 const local=Math.min(1,t/seg.dur);
 actors.forEach((ac,ai)=>{const o=ac.obj,jenis=ac.a.jenis;try{
  if(['karakter','hantu','hewan','baju'].includes(jenis)){
   if(jenis==='hantu'&&o.float)o.float();
   if(ai===0&&jenis!=='hantu'){
    if(local<0.45)o.move(0.5*(Math.abs(o.position.x)>2.1?-1:1),0.08,seg.expr==='panik');
    else{o.move(0,0,false);if(o.talk)o.talk(0.2);
     if(!acted){acted=true;if(seg.expr==='ketawa'&&o.dance)o.dance();else if(seg.expr==='kaget'&&o.jump)o.jump();else if(o.wave)o.wave();}}
   }else if(jenis==='hewan')o.move(Math.sin(t*0.7+ai)>0?0.35:-0.3,0.04,false);
   else if(jenis==='hantu')o.move(local>0.3?-0.3:0,local>0.3?0.22:0,false);
   else o.move(0,0,false);
   if(o.express&&jenis!=='hewan')o.express(seg.expr==='ketawa'?'laughing':seg.expr==='kaget'?'surprised':seg.expr==='panik'?'afraid':seg.expr==='sedih'?'sad':seg.expr==='marah'?'angry':seg.expr==='mikir'?'thinking':'happy');
   o.update(dt);
  }else if(jenis==='kendaraan')o.update(dt,actors[0]?actors[0].obj:null);
  else if(o.update)o.update(dt);
 }catch(e){}});
 cam.position.set(Math.sin((seg.t0+t)*0.32)*1.7,2.15+Math.sin((seg.t0+t)*0.45)*0.22,10.6-Math.min(1.6,(seg.t0+t)*0.09));
 cam.lookAt(0.25,1.15,0);renderer.render(scene,cam);
};
window.__frame(0);
</script>`;
writeFileSync(join(work, 'index.html'), html);
const mime = { '.js': 'text/javascript', '.glb': 'model/gltf-binary', '.html': 'text/html', '.json': 'application/json' };
const server = createServer(async (req, res) => {
  const name = decodeURIComponent(req.url.split('?')[0]).slice(1) || 'index.html';
  try { const data = await readFile(join(work, name)); res.writeHead(200, { 'Content-Type': mime[extname(name)] || 'application/octet-stream' }); res.end(data); }
  catch { res.writeHead(404); res.end(); }
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const chromeBin = process.env.CHROME_BIN || ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser'].find(b => {
  try { return spawn(b, ['--version'], { stdio: 'ignore' }).pid > 0; } catch { return false; }
}) || 'google-chrome';
const p = spawn(chromeBin, ['--headless=new', '--no-sandbox', '--use-gl=swiftshader', '--enable-unsafe-swiftshader',
  '--remote-debugging-port=0', `--window-size=${seg.w},${seg.h}`, 'about:blank'], { stdio: ['ignore', 'pipe', 'pipe'] });
let wsUrl = null;
p.stderr.on('data', d => { const m = String(d).match(/DevTools listening on (ws:\S+)/); if (m) wsUrl = m[1]; });
const wait = ms => new Promise(r => setTimeout(r, ms));
for (let i = 0; i < 100 && !wsUrl; i++) await wait(200);
const list = await (await fetch(wsUrl.replace('ws://', 'http://').split('/devtools')[0] + '/json')).json();
const sock = new WebSocket(list[0].webSocketDebuggerUrl);
await new Promise(r => sock.onopen = r);
let id = 0; const pend = new Map();
sock.onmessage = e => { const m = JSON.parse(e.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { const i = ++id; pend.set(i, r); sock.send(JSON.stringify({ id: i, method, params })); });
await send('Page.enable'); await send('Runtime.enable');
await send('Page.navigate', { url: `http://127.0.0.1:${port}/index.html` });
for (let i = 0; i < 600; i++) {
  const r = await send('Runtime.evaluate', { expression: 'window.__ready===true', returnByValue: true });
  if (r.result?.result?.value) break; await wait(300);
}
const fps = seg.fps || 15, n = Math.max(1, Math.round(seg.dur * fps));
for (let f = 0; f < n; f++) {
  const r = await send('Runtime.evaluate', { expression: `window.__frame(${(f / fps).toFixed(3)});document.getElementById('c').toDataURL('image/jpeg',0.85)`, returnByValue: true });
  const url = r.result?.result?.value;
  if (!url) throw new Error('frame gagal ' + f);
  writeFileSync(join(seg.outdir, 'f' + String(f).padStart(5, '0') + '.jpg'), Buffer.from(url.split(',')[1], 'base64'));
}
console.log('aset3d frames', n, picked.map(a => a.id).join(','));
p.kill(); server.close(); process.exit(0);

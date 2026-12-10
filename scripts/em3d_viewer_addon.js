(function(){
let yaw=-0.52, pitch=0.58, zoom=1.0, dragging=false, lx=0, ly=0;
window.resetEm3d=function(){yaw=-0.52;pitch=0.58;zoom=1.0;window.renderEm3d();};
window.renderEm3d=function(){
  const cv=document.getElementById('cv-em3d');
  if(!cv || typeof EM3D_SCENE==='undefined' || !EM3D_SCENE.boxes) return;
  const ctx=cv.getContext('2d'), W=cv.width, H=cv.height;
  ctx.clearRect(0,0,W,H);
  const cx0=62.4, cy0=62.0, cz0=0.12;
  const cy=Math.cos(yaw), sy=Math.sin(yaw), cp=Math.cos(pitch), sp=Math.sin(pitch);
  const proj=(x,y,z)=>{
    const dx=(x-cx0), dy=(y-cy0), dz=(z-cz0)*8.5;
    const x1=dx*cy - dy*sy;
    const y1=dx*sy + dy*cy;
    const y2=y1*cp - dz*sp;
    const z2=y1*sp + dz*cp;
    const s=15.5*zoom;
    return [W*0.5 + x1*s, H*0.52 + y2*s, z2];
  };
  const colors={
    'FR4_SUBSTRATE':'rgba(16,185,129,0.16)',
    'IN1_GND_PLANE':'rgba(56,189,248,0.22)',
    'F_CU_SUBG_TRACE':'rgba(245,158,11,0.88)',
    'PI_C4':'rgba(96,165,250,0.92)',
    'PI_L1':'rgba(192,132,252,0.95)',
    'PI_C5':'rgba(96,165,250,0.92)',
    'PORT1_J3_50R':'rgba(244,63,94,0.95)',
    'PORT2_U4_50R':'rgba(244,63,94,0.95)'
  };
  const boxes=[...EM3D_SCENE.boxes].sort((a,b)=>{
    const za=proj((a.x1+a.x2)/2,(a.y1+a.y2)/2,(a.z1+a.z2)/2)[2];
    const zb=proj((b.x1+b.x2)/2,(b.y1+b.y2)/2,(b.z1+b.z2)/2)[2];
    return za-zb;
  });
  boxes.forEach(b=>{
    const p=[
      proj(b.x1,b.y1,b.z1), proj(b.x2,b.y1,b.z1), proj(b.x2,b.y2,b.z1), proj(b.x1,b.y2,b.z1),
      proj(b.x1,b.y1,b.z2), proj(b.x2,b.y1,b.z2), proj(b.x2,b.y2,b.z2), proj(b.x1,b.y2,b.z2)
    ];
    ctx.fillStyle=colors[b.name]||'rgba(148,163,184,0.35)';
    ctx.strokeStyle=b.name==='FR4_SUBSTRATE'?'rgba(52,211,153,0.45)':'rgba(226,232,240,0.35)';
    ctx.lineWidth=1;
    [[4,5,6,7],[0,1,5,4],[1,2,6,5],[2,3,7,6],[3,0,4,7]].forEach(f=>{
      ctx.beginPath();
      f.forEach((idx,i)=>i?ctx.lineTo(p[idx][0],p[idx][1]):ctx.moveTo(p[idx][0],p[idx][1]));
      ctx.closePath();ctx.fill();ctx.stroke();
    });
  });
  (EM3D_SCENE.vias||[]).forEach(v=>{
    const a=proj(v.x,v.y,v.z1), b=proj(v.x,v.y,v.z2);
    ctx.strokeStyle='#fbbf24';ctx.lineWidth=2.0;
    ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.stroke();
  });
  const freqMhz=parseFloat((document.getElementById('em3d-freq')||{value:'915'}).value);
  const k=2*Math.PI*(freqMhz*1e6)*Math.sqrt(3.4)/299792458;
  for(let x=50.73;x<=74.08;x+=0.65){
    const xm=(x-50.73)*1e-3;
    const env=freqMhz>1500 ? Math.exp(-xm*110)*Math.abs(Math.cos(k*xm)) : 0.85+0.15*Math.cos(k*xm);
    const pt=proj(x,61.29,0.235);
    ctx.fillStyle=freqMhz>1500?`rgba(244,63,94,${0.25+0.65*env})`:`rgba(16,185,129,${0.3+0.65*env})`;
    ctx.beginPath();ctx.arc(pt[0],pt[1],2.4+3.2*env,0,2*Math.PI);ctx.fill();
  }
  const lbls=[['Port 1: J3.1 (50R)',50.73,61.29,0.30,'#fda4af'],['Pi-Match C4/L1/C5',62.53,62.8,0.32,'#c4b5fd'],['Port 2: U4.3 (SI4463)',74.08,61.29,0.30,'#fda4af']];
  ctx.font='bold 11px monospace';
  lbls.forEach(([t,x,y,z,c])=>{const p=proj(x,y,z);ctx.fillStyle=c;ctx.fillText(t,p[0]-36,p[1]-6);});
  const leg=[['#f59e0b','F.Cu Microstrip'],['#fbbf24','39 GND Vias'],['#c084fc','Pi-Match L1/C4/C5'],['#f43f5e','50R Ports']];
  leg.forEach(([c,t],i)=>{const lx0=12+i*140;ctx.fillStyle=c;ctx.fillRect(lx0,H-18,10,10);ctx.fillStyle='#cbd5e1';ctx.fillText(t,lx0+14,H-9);});
};
window.addEventListener('DOMContentLoaded',()=>{
  const cv=document.getElementById('cv-em3d');if(!cv)return;
  cv.addEventListener('mousedown',e=>{dragging=true;lx=e.clientX;ly=e.clientY;cv.style.cursor='grabbing';});
  window.addEventListener('mouseup',()=>{dragging=false;if(cv)cv.style.cursor='grab';});
  window.addEventListener('mousemove',e=>{if(!dragging)return;yaw+=(e.clientX-lx)*0.01;pitch=Math.max(-1.4,Math.min(1.4,pitch+(e.clientY-ly)*0.01));lx=e.clientX;ly=e.clientY;window.renderEm3d();});
  cv.addEventListener('touchstart',e=>{if(e.touches.length===1){dragging=true;lx=e.touches[0].clientX;ly=e.touches[0].clientY;}},{passive:true});
  window.addEventListener('touchend',()=>{dragging=false;});
  window.addEventListener('touchmove',e=>{if(!dragging||e.touches.length!==1)return;yaw+=(e.touches[0].clientX-lx)*0.01;pitch=Math.max(-1.4,Math.min(1.4,pitch+(e.touches[0].clientY-ly)*0.01));lx=e.touches[0].clientX;ly=e.touches[0].clientY;window.renderEm3d();},{passive:true});
  cv.addEventListener('wheel',e=>{e.preventDefault();zoom=Math.max(0.5,Math.min(2.6,zoom*(e.deltaY<0?1.12:0.89)));window.renderEm3d();});
  window.renderEm3d();
});
const prevRender=window.renderAllCharts;
window.renderAllCharts=function(){if(prevRender)prevRender();if(window.renderEm3d)window.renderEm3d();};
})();

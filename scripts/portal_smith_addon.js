(function(){
function cmul(a,b){return [a[0]*b[0]-a[1]*b[1],a[0]*b[1]+a[1]*b[0]];}
function cdiv(a,b){const d=b[0]*b[0]+b[1]*b[1];return d?[(a[0]*b[0]+a[1]*b[1])/d,(a[1]*b[0]-a[0]*b[1])/d]:[0,0];}
function cadd(a,b){return [a[0]+b[0],a[1]+b[1]];}
function csub(a,b){return [a[0]-b[0],a[1]-b[1]];}
function cabs(a){return Math.hypot(a[0],a[1]);}
function mmul(A,B){return [[cadd(cmul(A[0][0],B[0][0]),cmul(A[0][1],B[1][0])),cadd(cmul(A[0][0],B[0][1]),cmul(A[0][1],B[1][1]))],[cadd(cmul(A[1][0],B[0][0]),cmul(A[1][1],B[1][0])),cadd(cmul(A[1][0],B[0][1]),cmul(A[1][1],B[1][1]))]];}
function ustrip(w,h,er){const u=Math.max(w,0.05)/Math.max(h,0.05);const ee=u<=1?0.5*(er+1)+0.5*(er-1)*(Math.pow(1+12/u,-0.5)+0.04*Math.pow(1-u,2)):0.5*(er+1)+0.5*(er-1)*Math.pow(1+12/u,-0.5);const z0=u<=1?(60/Math.sqrt(ee))*Math.log(8/u+0.25*u):(120*Math.PI)/(Math.sqrt(ee)*(u+1.393+0.667*Math.log(u+1.444)));return [Math.max(15,z0-2.4),ee];}
function abcdLine(f,lenMm,wMm,hMm,er){const[z0,ee]=ustrip(wMm,hMm,er);const beta=2*Math.PI*f*Math.sqrt(ee)/299792458;const ad=(Math.PI*f/299792458)*(er/Math.sqrt(ee))*((ee-1)/Math.max(er-1,0.1))*0.02;const ac=Math.sqrt(Math.PI*f*4e-7*Math.PI/5.8e7)/Math.max(z0*wMm*1e-3,1e-6);const a=(ac+ad)*lenMm*1e-3,b=beta*lenMm*1e-3;const ch=[Math.cosh(a)*Math.cos(b),Math.sinh(a)*Math.sin(b)],sh=[Math.sinh(a)*Math.cos(b),Math.cosh(a)*Math.sin(b)];return [[ch,[z0*sh[0],z0*sh[1]]],[[sh[0]/z0,sh[1]/z0],ch]];}
function cascadeGamma(f,c4,l1,c5,lrf,wrf,lm,wm,h,er,zl){
  const w=2*Math.PI*f;
  const t1=abcdLine(f,lrf*0.62,wrf,h,er),t2=abcdLine(f,lm*0.62,wm,h,er);
  const ycap=c=>{const xc=1/Math.max(w*c,1e-18);const zc=[Math.max(0.05,xc/240),w*0.25e-9-xc];return cadd(cdiv([1,0],zc),[0,w*0.06e-12]);};
  const zcore=[0.12+(w*l1/38)*Math.sqrt(Math.max(f,1e6)/900e6),w*l1];
  const cpar=1/(Math.pow(2*Math.PI*5.2e9,2)*Math.max(l1,1e-12));
  const zind=cdiv([1,0],cadd(cdiv([1,0],zcore),[0,w*cpar]));
  let m=mmul(t1,[[[1,0],[0,0]],[ycap(c4),[1,0]]]);
  m=mmul(m,[[[1,0],zind],[[0,0],[1,0]]]);
  m=mmul(m,[[[1,0],[0,0]],[ycap(c5),[1,0]]]);
  m=mmul(m,t2);
  const num=cadd(cmul(m[0][0],zl),m[0][1]),den=cadd(cmul(m[1][0],zl),m[1][1]);
  const zin=cdiv(num,den);
  const g=cdiv(csub(zin,[50,0]),cadd(zin,[50,0]));
  const s21=cdiv([2*Math.sqrt(50*Math.max(zl[0],1)),0],cadd(cadd(num,cmul(m[1][0],[50*zl[0],50*zl[1]])),cmul(m[1][1],[50,0])));
  return {g:g,s11:20*Math.log10(Math.max(cabs(g),1e-6)),s21:20*Math.log10(Math.max(cabs(s21),1e-6))};
}
window.resetBench=function(){
  const b=WAVEFORMS.rf_pi_match.cad_bom;
  document.getElementById('sl-c4').value=b.C4_pf;
  document.getElementById('sl-l1').value=b.L1_nh;
  document.getElementById('sl-c5').value=b.C5_pf;
  document.getElementById('sl-h').value=0.2104;
  document.getElementById('sl-er').value=4.6;
  window.renderSmith();
};
window.renderSmith=function(){
  const cv=document.getElementById('cv-smith');if(!cv)return;
  const ctx=cv.getContext('2d'),W=cv.width,H=cv.height,cx=W/2,cy=H/2,R=Math.min(W,H)/2-28;
  ctx.clearRect(0,0,W,H);
  const toPx=(gr,gi)=>[cx+gr*R,cy-gi*R];
  ctx.save();ctx.beginPath();ctx.arc(cx,cy,R,0,2*Math.PI);ctx.clip();
  ctx.fillStyle='#06090f';ctx.fillRect(0,0,W,H);
  [0.2,0.5,1,2,5].forEach(r=>{const rc=r/(1+r),rr=1/(1+r);ctx.strokeStyle=r===1?'#334155':'#162032';ctx.lineWidth=r===1?1.4:1;ctx.beginPath();ctx.arc(cx+rc*R,cy,rr*R,0,2*Math.PI);ctx.stroke();});
  [0.5,1,2].forEach(x=>{const xr=1/x;[1,-1].forEach(s=>{ctx.strokeStyle='#162032';ctx.lineWidth=1;ctx.beginPath();ctx.arc(cx+R,cy-s*xr*R,xr*R,0,2*Math.PI);ctx.stroke();});});
  ctx.strokeStyle='#1e293b';ctx.beginPath();ctx.moveTo(cx-R,cy);ctx.lineTo(cx+R,cy);ctx.stroke();
  [{g:0.333,c:'rgba(239,68,68,0.45)'},{g:0.2,c:'rgba(16,185,129,0.45)'}].forEach(v=>{ctx.save();ctx.setLineDash([4,4]);ctx.strokeStyle=v.c;ctx.beginPath();ctx.arc(cx,cy,v.g*R,0,2*Math.PI);ctx.stroke();ctx.restore();});
  const rf=WAVEFORMS.rf_pi_match,b=rf.cad_bom,ld=document.getElementById('rf-load').value,zl=ld==='50ohm'?[50,0]:[38,-22];
  const c4=parseFloat(document.getElementById('sl-c4').value),l1=parseFloat(document.getElementById('sl-l1').value),c5=parseFloat(document.getElementById('sl-c5').value),h=parseFloat(document.getElementById('sl-h').value),er=parseFloat(document.getElementById('sl-er').value);
  ['c4','l1','c5','h','er'].forEach(k=>{document.getElementById('vl-'+k).textContent=document.getElementById('sl-'+k).value;});
  const baseCurve=rf.curves[ld==='50ohm'?'v1_2_tuned_50ohm':'v1_2_tuned_si4463'];
  ctx.strokeStyle='rgba(148,163,184,0.45)';ctx.lineWidth=1.5;ctx.setLineDash([4,3]);ctx.beginPath();
  rf.freq_mhz.forEach((fm,i)=>{const[px,py]=toPx(baseCurve.s11_re[i],baseCurve.s11_im[i]);i?ctx.lineTo(px,py):ctx.moveTo(px,py);});
  ctx.stroke();ctx.setLineDash([]);
  let wS11=-99,wH2=-99;const pts=[];
  rf.freq_mhz.forEach(fm=>{
    const res=cascadeGamma(fm*1e6,c4*1e-12,l1*1e-9,c5*1e-12,b.subg_rf_mm,b.subg_rf_w_mm,b.subg_match_mm,b.subg_match_w_mm,h,er,zl);
    pts.push({fm:fm,g:res.g,s11:res.s11,s21:res.s21});
    if((fm>=865&&fm<=868)||(fm>=902&&fm<=928)){if(res.s11>wS11)wS11=res.s11;}
    if(fm>=1730&&fm<=1856){if(res.s21>wH2)wH2=res.s21;}
  });
  ctx.strokeStyle='#10b981';ctx.lineWidth=2.4;ctx.beginPath();
  pts.forEach((p,i)=>{const[px,py]=toPx(p.g[0],p.g[1]);i?ctx.lineTo(px,py):ctx.moveTo(px,py);});
  ctx.stroke();
  [866.5,915].forEach((mf,idx)=>{
    let best=pts[0];pts.forEach(p=>{if(Math.abs(p.fm-mf)<Math.abs(best.fm-mf))best=p;});
    const[px,py]=toPx(best.g[0],best.g[1]);
    ctx.fillStyle=idx?'#c084fc':'#38bdf8';ctx.beginPath();ctx.arc(px,py,5,0,2*Math.PI);ctx.fill();
    ctx.fillStyle='#e2e8f0';ctx.font='bold 11px monospace';ctx.fillText(mf+'M',px+7,py+4);
  });
  ctx.restore();
  ctx.strokeStyle='#334155';ctx.lineWidth=1.5;ctx.beginPath();ctx.arc(cx,cy,R,0,2*Math.PI);ctx.stroke();
  const st=document.getElementById('rd-smith');
  const ok=(wS11<=-10)&&(wH2<=-18);
  st.innerHTML='Worst Dual-ISM S11: <strong style=color:'+(wS11<=-10?'#3fb950':'#f85149')+'>'+wS11.toFixed(2)+' dB</strong> | Worst H2 S21: <strong style=color:'+(wH2<=-18?'#3fb950':'#f85149')+'>'+wH2.toFixed(2)+' dB</strong> | Status: <strong style=color:'+(ok?'#3fb950':'#f85149')+'>'+(ok?'PASS':'BREAK')+'</strong>';
};
const origRender=window.renderAllCharts;
window.renderAllCharts=function(){if(origRender)origRender();if(window.renderSmith)window.renderSmith();};
})();

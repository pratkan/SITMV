(function(){
window.setLens=function(mode){
  const notes={
    'all':'Showing complete cross-domain verification twin (all 4 physics solvers + 12/12 mutation kill matrix).',
    'rf':'RF & Microwave PI Lens: Highlighting 3D openEMS FDTD (866.5/915 MHz), SI4463 38-22j match, Kramers-Kronig causality (0.0009%), and +20 dBm PA harmonics.',
    'ms':'Mixed-Signal & Power Integrity Lens: Highlighting DC-biased Rogue-Wave PDN droop (28.76 mV), differential AAF CMRR (78.92 dB), and 915 MHz RFI immunity.',
    'dfm':'DFM, Reliability & Supply-Chain Lens: Highlighting 0402 meniscus symmetry (0.0%), 4L copper balance, 12/12 mutation kill matrix, and Sigstore/Rekor SHA-256 proofs.'
  };
  const el=document.getElementById('lens-note');
  if(el) el.textContent=notes[mode]||notes.all;
  document.querySelectorAll('.lens-card').forEach(c=>{
    const tags=(c.getAttribute('data-lens')||'').split(' ');
    c.style.display=(mode==='all'||tags.includes(mode))?'block':'none';
  });
};
})();

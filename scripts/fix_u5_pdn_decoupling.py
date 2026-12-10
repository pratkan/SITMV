import math, pcbnew
PCB="SITMV.kicad_pcb"
mm=lambda v:pcbnew.ToMM(int(v))
nm=lambda v:pcbnew.FromMM(float(v))
dist=lambda a,b:mm(int(math.hypot(a.x-b.x,a.y-b.y)))
def sdeg(fp,d): fp.SetOrientationDegrees(float(d)) if hasattr(fp,"SetOrientationDegrees") else fp.SetOrientation(pcbnew.EDA_ANGLE(float(d),pcbnew.DEGREES_T))
def svw(v,w):
 try: v.SetWidth(pcbnew.F_Cu,w)
 except TypeError: v.SetWidth(w)
b=pcbnew.LoadBoard(PCB)
fps={fp.GetReference().strip():fp for fp in b.GetFootprints()}
vdd=next(p for p in fps["U5"].Pads() if p.GetNetname()=="+3V3_DIG").GetPosition()
tg=[("C10",112.15,33.40,0),("C11",112.15,35.75,0),("C15",109.95,33.35,90)]
ops=[p.GetPosition() for r,_,_,_ in tg for p in fps[r].Pads()]
[b.Remove(t) for t in list(b.GetTracks()) if not isinstance(t,pcbnew.PCB_VIA) and t.GetLayer()==pcbnew.F_Cu and t.GetNetname() in ("+3V3_DIG","GND") and any(dist(t.GetStart(),o)<0.25 or dist(t.GetEnd(),o)<0.25 for o in ops)]
for r,x,y,d in tg:
 fp=fps[r]; sdeg(fp,d); fp.SetPosition(pcbnew.VECTOR2I(nm(x),nm(y)))
 pv=next(p for p in fp.Pads() if p.GetNetname()=="+3V3_DIG"); pg=next(p for p in fp.Pads() if p.GetNetname()=="GND")
 bk=pcbnew.VECTOR2I(nm(112.55),vdd.y)
 for a,c in ((vdd,bk),(bk,pv.GetPosition())):
  t=pcbnew.PCB_TRACK(b); t.SetLayer(pcbnew.F_Cu); t.SetNetCode(pv.GetNetCode()); t.SetWidth(nm(0.20)); t.SetStart(a); t.SetEnd(c); b.Add(t)
 gp=pg.GetPosition(); vp=pcbnew.VECTOR2I(gp.x-nm(0.65),gp.y)
 v=pcbnew.PCB_VIA(b); v.SetPosition(vp); v.SetNetCode(pg.GetNetCode()); svw(v,nm(0.45)); v.SetDrill(nm(0.20)); b.Add(v)
 g=pcbnew.PCB_TRACK(b); g.SetLayer(pcbnew.F_Cu); g.SetNetCode(pg.GetNetCode()); g.SetWidth(nm(0.20)); g.SetStart(gp); g.SetEnd(vp); b.Add(g)
 fp.Reference().SetVisible(False); print(r,"dist=",round(dist(pv.GetPosition(),vdd),2))
pcbnew.ZONE_FILLER(b).Fill(b.Zones()); pcbnew.SaveBoard(PCB,b); print("SAVED")

import hashlib
import json
import math
import re
from pathlib import Path


def parse_sexp(text):
    stack = [[]]
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in ' \t\r\n':
            i += 1
        elif c == '(':
            node = []
            stack[-1].append(node)
            stack.append(node)
            i += 1
        elif c == ')':
            if len(stack) > 1:
                stack.pop()
            i += 1
        elif c == '"':
            i += 1
            buf = []
            while i < n:
                if text[i] == '\\' and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                elif text[i] == '"':
                    i += 1
                    break
                else:
                    buf.append(text[i])
                    i += 1
            stack[-1].append(''.join(buf))
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n()':
                j += 1
            stack[-1].append(text[i:j])
            i = j
    return stack[0][0] if stack[0] else []


def parse_si(val_str):
    s = val_str.strip().replace(chr(181), 'u').replace(chr(956), 'u').replace(chr(937), 'Ohm')
    tok = re.split(r'[\s/]+', s)[0] if s else ''
    m = re.match(r'^([0-9]*\.?[0-9]+)([pnumkKMG]?)(?:[fFhHrR]|[oO][hH][mM]|[hH][zZ])?$', tok)
    if m:
        num, pfx = float(m.group(1)), m.group(2)
    else:
        m2 = re.match(r'^([0-9]+)([pnumkKMGRr])([0-9]+)$', tok)
        if not m2:
            return None
        num = float(m2.group(1) + '.' + m2.group(3))
        pfx = '' if m2.group(2) in ('R', 'r') else m2.group(2)
    scale = {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': 1e-3, '': 1.0, 'k': 1e3, 'K': 1e3, 'M': 1e6, 'G': 1e9}
    return num * scale.get(pfx, 1.0)


def child_map(node):
    out = {}
    for x in node[1:]:
        if isinstance(x, list) and x:
            out.setdefault(x[0], []).append(x)
    return out

def extract_schematic(sch_path):
    visited, comps = set(), []
    def walk(p):
        rp = p.resolve()
        if rp in visited or not rp.exists():
            return
        visited.add(rp)
        tree = parse_sexp(rp.read_text(encoding='utf-8', errors='ignore'))
        for item in tree[1:]:
            if not isinstance(item, list) or not item:
                continue
            if item[0] == 'symbol':
                props = {sub[1]: sub[2] for sub in item[1:] if isinstance(sub, list) and len(sub) >= 3 and sub[0] == 'property'}
                ref = props.get('Reference', '')
                if ref and not ref.startswith('#'):
                    val = props.get('Value', '')
                    comps.append({'ref': ref, 'value': val, 'value_si': parse_si(val), 'footprint': props.get('Footprint', ''), 'mpn': props.get('MPN', props.get('LCSC', props.get('PartNumber', ''))), 'sheet': rp.name})
            elif item[0] == 'sheet':
                for sub in item[1:]:
                    if isinstance(sub, list) and len(sub) >= 3 and sub[0] == 'property' and sub[1] in ('Sheetfile', 'Sheet file'):
                        walk(rp.parent / sub[2])
    walk(sch_path)
    comps.sort(key=lambda c: (re.sub(r'[0-9]+', '', c['ref']), int(re.sub(r'[^0-9]', '', c['ref']) or 0)))
    return comps, [p.name for p in sorted(visited)]



def infer_pkg(span_mm):
    if span_mm is None:
        return 'multi'
    if span_mm < 0.70:
        return '0201'
    if span_mm < 1.25:
        return '0402'
    if span_mm < 1.85:
        return '0603'
    if span_mm < 2.55:
        return '0805'
    if span_mm < 3.60:
        return '1206'
    return 'large'


def extract_pcb(pcb_path):
    tree = parse_sexp(pcb_path.read_text(encoding='utf-8', errors='ignore'))
    nets, layers, stackup, segs, vias, via_pts, fps = {}, [], [], {}, {}, [], []
    for item in tree[1:]:
        if not isinstance(item, list) or not item: continue
        tag = item[0]
        if tag == 'net' and len(item) >= 3: nets[str(item[1])] = item[2]
        elif tag == 'layers':
            for ly in item[1:]:
                if isinstance(ly, list) and len(ly) >= 3: layers.append({'id': ly[0], 'name': ly[1], 'type': ly[2]})
        elif tag == 'setup':
            for sub in item[1:]:
                if isinstance(sub, list) and sub and sub[0] == 'stackup':
                    for ly in sub[1:]:
                        if isinstance(ly, list) and ly and ly[0] == 'layer':
                            cm = child_map(ly)
                            stackup.append({'name': ly[1] if len(ly) > 1 else '', 'type': cm['type'][0][1] if 'type' in cm else '', 'thickness_mm': float(cm['thickness'][0][1]) if 'thickness' in cm else None, 'epsilon_r': float(cm['epsilon_r'][0][1]) if 'epsilon_r' in cm else None})
        elif tag == 'segment':
            cm = child_map(item)
            nid = str(cm['net'][0][1]) if 'net' in cm else '0'
            w = float(cm['width'][0][1]) if 'width' in cm else 0.0
            ly = cm['layer'][0][1] if 'layer' in cm else ''
            x1, y1 = float(cm['start'][0][1]), float(cm['start'][0][2])
            x2, y2 = float(cm['end'][0][1]), float(cm['end'][0][2])
            _seg_len = math.hypot(x2 - x1, y2 - y1)
            st = segs.setdefault(nid, {'count': 0, 'len_mm': 0.0, 'len_over_w': 0.0, 'widths_mm': set(), 'layers': set()})
            st['count'] += 1; st['len_mm'] += _seg_len; st['len_over_w'] += _seg_len / max(w, 0.05); st['widths_mm'].add(round(w, 4)); st['layers'].add(ly)
        elif tag == 'via':
            cm = child_map(item)
            nid = str(cm['net'][0][1]) if 'net' in cm else '0'
            dr = float(cm['drill'][0][1]) if 'drill' in cm else 0.0
            vt = vias.setdefault(nid, {'count': 0, 'drills_mm': set()})
            vt['count'] += 1; vt['drills_mm'].add(round(dr, 4))
            if 'at' in cm and len(cm['at'][0]) >= 3: via_pts.append((nid, float(cm['at'][0][1]), float(cm['at'][0][2])))
        elif tag == 'footprint':
            cm = child_map(item)
            ref, val = '', ''
            for pr in cm.get('property', []):
                if len(pr) >= 3 and pr[1] == 'Reference': ref = pr[2]
                elif len(pr) >= 3 and pr[1] == 'Value': val = pr[2]
            for ft in cm.get('fp_text', []):
                if len(ft) >= 3 and ft[1] == 'reference' and not ref: ref = ft[2]
                elif len(ft) >= 3 and ft[1] == 'value' and not val: val = ft[2]
            at = cm.get('at', [[None, '0', '0']])[0]
            fx, fy = float(at[1]), float(at[2])
            frot = math.radians(float(at[3])) if len(at) >= 4 else 0.0
            pad_nets, pad_pts, pin_xy, gnd_pads = [], [], {}, []
            for pd in cm.get('pad', []):
                pcm = child_map(pd)
                pn = pcm['net'][0][2] if 'net' in pcm and len(pcm['net'][0]) >= 3 else ''
                pat = pcm.get('at', [[None, '0', '0']])[0]
                lx, ly = float(pat[1]), float(pat[2])
                wx = round(fx + lx * math.cos(frot) + ly * math.sin(frot), 3)
                wy = round(fy - lx * math.sin(frot) + ly * math.cos(frot), 3)
                if pn:
                    pad_nets.append(pn); pin_xy[pn] = (wx, wy)
                    if pn in ('GND', 'AGND', 'DGND'): gnd_pads.append((wx, wy))
                pad_pts.append((lx, ly))
            span = round(math.hypot(pad_pts[1][0] - pad_pts[0][0], pad_pts[1][1] - pad_pts[0][1]), 3) if len(pad_pts) == 2 else None
            fps.append({'ref': ref, 'value': val, 'footprint': item[1] if len(item) > 1 else '', 'layer': cm['layer'][0][1] if 'layer' in cm else '', 'x_mm': round(fx, 3), 'y_mm': round(fy, 3), 'pad_count': len(pad_pts), 'pad_span_mm': span, 'pkg_est': infer_pkg(span), 'nets': sorted(set(pad_nets)), 'pin_xy': pin_xy, '_gnd_pads': gnd_pads})
    gnd_vias = [(x, y) for nid, x, y in via_pts if nets.get(nid, '') in ('GND', 'AGND', 'DGND')]
    for f in fps:
        gp = f.pop('_gnd_pads', [])
        f['gnd_via_dist_mm'] = round(min(math.hypot(px - vx, py - vy) for px, py in gp for vx, vy in gnd_vias), 2) if (gp and gnd_vias) else None
    net_out = {}
    for nid, name in nets.items():
        if not name: continue
        s = segs.get(nid, {'count': 0, 'len_mm': 0.0, 'len_over_w': 0.0, 'widths_mm': set(), 'layers': set()})
        v = vias.get(nid, {'count': 0, 'drills_mm': set()})
        _w_eff = round(s['len_mm'] / s['len_over_w'], 4) if s.get('len_over_w', 0.0) > 0.0 else None
        net_out[name] = {'segments': s['count'], 'length_mm': round(s['len_mm'], 3), 'widths_mm': sorted(s['widths_mm']), 'w_eff_mm': _w_eff, 'layers': sorted(s['layers']), 'vias': v['count'], 'via_drills_mm': sorted(v['drills_mm'])}
    return {'layers': layers, 'stackup': stackup, 'nets': net_out, 'footprints': fps, 'gnd_via_count': len(gnd_vias)}

def audit_cad_parity(comps, pcb_data):
    sch_map = {c['ref']: c for c in comps if re.match(r'^[A-Z]+[0-9]+$', c['ref'])}
    pcb_map = {f['ref']: f for f in pcb_data['footprints'] if re.match(r'^[A-Z]+[0-9]+$', f['ref'])}
    orphan_pcb = sorted(set(pcb_map) - set(sch_map))
    unplaced_sch = sorted(set(sch_map) - set(pcb_map))
    val_mismatch = []
    for ref in sorted(set(sch_map) & set(pcb_map)):
        sv, pv = sch_map[ref]['value'].strip(), pcb_map[ref]['value'].strip()
        if sv and pv and sv.lower() != pv.lower():
            sv_si, pv_si = parse_si(sv), parse_si(pv)
            if sv_si is None or pv_si is None or abs(sv_si - pv_si) / max(abs(sv_si), 1e-18) > 1e-3:
                val_mismatch.append({'ref': ref, 'sch_value': sv, 'pcb_value': pv})
    return {'orphan_pcb_refs': orphan_pcb, 'unplaced_sch_refs': unplaced_sch, 'value_mismatches': val_mismatch, 'pass': not (orphan_pcb or unplaced_sch or val_mismatch)}

def build_subsystems(comps, pcb_data):
    sch_map = {c['ref']: c for c in comps}
    fp_map = {f['ref']: f for f in pcb_data['footprints']}
    def dist(r1, r2, rail=None):
        if r1 not in fp_map or r2 not in fp_map: return None
        ax, ay = fp_map[r2]['x_mm'], fp_map[r2]['y_mm']
        if rail and rail in fp_map[r2].get('pin_xy', {}): ax, ay = fp_map[r2]['pin_xy'][rail]
        return round(math.hypot(fp_map[r1]['x_mm'] - ax, fp_map[r1]['y_mm'] - ay), 2)
    rails = {}
    rail_anchors = {'+3V3_DIG': 'U5', '+3V3_RF': 'U4', '+3V3_ANA': 'U1', '+5V_ANA': 'U10', '+5V_IN': 'U9'}
    for rail, anchor in rail_anchors.items():
        caps = []
        for f in pcb_data['footprints']:
            if f['ref'].startswith('C') and rail in f['nets']:
                sc = sch_map.get(f['ref'], {})
                val_s = sc.get('value', f['value'])
                val_si = sc.get('value_si') if sc.get('value_si') is not None else parse_si(f['value'])
                caps.append({'ref': f['ref'], 'value': val_s, 'value_si': val_si, 'in_schematic': f['ref'] in sch_map, 'pkg_est': f['pkg_est'], 'pad_span_mm': f['pad_span_mm'], 'dist_to_' + anchor + '_mm': dist(f['ref'], anchor, rail), 'gnd_via_dist_mm': f.get('gnd_via_dist_mm'), 'nets': f['nets']})
        rails[rail] = {'anchor': anchor, 'net_geom': pcb_data['nets'].get(rail, {}), 'capacitors': sorted(caps, key=lambda x: x['ref'])}
    rf_refs = [f for f in pcb_data['footprints'] if any(n in ('SUBG_RF', 'SUBG_T1', 'SUBG_T2', 'SUBG_TRAP', 'SUBG_MATCH', 'RF_IN', 'RF_SW_OUT', 'RF_VGA_IN', 'AD8302_INPA', 'AD8302_INPB') for n in f['nets'])]
    rf_chain = [{'ref': f['ref'], 'value': sch_map.get(f['ref'], {}).get('value', f['value']), 'value_si': sch_map.get(f['ref'], {}).get('value_si') or parse_si(f['value']), 'pkg_est': f['pkg_est'], 'pad_span_mm': f['pad_span_mm'], 'nets': f['nets']} for f in sorted(rf_refs, key=lambda x: x['ref'])]
    aaf_refs = [f for f in pcb_data['footprints'] if any(n.startswith(('VGA_OUT', 'ADC_AIN')) for n in f['nets'])]
    aaf_chain = [{'ref': f['ref'], 'value': sch_map.get(f['ref'], {}).get('value', f['value']), 'value_si': sch_map.get(f['ref'], {}).get('value_si') or parse_si(f['value']), 'pkg_est': f['pkg_est'], 'pad_span_mm': f['pad_span_mm'], 'nets': f['nets']} for f in sorted(aaf_refs, key=lambda x: x['ref'])]
    return {'pdn_rails': rails, 'rf_chain': rf_chain, 'aaf_chain': aaf_chain}

def main():
    sch, pcb = Path('SITMV.kicad_sch'), Path('SITMV.kicad_pcb')
    comps, sheets = extract_schematic(sch)
    pcb_data = extract_pcb(pcb)
    subs = build_subsystems(comps, pcb_data)
    parity = audit_cad_parity(comps, pcb_data)
    cu_layers = [l['name'] for l in pcb_data['layers'] if l['name'].endswith('.Cu')]
    sch_sha, pcb_sha = hashlib.sha256(sch.read_bytes()).hexdigest(), hashlib.sha256(pcb.read_bytes()).hexdigest()
    payload = {'schema': 'sitmv.cad.extracted.v3', 'schematic_sha256': sch_sha, 'pcb_sha256': pcb_sha, 'schematic_files': sheets, 'pcb_file': pcb.as_posix(), 'copper_layers': cu_layers, 'stackup_defined_in_pcb': len(pcb_data['stackup']) > 0, 'cad_parity_audit': parity, 'components': comps, 'subsystems': subs, 'pcb': pcb_data}
    out = Path('verification/results/cad_extracted_params.json')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding='utf-8')
    print('Copper layers:', cu_layers, '| Stackup:', payload['stackup_defined_in_pcb'], '| CAD Parity:', parity)
    for rail, info in subs['pdn_rails'].items():
        tot_uf = round(sum((c['value_si'] or 0.0) for c in info['capacitors']) * 1e6, 2)
        print(' ', rail, '| total=' + str(tot_uf) + 'uF | caps=' + str([(c['ref'], c['value'], c['dist_to_' + info['anchor'] + '_mm'], c['gnd_via_dist_mm']) for c in info['capacitors']]))

if __name__ == '__main__': main()

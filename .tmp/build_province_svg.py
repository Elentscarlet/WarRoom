import json

W, H = 8192.0, 4096.0
src = r'k:\Warroom\.tmp\ne_10m_admin_1_states_provinces.geojson'
dst = r'k:\Warroom\warroom\assets\world_provinces.svg'

with open(src, 'r', encoding='utf-8') as f:
    data = json.load(f)

def ring_to_path(ring):
    if len(ring) < 3:
        return ''
    parts = []
    prev_x = None
    for i, pt in enumerate(ring):
        lon, lat = pt[0], pt[1]
        x = (lon + 180.0) / 360.0 * W
        y = (90.0 - lat) / 180.0 * H
        if prev_x is not None:
            while x - prev_x > W * 0.5:
                x -= W
            while prev_x - x > W * 0.5:
                x += W
        prev_x = x
        cmd = 'M' if i == 0 else 'L'
        parts.append(f'{cmd}{x:.1f},{y:.1f}')
    parts.append('Z')
    return ''.join(parts)

paths = []
for feat in data.get('features', []):
    geom = feat.get('geometry') or {}
    gtype = geom.get('type')
    coords = geom.get('coordinates') or []
    d_parts = []
    if gtype == 'Polygon':
        for ring in coords:
            p = ring_to_path(ring)
            if p:
                d_parts.append(p)
    elif gtype == 'MultiPolygon':
        for poly in coords:
            for ring in poly:
                p = ring_to_path(ring)
                if p:
                    d_parts.append(p)
    if d_parts:
        paths.append(''.join(d_parts))

with open(dst, 'w', encoding='utf-8') as out:
    out.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {int(W)} {int(H)}" width="{int(W)}" height="{int(H)}">\n')
    out.write(f'<rect width="{int(W)}" height="{int(H)}" fill="#0d1e2c"/>\n')
    out.write('<g fill="#233443" fill-rule="evenodd" stroke="#6c8fa6" stroke-width="1.2" stroke-linejoin="round">\n')
    for d in paths:
        out.write(f'<path d="{d}"/>\n')
    out.write('</g>\n</svg>\n')

print('Generated', dst, 'features:', len(paths))

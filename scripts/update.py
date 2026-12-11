#!/usr/bin/env python3
"""Actualiza index.html en GitHub Actions desde el clon de GitLab y la API pública (sin secretos)."""
import json
import os
import re
import subprocess
import urllib.request
from datetime import datetime

REPO = os.environ.get('REPO_DIR', '/tmp/facturacionjk_repo')
INDEX_PATH = 'index.html'


def api_all(path):
    res, page = [], 1
    while True:
        sep = '&' if '?' in path else '?'
        url = f'https://gitlab.com/api/v4/projects/89916200{path}{sep}per_page=100&page={page}'
        req = urllib.request.Request(url, headers={'User-Agent': 'estado-ola3-updater'})
        with urllib.request.urlopen(req, timeout=20) as resp:
            batch = json.loads(resp.read().decode())
            if not batch:
                break
            res.extend(batch)
            if len(batch) < 100:
                break
            page += 1
    return res


def api_one(path):
    url = f'https://gitlab.com/api/v4/projects/89916200{path}'
    req = urllib.request.Request(url, headers={'User-Agent': 'estado-ola3-updater'})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def sh(cmd):
    return subprocess.run(cmd, shell=True, cwd=REPO, capture_output=True, text=True).stdout.strip()


with open(INDEX_PATH) as f:
    html = f.read()

old_d = json.loads(re.search(r'const D=(\{.*?\});\n', html, re.S).group(1))
heads = {br: sh(f'git rev-parse --short origin/{br}') for br in ['feature/ola-1', 'feature/ola-2', 'feature/ola-3', 'develop', 'main']}
behind = sh('git rev-list --count origin/feature/ola-3..origin/feature/ola-2')
log_ola3 = sh('git log origin/feature/ola-3 --oneline')
remote_branches = [b.strip().replace('origin/', '') for b in sh('git branch -r').splitlines() if '->' not in b]
ola3_files = sh('git ls-tree -r --name-only origin/feature/ola-3').splitlines()

issues = api_all('/issues?state=all')
mrs = api_all('/merge_requests?state=all')

# Enrich currently opened MRs with live conflict details
opened_details = {}
for m in mrs:
    if m.get('state') == 'opened':
        try:
            opened_details[m['iid']] = api_one(f"/merge_requests/{m['iid']}")
        except Exception:
            pass

issue_by_req = {}
for iss in issues:
    found = re.findall(r'REQ-\d{2}', (iss.get('title') or '') + ' ' + (iss.get('description') or '')[:120], re.I)
    for req in set(r.upper() for r in found):
        if req not in issue_by_req or req in (iss.get('title') or '').upper():
            issue_by_req[req] = iss

mr_by_req = {}
rank = {'merged': 3, 'opened': 2, 'closed': 1}
for mr in mrs:
    txt = (mr.get('source_branch') or '') + ' ' + (mr.get('title') or '')
    for req in set(r.upper() for r in re.findall(r'REQ-\d{2}', txt, re.I)):
        prev = mr_by_req.get(req)
        if prev is None or rank.get(mr['state'], 0) >= rank.get(prev['state'], 0):
            mr_by_req[req] = mr

ola3_req_in_log = set(r.upper() for r in re.findall(r'REQ-\d{2}', log_ola3, re.I))
if 'p.existencia' in sh('git show origin/feature/ola-3:src/main/webapp/supervisor/productos.xhtml'):
    ola3_req_in_log.add('REQ-38')

new_rows = []
for row in old_d['rows']:
    req = row['id']
    r = dict(row)
    acc = []
    mr = mr_by_req.get(req)
    req_branches = [b for b in remote_branches if req.lower() in b.lower()]
    in_ola3 = (req in ola3_req_in_log) or (row['code'] == 'OK') or (mr and mr['state'] == 'merged' and mr['target_branch'] in ('feature/ola-1', 'feature/ola-2', 'feature/ola-3', 'develop'))

    if in_ola3:
        r['code'] = 'OK'
    elif mr and mr['state'] == 'opened':
        det = opened_details.get(mr['iid'], mr)
        if det.get('has_conflicts') or det.get('detailed_merge_status') == 'conflict':
            r['code'] = 'CONFLICTO'
            acc.append(f"MR !{mr['iid']} tiene CONFLICTO con feature/ola-3: hacer git merge origin/feature/ola-3, resolver y push")
        else:
            r['code'] = 'EN_MR'
            acc.append(f"MR !{mr['iid']} abierto pendiente de revisión/merge en {mr['target_branch']}")
    elif req_branches:
        br = req_branches[0]
        ahead = sh(f'git rev-list --count origin/feature/ola-3..origin/{br}')
        if ahead and int(ahead) > 0:
            r['code'] = 'SIN_MR'
            acc.append(f"Rama {br} tiene {ahead} commit(s) sin Merge Request hacia feature/ola-3")
        else:
            r['code'] = 'RAMA_VACIA'
            acc.append(f"Rama {br} sin commits nuevos; implementar y abrir MR hacia feature/ola-3")
    else:
        r['code'] = 'SIN_INICIAR'
        acc.append(f"Crear rama desde feature/ola-3, implementar {req} y abrir MR")

    doc_files = [f for f in ola3_files if f.startswith(f"docs/{req}/")]
    readme_files = [f for f in doc_files if f.lower().endswith('readme.md')]
    img_files = [f for f in doc_files if re.search(r'\.(png|jpe?g|webp)$', f, re.I)]
    r['imgs'] = len(img_files)
    if not readme_files:
        r['docs'] = 'FALTA'
        acc.append(f"Subir docs/{req}/README.md + capturas (antes/después y E1-E3)" if r['code'] == 'OK' else f"Al terminar: docs/{req}/README.md + capturas")
    else:
        content = sh(f'git show origin/feature/ola-3:{readme_files[0]}')
        if len(img_files) == 0:
            r['docs'] = 'SIN_IMGS'
            acc.append(f"Faltan capturas en docs/{req}/ (antes/después y E1-E3)")
        elif not any('antes' in os.path.basename(f).lower() for f in img_files):
            r['docs'] = 'FALTA_ANTES'
            acc.append(f"Falta captura 'antes_...' en docs/{req}/")
        elif len(content) < 400:
            r['docs'] = 'SOLO_CHECKLIST'
            acc.append(f"Completar docs/{req}/README.md (8 secciones de la rúbrica)")
        else:
            r['docs'] = 'OK'

    iss = issue_by_req.get(req)
    if not iss:
        r['issue'] = '—'
        acc.append(f"Crear Task en GitLab para {req} (Milestone + plazo 2026-12-11)")
    else:
        iid = iss['iid']
        r['issue'] = f"#{iid}"
        if iss.get('due_date') != '2026-12-11':
            acc.append(f"Task #{iid}: poner plazo 2026-12-11")
        if not iss.get('milestone') or iss['milestone'].get('id') != 7809178:
            acc.append(f"Task #{iid}: asignar Milestone 'Tarea Git Flow – facturacionjk'")
        ts = iss.get('time_stats') or {}
        if r['code'] == 'OK' and (ts.get('time_estimate', 0) == 0 or ts.get('total_time_spent', 0) == 0):
            acc.append(f"Task #{iid}: registrar /estimate y /spend")
        if r['code'] == 'OK' and iss.get('state') != 'closed':
            acc.append(f"Task #{iid}: cerrar Task (código ya integrado)")

    if req == 'REQ-38' and len(sh('git show origin/feature/ola-3:docs/REQ-38/README.md')) < 1500:
        acc.append("Nota: entró sin MR por merge directo; falta completar README de REQ-38 con fragmentos de código y escenarios E1–E3 y borrar rama remota")

    r['branch_left'] = req_branches[0] if (r['code'] == 'OK' and req_branches) else ''
    if r['branch_left']:
        acc.append(f"Borrar rama ya fusionada en GitLab: {r['branch_left']}")
    r['acc'] = acc
    r['done'] = (r['code'] == 'OK' and r['docs'] == 'OK' and not r['branch_left'] and len(acc) == 0)
    new_rows.append(r)

new_d = {"meta": {"stamp": datetime.now().strftime("%d/%m/%Y %H:%M"), "heads": heads, "ola2_in_ola3": (behind == '0'), "behind": behind}, "rows": new_rows}
new_json = json.dumps(new_d, ensure_ascii=False)
html = re.sub(r'const D=\{.*?\};\n', lambda _: f'const D={new_json};\n', html, count=1, flags=re.S)

with open(INDEX_PATH, 'w') as f:
    f.write(html)

print("Actualizado OK:", new_d['meta']['stamp'], "Codigo OK:", sum(1 for r in new_rows if r['code'] == 'OK'))

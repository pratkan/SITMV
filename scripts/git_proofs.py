import hashlib
import json
import subprocess
import sys
from pathlib import Path


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def main() -> int:
    rev = sys.argv[1] if len(sys.argv) > 1 else 'HEAD'
    run(['git', 'fetch', 'origin', 'refs/notes/dvpr-proofs:refs/notes/dvpr-proofs'])
    sha_p = run(['git', 'rev-parse', f'{rev}^{{commit}}'])
    if sha_p.returncode != 0:
        print(f'Unknown revision: {rev}')
        return 1
    sha = sha_p.stdout.strip()
    note_p = run(['git', 'notes', '--ref=refs/notes/dvpr-proofs', 'show', sha])
    if note_p.returncode != 0:
        print(f'No DVPR proof note attached to {sha[:12]} yet (CI may still be running).')
        return 1
    note = json.loads(note_p.stdout)
    print('=== GIT-LINKED HARDWARE CRYPTOGRAPHIC PROOF ===')
    print(f'Commit SHA:       {sha}')
    print(f'Git Ref:          {note.get("git_ref")}')
    print(f'DVPR Gates:       {note.get("gates_passed")}')
    print(f'Merkle Root:      {note.get("merkle_root")}')
    print(f'Rekor Log Index:  {note.get("rekor_log_index")}')
    print(f'Rekor Explorer:   {note.get("rekor_url")}')
    print(f'Interactive Twin: {note.get("interactive_twin_url")}')
    for cad in ('SITMV.kicad_pcb', 'SITMV.kicad_sch'):
        p = Path(cad)
        key = 'pcb_sha256' if cad.endswith('.kicad_pcb') else 'sch_sha256'
        if p.is_file() and note.get(key):
            actual = hashlib.sha256(p.read_bytes()).hexdigest()
            status = 'MATCH' if actual == note[key] else 'MODIFIED LOCALLY'
            print(f'Local {cad}: {status}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

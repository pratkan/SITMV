import argparse
import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

from telemetry.ledger import GENESIS_HASH, ProofEvent
from verification.attest import verify_verifiable_credential
from verification.auditor import compute_merkle_root
from verification.cosign_bridge import verify_blob_offline


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_bundle(
    bundle_path: Path,
    ed25519_pub: Path = Path('keys/verifier_ed25519.pub.pem'),
    cosign_pub: Path = Path('keys/cosign.pub'),
    require_ed25519: bool = True,
) -> int:
    bundle = json.loads(bundle_path.read_text(encoding='utf-8'))
    schema = bundle.get('schema', 'unknown')
    events = bundle.get('events', [])
    vc = bundle.get('verifiable_credential', {})
    failures: list[str] = []

    if not events:
        failures.append('Bundle contains zero ledger events.')

    expected_prev = GENESIS_HASH
    prev_ts: datetime | None = None
    hashes: list[str] = []

    for idx, row in enumerate(events):
        seq = row['seq']
        if seq != idx:
            failures.append(f'Sequence mismatch at index {idx}')
        if row['prev_event_hash'] != expected_prev:
            failures.append(f'Broken hash link at seq {seq}')
        recomputed = ProofEvent(
            seq=seq,
            event_id=row['event_id'],
            run_id=row['run_id'],
            intern_id=row['intern_id'],
            simulation_seed=row['simulation_seed'],
            event_type=row['event_type'],
            timestamp_utc=row['timestamp_utc'],
            metrics=row['metrics'],
            artifact_sha256=row['artifact_sha256'],
            prev_event_hash=row['prev_event_hash'],
        ).compute_hash()
        if recomputed != row['event_hash']:
            failures.append(f'Payload hash tamper at seq {seq}')
        ts = datetime.fromisoformat(row['timestamp_utc'])
        if prev_ts is not None and ts < prev_ts:
            failures.append(f'Timestamp regression at seq {seq}')
        prev_ts = ts
        expected_prev = row['event_hash']
        hashes.append(row['event_hash'])

    recomputed_merkle = compute_merkle_root(hashes)
    vc_subject = vc.get('credentialSubject', {})
    vc_merkle = vc_subject.get('merkleRoot')
    if recomputed_merkle != vc_merkle:
        failures.append(
            f'Merkle root mismatch: recomputed={recomputed_merkle} vs vc={vc_merkle}'
        )

    if ed25519_pub.exists() or require_ed25519:
        vc_ok = verify_verifiable_credential(vc, ed25519_pub)
        vc_status = 'VERIFIED' if vc_ok else 'FAILED'
        if not vc_ok:
            failures.append('Ed25519 Verifiable Credential signature INVALID.')
    else:
        vc_status = 'SKIPPED (ephemeral CI key; anchored by Fulcio/Rekor manifest)'

    sig_path = bundle_path.with_suffix(bundle_path.suffix + '.cosign.sig')
    cosign_status = 'SKIPPED (no .cosign.sig found)'
    if sig_path.exists() and cosign_pub.exists():
        ok, msg = verify_blob_offline(bundle_path, sig_path, cosign_pub)
        cosign_status = 'VERIFIED' if ok else f'FAILED ({msg})'
        if not ok:
            failures.append(f'Cosign signature verification failed: {msg}')

    print('=== ZERO-TRUST OFFLINE BUNDLE VERIFICATION ===')
    print(f'Schema:           {schema}')
    print(f'Bundle:           {bundle_path}')
    if schema == 'sitmv.hardware_dvpr_bundle.v1':
        hw = bundle.get('hardware_artifacts', {})
        pcb_p = hw.get('pcb_path')
        pcb_h = hw.get('pcb_sha256', '')[:16]
        gates = vc_subject.get('gatesPassed')
        print(f'KiCad PCB:        {pcb_p} (sha256={pcb_h}...)')
        print(f'DVPR Gates:       {gates}')
    print(f'Events Audited:   {len(events)}')
    print(f'Merkle Root:      {recomputed_merkle}')
    print(f'Ed25519 VC Sig:   {vc_status}')
    print(f'Cosign Blob Sig:  {cosign_status}')
    anomalies = bundle.get('trajectory_audit', {}).get('anomalies', [])
    print(f'Trajectory Flags: {anomalies}')
    verdict = 'PASS' if not failures else 'FAIL'
    print(f'FINAL VERDICT:    {verdict}')

    if failures:
        for f in failures:
            print(f'  [!] {f}')
        return 1
    return 0


def verify_release_manifest(
    manifest_path: Path,
    repo: str = 'pratkan/SITMV',
    workspace_root: Path = Path('.'),
    gerber_zip: Path | None = None,
) -> int:
    failures: list[str] = []
    sigstore_bundle = manifest_path.with_suffix(manifest_path.suffix + '.sigstore.json')
    bundle_path = manifest_path.parent / 'sitmv_dvpr_bundle.json'

    if not sigstore_bundle.exists():
        failures.append(f'Missing Sigstore bundle: {sigstore_bundle}')
    else:
        cosign_bin = shutil.which('cosign')
        if not cosign_bin:
            failures.append('cosign CLI not found on PATH')
        else:
            bs = chr(92)
            escaped_repo = repo.replace('.', bs + '.')
            identity_re = f'^https://github{bs}.com/{escaped_repo}/{bs}.github/workflows/hardware-ci{bs}.yml@.*$'
            proc = subprocess.run(
                [
                    cosign_bin,
                    'verify-blob',
                    '--bundle',
                    str(sigstore_bundle),
                    '--certificate-identity-regexp',
                    identity_re,
                    '--certificate-oidc-issuer',
                    'https://token.actions.githubusercontent.com',
                    str(manifest_path),
                ],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip()
                failures.append(f'Keyless Sigstore verification FAILED: {err}')

    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    attested = manifest.get('artifacts_sha256', {})

    if bundle_path.exists():
        expected_b = attested.get('verification/results/sitmv_dvpr_bundle.json')
        actual_b = _sha256_bytes(bundle_path.read_bytes())
        if expected_b and actual_b != expected_b:
            failures.append('sitmv_dvpr_bundle.json SHA-256 does not match signed manifest')
        b_rc = verify_bundle(
            bundle_path,
            require_ed25519=Path('keys/verifier_ed25519.pub.pem').exists(),
        )
        if b_rc != 0:
            failures.append('DVPR Merkle/VC bundle audit failed')

    gerber_members: dict[str, bytes] = {}
    if gerber_zip and gerber_zip.exists():
        with zipfile.ZipFile(gerber_zip) as zf:
            for name in zf.namelist():
                gerber_members[name] = zf.read(name)

    checked_files: list[str] = []
    for rel_path, expected_hash in attested.items():
        if rel_path == 'verification/results/sitmv_dvpr_bundle.json':
            continue
        local_file = workspace_root / rel_path
        if local_file.is_file():
            actual_hash = _sha256_bytes(local_file.read_bytes())
            status = 'MATCH' if actual_hash == expected_hash else 'MISMATCH'
            checked_files.append(f'{rel_path}: {status}')
            if status != 'MATCH':
                failures.append(f'Digest mismatch on local {rel_path}')
        elif rel_path in gerber_members:
            actual_hash = _sha256_bytes(gerber_members[rel_path])
            status = 'MATCH (release zip)' if actual_hash == expected_hash else 'MISMATCH'
            checked_files.append(f'{rel_path}: {status}')
            if not status.startswith('MATCH'):
                failures.append(f'Digest mismatch on archived {rel_path}')

    git_ref = manifest.get('git_ref')
    git_sha = manifest.get('git_sha', '')[:12]
    sig_ok = 'VERIFIED' if not any('Sigstore' in f for f in failures) else 'FAILED'
    overall = 'PASS' if not failures else 'FAIL'

    print()
    print('=== ZERO-TRUST RELEASE & CAD PROVENANCE AUDIT ===')
    print(f'Git Ref / SHA:    {git_ref} @ {git_sha}')
    print(f'Fulcio / Rekor:   {sig_ok}')
    for item in checked_files:
        print(f'Artifact Check:   {item}')
    print(f'OVERALL RELEASE:  {overall}')

    if failures:
        for f in failures:
            print(f'  [!] {f}')
        return 1
    return 0


def verify_github_release(tag: str, repo: str = 'pratkan/SITMV', workspace_root: Path = Path('.')) -> int:
    out_dir = Path('dist/releases') / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    base_url = f'https://github.com/{repo}/releases/download/{tag}'
    assets = [
        'sitmv_dvpr_bundle.json',
        'sitmv_dvpr_manifest.json',
        'sitmv_dvpr_manifest.json.sigstore.json',
        f'sitmv-gerbers-{tag}.zip',
    ]
    for name in assets:
        dest = out_dir / name
        req = urllib.request.Request(f'{base_url}/{name}', headers={'User-Agent': 'sitmv-verifier'})
        with urllib.request.urlopen(req) as resp:
            dest.write_bytes(resp.read())
    return verify_release_manifest(
        out_dir / 'sitmv_dvpr_manifest.json',
        repo=repo,
        workspace_root=workspace_root,
        gerber_zip=out_dir / f'sitmv-gerbers-{tag}.zip',
    )


def main() -> int:
    parser = argparse.ArgumentParser(description='SITMV Zero-Trust DVPR & Sigstore Release Verifier')
    parser.add_argument('bundle', nargs='?', help='Path to sitmv_dvpr_bundle.json')
    parser.add_argument('--manifest', help='Path to sitmv_dvpr_manifest.json for local Sigstore + CAD verification')
    parser.add_argument('--release', help='GitHub release tag to fetch and verify (e.g. v1.0.0)')
    parser.add_argument('--repo', default='pratkan/SITMV', help='GitHub owner/repo (default: pratkan/SITMV)')
    args = parser.parse_args()

    if args.release:
        return verify_github_release(args.release, repo=args.repo)
    if args.manifest:
        return verify_release_manifest(Path(args.manifest), repo=args.repo)
    if args.bundle:
        return verify_bundle(Path(args.bundle))
    parser.print_help()
    return 2


if __name__ == '__main__':
    raise SystemExit(main())

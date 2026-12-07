import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from telemetry.ledger import canonical_json


def ensure_keypair(keys_dir: str | Path = "keys") -> tuple[Path, Path]:
    kdir = Path(keys_dir)
    kdir.mkdir(parents=True, exist_ok=True)
    priv_path = kdir / "verifier_ed25519.pem"
    pub_path = kdir / "verifier_ed25519.pub.pem"

    if not priv_path.exists():
        private_key = Ed25519PrivateKey.generate()
        priv_bytes = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        pub_bytes = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        priv_path.write_bytes(priv_bytes)
        pub_path.write_bytes(pub_bytes)
    return priv_path, pub_path


def issue_verifiable_credential(
    audit_report: dict[str, Any],
    keys_dir: str | Path = "keys",
    out_dir: str | Path = "data",
) -> tuple[dict[str, Any], Path]:
    priv_path, pub_path = ensure_keypair(keys_dir)
    private_key = serialization.load_pem_private_key(
        priv_path.read_bytes(), password=None
    )
    pub_fingerprint = sha256(pub_path.read_bytes()).hexdigest()

    vc_body = {
        "@context": ["https://www.w3.org/2018/credentials/v1"],
        "type": ["VerifiableCredential", "InternshipProofCredential"],
        "issuer": f"did:key:sitmv:{pub_fingerprint[:16]}",
        "issuanceDate": datetime.now(timezone.utc).isoformat(),
        "credentialSubject": {
            "internId": audit_report["intern_id"],
            "runId": audit_report["run_id"],
            "simulationSeed": audit_report["simulation_seed"],
            "eventCount": audit_report["event_count"],
            "packetsPassed": audit_report["packets_passed"],
            "chaosSurvived": audit_report["chaos_survived"],
            "merkleRoot": audit_report["merkle_root"],
            "verdict": audit_report["verdict"],
        },
    }

    payload = canonical_json(vc_body).encode("utf-8")
    signature = private_key.sign(payload)

    vc = dict(vc_body)
    vc["proof"] = {
        "type": "Ed25519Signature2020",
        "created": datetime.now(timezone.utc).isoformat(),
        "publicKeySha256": pub_fingerprint,
        "proofValue": signature.hex(),
    }

    out_path = Path(out_dir) / f"vc_{audit_report['run_id']}.json"
    out_path.write_text(json.dumps(vc, indent=2), encoding="utf-8")
    return vc, out_path


def verify_verifiable_credential(vc: dict[str, Any], pub_key_path: str | Path) -> bool:
    pub_key = serialization.load_pem_public_key(Path(pub_key_path).read_bytes())
    assert isinstance(pub_key, Ed25519PublicKey)

    vc_copy = dict(vc)
    proof = vc_copy.pop("proof", None)
    if not proof or "proofValue" not in proof:
        return False

    payload = canonical_json(vc_copy).encode("utf-8")
    try:
        pub_key.verify(bytes.fromhex(proof["proofValue"]), payload)
        return True
    except (InvalidSignature, ValueError):
        return False

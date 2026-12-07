import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def find_cosign() -> str | None:
    found = shutil.which("cosign")
    if found:
        return found
    venv_candidate = Path(sys.executable).parent / "cosign.exe"
    return str(venv_candidate) if venv_candidate.exists() else None


def _cosign_env(password: str) -> dict[str, str]:
    env = dict(os.environ)
    env["COSIGN_PASSWORD"] = password
    return env


def ensure_cosign_keypair(
    keys_dir: str | Path = "keys", password: str = "sitmv-local-dev-pass"
) -> tuple[Path, Path] | None:
    cosign = find_cosign()
    if not cosign:
        return None
    kdir = Path(keys_dir).resolve()
    kdir.mkdir(parents=True, exist_ok=True)
    priv = kdir / "cosign.key"
    pub = kdir / "cosign.pub"
    if not priv.exists() or not pub.exists():
        res = subprocess.run(
            [cosign, "generate-key-pair"],
            cwd=str(kdir),
            env=_cosign_env(password),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"cosign generate-key-pair failed: {res.stderr}")
    return priv, pub


def sign_blob_offline(
    artifact_path: str | Path,
    keys_dir: str | Path = "keys",
    password: str = "sitmv-local-dev-pass",
) -> dict[str, Any]:
    cosign = find_cosign()
    if not cosign:
        return {"signed": False, "reason": "cosign binary not found"}

    pair = ensure_cosign_keypair(keys_dir, password)
    assert pair is not None
    priv, pub = pair

    target = Path(artifact_path).resolve()
    sig_path = target.with_suffix(target.suffix + ".cosign.sig")

    # Cosign v3 offline key mode requires disabling signing-config + new-bundle-format;
    # fall back to v2 flags if running an older Cosign binary.
    cmd_v3 = [
        cosign,
        "sign-blob",
        "--yes",
        "--key",
        str(priv),
        "--use-signing-config=false",
        "--tlog-upload=false",
        "--new-bundle-format=false",
        "--output-signature",
        str(sig_path),
        str(target),
    ]
    res = subprocess.run(
        cmd_v3, env=_cosign_env(password), capture_output=True, text=True, check=False
    )
    if res.returncode != 0 and "unknown flag" in (res.stderr + res.stdout).lower():
        cmd_v2 = [
            cosign,
            "sign-blob",
            "--yes",
            "--key",
            str(priv),
            "--tlog-upload=false",
            "--output-signature",
            str(sig_path),
            str(target),
        ]
        res = subprocess.run(
            cmd_v2, env=_cosign_env(password), capture_output=True, text=True, check=False
        )

    if res.returncode != 0:
        return {"signed": False, "reason": res.stderr.strip() or res.stdout.strip()}

    return {
        "signed": True,
        "signature_path": str(sig_path),
        "public_key_path": str(pub),
        "mode": "offline_key_no_tlog",
    }


def verify_blob_offline(
    artifact_path: str | Path, sig_path: str | Path, pub_path: str | Path
) -> tuple[bool, str]:
    cosign = find_cosign()
    if not cosign:
        return False, "cosign binary not found"

    cmd = [
        cosign,
        "verify-blob",
        "--key",
        str(Path(pub_path).resolve()),
        "--signature",
        str(Path(sig_path).resolve()),
        "--insecure-ignore-tlog=true",
        str(Path(artifact_path).resolve()),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    output = (res.stdout + "\n" + res.stderr).strip()
    return res.returncode == 0, output

import sys

from verification.hardware_dvpr import run_hardware_dvpr_pipeline
from verify_bundle import verify_bundle


def main() -> None:
    strict = "--strict" in sys.argv
    rerun_sim = "--rerun-sim" in sys.argv

    bundle_path, rc = run_hardware_dvpr_pipeline(strict=strict, rerun_sim=rerun_sim)
    if rc != 0 or bundle_path is None:
        raise SystemExit(1)

    print()
    raise SystemExit(verify_bundle(bundle_path))


if __name__ == "__main__":
    main()

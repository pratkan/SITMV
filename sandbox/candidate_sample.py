import json
import sys


def handle_packet(packet: dict) -> dict:
    amount = packet.get("amount")
    if not isinstance(amount, (int, float)):
        return {"status": "quarantined", "reason": "invalid_amount_schema"}
    if packet.get("injected_delay_ms", 0) > 200:
        return {"status": "recovered", "strategy": "circuit_breaker_fallback"}
    return {"status": "ok", "processed_amount": amount}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        packet = json.loads(line)
        result = handle_packet(packet)
        sys.stdout.write(json.dumps(result) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()

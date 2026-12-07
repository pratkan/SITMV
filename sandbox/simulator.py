import random
import uuid
from hashlib import sha256
from typing import Callable

import simpy
from faker import Faker
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor

from telemetry.ledger import LedgerSpanExporter, ProofLedger


def derive_seed(intern_id: str, scenario_id: str, cohort_salt: str) -> str:
    raw = f"{intern_id}:{scenario_id}:{cohort_salt}".encode("utf-8")
    return sha256(raw).hexdigest()


class ChaosSimulation:
    def __init__(
        self,
        ledger: ProofLedger,
        intern_id: str,
        scenario_id: str = "stream_resilience_v1",
        cohort_salt: str = "SITMV-2026-Q4",
        packet_count: int = 20,
    ) -> None:
        self.ledger = ledger
        self.intern_id = intern_id
        self.scenario_id = scenario_id
        self.seed_hex = derive_seed(intern_id, scenario_id, cohort_salt)
        self.seed_int = int(self.seed_hex[:16], 16)
        self.run_id = f"{intern_id}_{scenario_id}_{self.seed_hex[:8]}_{uuid.uuid4().hex[:6]}"
        self.packet_count = packet_count

        self.rng = random.Random(self.seed_int)
        self.faker = Faker()
        self.faker.seed_instance(self.seed_int)

        provider = TracerProvider()
        exporter = LedgerSpanExporter(
            ledger=self.ledger,
            run_id=self.run_id,
            intern_id=self.intern_id,
            simulation_seed=self.seed_hex,
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        self.tracer = provider.get_tracer("sitmv.sandbox")

    def _generate_packet(self, idx: int) -> tuple[dict, str]:
        packet = {
            "tx_id": self.faker.uuid4(),
            "user": self.faker.user_name(),
            "amount": round(self.rng.uniform(10.0, 500.0), 2),
            "currency": "USD",
        }
        chaos_mode = "none"
        if idx in (6, 13):
            chaos_mode = "corrupt_schema"
            packet["amount"] = "NaN_CORRUPTED"
        elif idx in (10, 17):
            chaos_mode = "latency_spike"
            packet["injected_delay_ms"] = self.rng.randint(250, 600)
        return packet, chaos_mode

    def execute(self, candidate_handler: Callable[[dict], dict]) -> str:
        env = simpy.Environment()

        def stream_process():
            with self.tracer.start_as_current_span("simulation_init") as init_span:
                init_span.set_attribute("scenario_id", self.scenario_id)
                init_span.set_attribute("packet_count", self.packet_count)

            for idx in range(self.packet_count):
                packet, chaos_mode = self._generate_packet(idx)
                yield env.timeout(1)

                with self.tracer.start_as_current_span("process_packet") as span:
                    span.set_attribute("packet_idx", idx)
                    span.set_attribute("chaos_mode", chaos_mode)
                    try:
                        result = candidate_handler(packet)
                        status = result.get("status", "unknown")
                        recovered = (
                            chaos_mode != "none" and status in ("quarantined", "recovered")
                        )
                        passed = (chaos_mode == "none" and status == "ok") or recovered
                        span.set_attribute("passed", passed)
                        span.set_attribute("chaos_recovered", recovered)
                        span.set_attribute("handler_status", status)
                    except Exception as exc:
                        span.set_attribute("passed", False)
                        span.set_attribute("chaos_recovered", False)
                        span.set_attribute("error_type", type(exc).__name__)

        env.process(stream_process())
        env.run()
        return self.run_id

from prometheus_client import CollectorRegistry, Counter, Histogram


class Metrics:
    """Prometheus metrics of one app instance."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.spans = Counter(
            "afr_spans", "Spans received, by outcome", ["outcome"], registry=self.registry
        )
        self.refused = Counter(
            "afr_exports_refused", "Exports refused, by reason", ["reason"], registry=self.registry
        )
        self.ingest_seconds = Histogram(
            "afr_ingest_seconds",
            "Time to decode, redact and store one export",
            registry=self.registry,
        )
        self.maintenance_failures = Counter(
            "afr_maintenance_failures", "Failed partition/retention runs", registry=self.registry
        )

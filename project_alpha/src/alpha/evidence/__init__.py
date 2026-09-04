"""Evidence & Trade Intelligence.

Persists every generated signal as a measurable lifecycle record
(SIGNAL_CREATED → CONFIDENCE_EVALUATED → ACCEPTED/REJECTED →
RISK_DECISION → ENTRY → POSITION_OPEN → MTM → EXIT → REALIZED_PNL →
FINAL_OUTCOME) and computes statistics over the journal: performance,
confidence calibration, rejection analytics, strategy attribution, and
market-regime breakdowns.

Architecture mirrors ``alpha.analytics``: a JSONL ``EvidenceStore``, a
journaling service (``EvidenceJournal``), and a statistics engine
(``EvidenceEngine``).  Recording is exception-safe and additive; the
journal never alters signal generation, risk decisions, or execution.
"""

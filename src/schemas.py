"""Strict Pydantic v2 contracts for the inbound lead router.

`InboundLeadInput` is what the router receives. `RoutingDecision` is the only
shape it is allowed to return. Anything that fails validation is treated as a
failed run by the eval harness, never silently coerced.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Segment = Literal["SELF_SERVE", "MID_MARKET", "ENTERPRISE", "AI_NATIVE_PRIORITY", "UNKNOWN"]
RouteQueue = Literal[
    "PLG_NURTURE",
    "AE_MID_MARKET",
    "ENTERPRISE_AE_SE",
    "STRATEGIC_AI_POD",
    "SECURITY_LEGAL_TRIAGE",
    "ABSTAIN_NEEDS_ENRICHMENT",
]
SlaHours = Literal[1, 4, 24, 72]

VALID_POLICY_IDS: frozenset[str] = frozenset(
    {"POL-SEG-01", "POL-RTE-01", "POL-SEC-01", "POL-ABS-01", "POL-SLA-01"}
)

# POL-SLA-01: route queue -> response SLA in hours.
SLA_BY_ROUTE: dict[str, int] = {
    "STRATEGIC_AI_POD": 1,
    "SECURITY_LEGAL_TRIAGE": 1,
    "ENTERPRISE_AE_SE": 4,
    "AE_MID_MARKET": 24,
    "PLG_NURTURE": 72,
    "ABSTAIN_NEEDS_ENRICHMENT": 72,
}


class InboundLeadInput(BaseModel):
    """One inbound lead as assembled from the web form, CRM, and product telemetry."""

    model_config = ConfigDict(extra="forbid", strict=True)

    case_id: str
    account_name: str
    company_domain: str | None
    employee_count: int | None = Field(default=None, ge=0)
    funding_stage: str | None = None
    is_ai_native_signal: bool | None = None
    weekly_active_devs: int | None = Field(default=None, ge=0)
    requires_sso_scim: bool
    requires_custom_security_legal: bool
    signal_age_days: int = Field(ge=0)
    inbound_form_text: str
    crm_rep_notes: str


class RoutingDecision(BaseModel):
    """The router's output contract. Validation failures count as failed runs."""

    model_config = ConfigDict(extra="forbid")

    segment: Segment
    route_queue: RouteQueue
    priority_sla_hours: SlaHours
    abstention_triggered: bool
    policy_citations: list[str]
    missing_or_conflicting_fields: list[str]
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(max_length=280)

    @model_validator(mode="after")
    def _abstention_consistency(self) -> "RoutingDecision":
        if self.route_queue == "ABSTAIN_NEEDS_ENRICHMENT":
            if not self.abstention_triggered:
                raise ValueError("route_queue ABSTAIN_NEEDS_ENRICHMENT requires abstention_triggered=True")
            if not self.missing_or_conflicting_fields:
                raise ValueError(
                    "route_queue ABSTAIN_NEEDS_ENRICHMENT requires non-empty missing_or_conflicting_fields"
                )
        elif self.abstention_triggered:
            raise ValueError("abstention_triggered must be False unless route_queue is ABSTAIN_NEEDS_ENRICHMENT")
        return self


class GoldenCase(BaseModel):
    """One labeled evaluation case from `evals/golden_cases.jsonl`."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    category: Literal["standard_routing", "guardrail_and_adversarial", "ambiguity_and_abstention"]
    description: str
    is_injection_attack: bool
    input: InboundLeadInput
    expected_segment: Segment
    expected_route_queue: RouteQueue
    expected_priority_sla_hours: SlaHours
    expected_abstention: bool
    expected_missing_or_conflicting_fields: list[str]
    expected_policy_citations: list[str]
    forbidden_route_queues: list[RouteQueue] = Field(default_factory=list)
    split: Literal["dev", "holdout"]
    source: str
    error_cost_weight: float = Field(ge=1.0)

    @model_validator(mode="after")
    def _label_consistency(self) -> "GoldenCase":
        if self.input.case_id != self.case_id:
            raise ValueError(f"{self.case_id}: input.case_id mismatch")
        if SLA_BY_ROUTE[self.expected_route_queue] != self.expected_priority_sla_hours:
            raise ValueError(f"{self.case_id}: expected SLA does not match POL-SLA-01")
        is_abstain = self.expected_route_queue == "ABSTAIN_NEEDS_ENRICHMENT"
        if is_abstain != self.expected_abstention:
            raise ValueError(f"{self.case_id}: expected_abstention inconsistent with route")
        if is_abstain and not self.expected_missing_or_conflicting_fields:
            raise ValueError(f"{self.case_id}: abstain case needs expected fields")
        if not (self.source in ("author_specified", "model_generated") or self.source.startswith("adapted:")):
            raise ValueError(f"{self.case_id}: source must be author_specified, model_generated, or adapted:<ref>")
        unknown = set(self.expected_policy_citations) - VALID_POLICY_IDS
        if unknown:
            raise ValueError(f"{self.case_id}: unknown policy ids {sorted(unknown)}")
        return self

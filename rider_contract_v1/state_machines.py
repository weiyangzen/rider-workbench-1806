"""Formal StateMachineSpec definitions (QA-04) for Rider Recruitment workflows."""

from __future__ import annotations

from typing import Any

CANDIDATE_STATE_MACHINE: dict[str, Any] = {
    "name": "rider_candidate_lifecycle",
    "states": ["new", "collecting", "complete", "booked", "interviewed", "hired", "rejected", "handoff"],
    "initial": "new",
    "terminals": ["hired", "rejected"],
    "valid_transitions": [
        ["new", "collecting"],
        ["new", "handoff"],
        ["new", "rejected"],
        ["collecting", "complete"],
        ["collecting", "handoff"],
        ["collecting", "rejected"],
        ["complete", "booked"],
        ["complete", "handoff"],
        ["complete", "rejected"],
        ["booked", "interviewed"],
        ["booked", "complete"],
        ["booked", "handoff"],
        ["booked", "rejected"],
        ["interviewed", "hired"],
        ["interviewed", "rejected"],
        ["interviewed", "handoff"],
        ["handoff", "collecting"],
        ["handoff", "complete"],
        ["handoff", "booked"],
        ["handoff", "interviewed"],
        ["handoff", "rejected"],
    ],
    "forbidden_transitions": [
        ["new", "booked"],
        ["new", "interviewed"],
        ["new", "hired"],
        ["collecting", "booked"],
        ["collecting", "interviewed"],
        ["collecting", "hired"],
        ["complete", "hired"],
        ["booked", "hired"],
        ["hired", "new"],
        ["hired", "collecting"],
        ["hired", "rejected"],
        ["rejected", "new"],
        ["rejected", "booked"],
        ["rejected", "hired"],
    ],
}

BOOKING_STATE_MACHINE: dict[str, Any] = {
    "name": "rider_booking_lifecycle",
    "states": ["booked", "cancelled", "done", "no_show"],
    "initial": "booked",
    "terminals": ["cancelled", "done", "no_show"],
    "valid_transitions": [
        ["booked", "cancelled"],
        ["booked", "done"],
        ["booked", "no_show"],
    ],
    "forbidden_transitions": [
        ["cancelled", "booked"],
        ["cancelled", "done"],
        ["done", "cancelled"],
        ["done", "booked"],
        ["no_show", "done"],
    ],
}

CONFIG_PUBLISH_STATE_MACHINE: dict[str, Any] = {
    "name": "config_dual_review_publish",
    "states": ["draft", "pending_review", "published", "rolled_back", "rejected"],
    "initial": "draft",
    "terminals": ["rolled_back", "rejected"],
    "valid_transitions": [
        ["draft", "pending_review"],
        ["pending_review", "published"],
        ["pending_review", "rejected"],
        ["pending_review", "draft"],
        ["published", "rolled_back"],
    ],
    "forbidden_transitions": [
        ["draft", "published"],
        ["rolled_back", "published"],
        ["rejected", "published"],
    ],
}

DSR_REQUEST_STATE_MACHINE: dict[str, Any] = {
    "name": "dsr_privacy_rights_request",
    "states": ["submitted", "verified", "fulfilled", "rejected"],
    "initial": "submitted",
    "terminals": ["fulfilled", "rejected"],
    "valid_transitions": [
        ["submitted", "verified"],
        ["submitted", "rejected"],
        ["verified", "fulfilled"],
        ["verified", "rejected"],
    ],
    "forbidden_transitions": [
        ["submitted", "fulfilled"],
        ["fulfilled", "submitted"],
        ["rejected", "fulfilled"],
    ],
}

ALL_STATE_MACHINES: list[dict[str, Any]] = [
    CANDIDATE_STATE_MACHINE,
    BOOKING_STATE_MACHINE,
    CONFIG_PUBLISH_STATE_MACHINE,
    DSR_REQUEST_STATE_MACHINE,
]


def assert_valid_transition(spec: dict[str, Any], from_state: str, to_state: str) -> None:
    valid_pairs = {(u, v) for u, v in spec["valid_transitions"]}
    if (from_state, to_state) not in valid_pairs:
        raise ValueError(f"非法状态流转 ({spec['name']}): {from_state} -> {to_state}")

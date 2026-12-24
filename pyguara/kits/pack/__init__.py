"""Shared-blackboard coordination vocabulary for a pack of AI agents.

For squad and pack-tactics games: role tagging, group commands,
threat/retreat bookkeeping, and per-member flanking-vector assignment,
all read/write helpers over a shared `pyguara.ai.blackboard.Blackboard`.
"""

from pyguara.kits.pack.pack import (
    PackCommand,
    PackMember,
    PackRole,
    assign_flanker_vector,
    clear_reinforcements,
    current_command,
    flanker_vector_for,
    issue_command,
    reinforcements_requested,
    request_reinforcements,
    retreat_threshold,
    set_retreat_threshold,
    set_threat,
    threat_position,
)

__all__ = [
    "PackCommand",
    "PackMember",
    "PackRole",
    "assign_flanker_vector",
    "clear_reinforcements",
    "current_command",
    "flanker_vector_for",
    "issue_command",
    "reinforcements_requested",
    "request_reinforcements",
    "retreat_threshold",
    "set_retreat_threshold",
    "set_threat",
    "threat_position",
]

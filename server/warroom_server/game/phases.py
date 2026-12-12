from dataclasses import dataclass, replace
from enum import IntEnum


class Phase(IntEnum):
    ECONOMY = 1
    PLANNING = 2
    MOVEMENT = 3
    CARRIER_AIRCRAFT = 4
    COMBAT = 5
    REFIT_DEPLOY = 6
    MORALE = 7
    PRODUCTION = 8


@dataclass(frozen=True)
class OfficerAssignments:
    scheduler: str
    planning: str | None = None
    combat: str | None = None
    economy_morale_production: str | None = None

    def __post_init__(self) -> None:
        if not self.scheduler.strip():
            raise ValueError("A scheduling officer is required.")

        optional = (self.planning, self.combat, self.economy_morale_production)
        if not any(player is not None for player in optional):
            return
        if any(player is None or not player.strip() for player in optional):
            raise ValueError("Assign all three optional officers together.")
        if len(set(optional)) != len(optional):
            raise ValueError("The three optional officers must be different players.")

    def lead_for(self, phase: Phase) -> str:
        if phase in (Phase.PLANNING, Phase.MOVEMENT, Phase.CARRIER_AIRCRAFT):
            return self.planning or self.scheduler
        if phase in (Phase.COMBAT, Phase.REFIT_DEPLOY):
            return self.combat or self.scheduler
        return self.economy_morale_production or self.scheduler


@dataclass(frozen=True)
class RoundState:
    officers: OfficerAssignments
    round_number: int = 1
    phase: Phase = Phase.ECONOMY

    def advance(
        self, player_id: str, *, expected_round: int, expected_phase: Phase
    ) -> "RoundState":
        if expected_round != self.round_number or expected_phase != self.phase:
            raise ValueError("The requested round or phase is no longer current.")

        lead = self.officers.lead_for(self.phase)
        if player_id not in (self.officers.scheduler, lead):
            raise PermissionError("Only the scheduler or the current phase lead may advance.")

        if self.phase == Phase.PRODUCTION:
            return replace(self, round_number=self.round_number + 1, phase=Phase.ECONOMY)
        return replace(self, phase=Phase(self.phase + 1))

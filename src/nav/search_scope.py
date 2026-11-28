"""Shared map/tier filtering for explicit candidates and navigation scopes."""

from dataclasses import dataclass

from src.nav.layered_map import layer_key


@dataclass(frozen=True, kw_only=True)
class SearchScope:
    layers: tuple | None = None

    def search_identity(self):
        return self.layers

    def expands_from(self, previous):
        return type(previous) is type(self) and self.layers == previous.layers

    def allows_map(self, map_id):
        return (self.layers is None or any(mid == map_id for mid, _ in self.layers)) and self._allows_map(map_id)

    def allows_tier(self, map_id, tier_id):
        selected = self.layers is None or (
            tier_id is not None and any(layer_key(mid, tier) == layer_key(map_id, tier_id) for mid, tier in self.layers)
        )
        return selected and self._allows_tier(map_id, tier_id)

    def allows_candidate(self, map_id, tier_id, x, z):
        return self.allows_tier(map_id, tier_id) and self._allows_candidate(map_id, tier_id, x, z)

    def _allows_map(self, map_id):
        return True

    def _allows_tier(self, map_id, tier_id):
        return True

    def _allows_candidate(self, map_id, tier_id, x, z):
        return True

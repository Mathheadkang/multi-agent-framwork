"""Growth-specific tools — market analysis stubs."""

from __future__ import annotations


# Placeholder: growth strategist tool-use helpers.
# Implement as needed when the growth agent gains tool-use capability.


def fetch_market_size(industry: str, region: str = "global") -> dict:
    """Return market size estimate for the given industry/region."""
    raise NotImplementedError("growth_tools: fetch_market_size not yet implemented")


def list_acquisition_channels(icp: dict) -> list[str]:
    """Return ranked acquisition channel suggestions for the given ICP."""
    raise NotImplementedError("growth_tools: list_acquisition_channels not yet implemented")

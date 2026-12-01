"""Common interface for every job source."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Job


class JobSource(ABC):
    """A source yields normalised :class:`Job` objects from somewhere."""

    name: str = "base"

    @abstractmethod
    def fetch(self) -> list[Job]:
        """Return all offers this source can find for the current config."""
        raise NotImplementedError

"""SecretStore: credential injection by ``value_ref`` name and the exact-value masking source.

The only module that reads ``WorkerSettings.credentials`` (import-linter C4a).
"""

from __future__ import annotations

from collections.abc import Mapping

from browserpilot.worker.settings import WorkerSettings


class UnknownSecretError(KeyError):
    """A ``value_ref`` names no configured credential."""


class SecretStore:
    def __init__(self, values: Mapping[str, str]) -> None:
        self._values = {k: v for k, v in values.items() if v}

    @classmethod
    def from_settings(cls, settings: WorkerSettings) -> SecretStore:
        return cls({k: v.get_secret_value() for k, v in settings.credentials.items()})

    def names(self) -> frozenset[str]:
        return frozenset(self._values)

    def has(self, name: str) -> bool:
        return name in self._values

    def resolve(self, name: str) -> str:
        try:
            return self._values[name]
        except KeyError:
            raise UnknownSecretError(name) from None

    def exact_values(self) -> list[str]:
        """Every configured value, for registration with the masker."""
        return list(self._values.values())

    def __repr__(self) -> str:
        return f"SecretStore(names={sorted(self._values)})"

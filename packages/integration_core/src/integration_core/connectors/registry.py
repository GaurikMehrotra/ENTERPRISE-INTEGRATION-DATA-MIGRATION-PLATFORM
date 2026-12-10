"""Connector registration and discovery."""

from __future__ import annotations

from importlib.metadata import entry_points
from typing import Any

from ..errors import ConfigurationError
from .base import Connector, ConnectorKind, ConnectorRuntime, ConnectorSpec, SourceConnector, TargetConnector

ENTRY_POINT_GROUP = "integration_core.connectors"


class ConnectorRegistry:
    def __init__(self) -> None:
        self._types: dict[str, type[Connector]] = {}

    def register(self, cls: type[Connector]) -> type[Connector]:
        spec = getattr(cls, "spec", None)
        if not isinstance(spec, ConnectorSpec):
            raise TypeError(f"{cls.__name__} must define a ConnectorSpec 'spec'")
        if spec.kind == ConnectorKind.SOURCE and not issubclass(cls, SourceConnector):
            raise TypeError(f"{cls.__name__} declares kind=source but is not a SourceConnector")
        if spec.kind == ConnectorKind.TARGET and not issubclass(cls, TargetConnector):
            raise TypeError(f"{cls.__name__} declares kind=target but is not a TargetConnector")
        existing = self._types.get(spec.type)
        if existing is not None and existing is not cls:
            raise ValueError(f"Connector type '{spec.type}' already registered")
        self._types[spec.type] = cls
        return cls

    def get(self, type_: str) -> type[Connector]:
        try:
            return self._types[type_]
        except KeyError:
            raise ConfigurationError(f"Unknown connector type '{type_}'") from None

    def specs(self, kind: ConnectorKind | None = None) -> list[ConnectorSpec]:
        return sorted((c.spec for c in self._types.values() if kind is None or c.spec.kind == kind),
                      key=lambda s: s.display_name)

    def validate_config(self, type_: str, config: dict[str, Any]) -> dict[str, Any]:
        from pydantic import ValidationError

        cls = self.get(type_)
        try:
            return cls.spec.config_model.model_validate(config).model_dump(mode="json")
        except ValidationError as exc:
            msgs = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors(include_url=False)[:5])
            raise ConfigurationError(f"Invalid connector configuration: {msgs}") from None

    def create(self, type_: str, config: dict[str, Any], runtime: ConnectorRuntime) -> Connector:
        cls = self.get(type_)
        return cls(cls.spec.config_model.model_validate(config), runtime)

    def load_entry_points(self) -> int:
        """Discover third-party connectors published under the ``integration_core.connectors``
        entry-point group. Each entry point must resolve to a Connector subclass."""
        n = 0
        for ep in entry_points(group=ENTRY_POINT_GROUP):
            self.register(ep.load())
            n += 1
        return n


default_connector_registry = ConnectorRegistry()


def register_connector(cls: type[Connector]) -> type[Connector]:
    """Class decorator registering into the default registry."""
    return default_connector_registry.register(cls)

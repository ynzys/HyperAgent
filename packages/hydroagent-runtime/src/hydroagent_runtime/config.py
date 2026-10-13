"""Explicit, deployment-neutral Runtime configuration."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    """Configuration for an isolated Runtime instance.

    ``data_dir`` is required so consumers cannot accidentally inherit the
    desktop application's user data directory.
    """

    data_dir: Path
    instance_id: str = "default"

    def __post_init__(self) -> None:
        if not str(self.data_dir).strip():
            raise ValueError("data_dir must be explicitly configured")
        if not self.instance_id.strip():
            raise ValueError("instance_id must not be empty")

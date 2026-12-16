from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from parser.registry import default_registry


@dataclass(frozen=True)
class Recording:
    session_id: str
    platform: str
    sample_hz: int
    columns: dict[str, tuple[float | None, ...]]
    started_at: datetime | None = None


def to_recording(parsed) -> Recording:
    samples = {name: {} for name in parsed.units}
    for ts, name, value in parsed.readings:
        samples[name][ts] = value
    stamps = sorted({ts for ts, _name, _value in parsed.readings})
    return Recording(
        session_id=parsed.session.session_id,
        platform=parsed.session.platform,
        sample_hz=parsed.session.sample_rate_hz,
        columns={name: tuple(map(found.get, stamps)) for name, found in samples.items()},
        started_at=parsed.session.started_at,
    )


def load_recordings(root, registry=None) -> tuple[Recording, ...]:
    registry = registry or default_registry()
    by_content = {}
    for path in sorted(Path(root).rglob("*.csv")):
        try:
            parsed = registry.parse(path)
        except Exception:
            # already reported by integrity.unreadable_file
            continue
        if parsed.packet_id not in by_content:
            by_content[parsed.packet_id] = to_recording(parsed)
    return tuple(by_content.values())

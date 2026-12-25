"""Reports what a run is doing, one JSON line per event, so an interface can follow it. Never affects the run."""
import json
import time
from pathlib import Path
from typing import Callable

Emit = Callable[..., None]


def silent(type: str, **data) -> None:
    pass


def to_file(path: Path) -> Emit:
    def emit(type: str, **data) -> None:
        with path.open("a") as f:
            f.write(json.dumps({"t": time.time(), "type": type, **data}) + "\n")
    return emit

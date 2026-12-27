"""Project configuration loaded from config.toml."""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Paths:
    romfs_message: Path
    db: Path
    mod_out: Path
    glossary: Path
    overrides: Path
    rusisms: Path
    assets: Path = Path("assets/romfs")   # files copied into the mod's romfs as they are


@dataclass
class Ollama:
    url: str
    timeout: int
    primary: str
    secondary: str
    temperatures: list


@dataclass
class Pilot:
    archives: list
    file_prefixes: list


@dataclass
class Config:
    paths: Paths
    ollama: Ollama
    pilot: Pilot
    bulk_order: list = field(default_factory=list)   # archives `translate --all` does first
    version: str = ""   # of the release `pack` makes


def load_config(path="config.toml") -> Config:
    with open(path, "rb") as f:
        d = tomllib.load(f)
    p = {k: Path(v) for k, v in d["paths"].items()}
    o = d["ollama"]
    return Config(
        Paths(**p),
        Ollama(o["url"], int(o["timeout"]), o["primary"], o["secondary"],
               [float(t) for t in o["temperatures"]]),
        Pilot(list(d["pilot"]["archives"]), list(d["pilot"]["file_prefixes"])),
        list(d.get("bulk", {}).get("order", [])),
        d.get("mod", {}).get("version", ""),
    )

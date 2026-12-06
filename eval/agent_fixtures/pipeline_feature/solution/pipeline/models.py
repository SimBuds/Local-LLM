"""The records that move through the pipeline."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Listing:
    id: str
    title: str
    company: str
    salary: int
    posted: date
    tags: tuple = ()
    region: str = "unknown"


@dataclass(frozen=True)
class Scored:
    listing: Listing
    score: int

"""The records that move through the pipeline."""

from dataclasses import dataclass
from datetime import date

from pipeline.regions import normalise


@dataclass(frozen=True)
class Listing:
    id: str
    title: str
    company: str
    salary: int
    posted: date
    tags: tuple = ()
    region: str = None

    def __post_init__(self):
        object.__setattr__(self, "region", normalise(self.region))


@dataclass(frozen=True)
class Scored:
    listing: Listing
    score: int

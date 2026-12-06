"""How a kept listing ranks."""

from pipeline.dates import age_days
from pipeline.models import Scored

MAX_SCORE = 100


def salary_points(salary, tiers):
    for threshold, points in tiers:
        if salary >= threshold:
            return points
    return 0


def score(listing, config, today):
    total = salary_points(listing.salary, config["salary_tiers"])
    total += sum(config["tag_weights"].get(tag, 0) for tag in listing.tags)
    if 0 <= age_days(listing.posted, today) <= config["fresh_days"]:
        total += config["fresh_bonus"]
    total += config["region_bonus"].get(listing.region, 0)
    return max(0, min(MAX_SCORE, total))


def score_all(listings, config, today):
    scored = [Scored(item, score(item, config, today)) for item in listings]
    return sorted(scored, key=lambda s: (-s.score, s.listing.id))

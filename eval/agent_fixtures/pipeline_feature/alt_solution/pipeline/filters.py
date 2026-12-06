"""Which listings are kept."""

from pipeline.text import key


def keep(listing, config):
    if listing.salary < config["min_salary"]:
        return False
    if key(listing.company) in config["exclude_companies"]:
        return False
    return all(tag in listing.tags for tag in config["required_tags"])


def apply_filters(listings, config):
    banned = config["exclude_regions"]
    return [item for item in listings if item.region not in banned and keep(item, config)]

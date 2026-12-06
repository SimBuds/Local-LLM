"""Which listings are kept."""

from pipeline.text import key


def keep(listing, config):
    if listing.salary < config["min_salary"]:
        return False
    if key(listing.company) in config["exclude_companies"]:
        return False
    if listing.region in config["exclude_regions"]:
        return False
    return all(tag in listing.tags for tag in config["required_tags"])


def apply_filters(listings, config):
    return [item for item in listings if keep(item, config)]

"""One listing per company, title and region."""

from pipeline.text import key


def identity(listing):
    return (key(listing.company), key(listing.title), listing.region)


def dedupe(listings):
    """Keep the newest of each set of duplicates, then the better paid.

    The result is in the order each identity was first seen.
    """
    best = {}
    for item in listings:
        held = best.get(identity(item))
        if held is None or (item.posted, item.salary) > (held.posted, held.salary):
            best[identity(item)] = item
    return list(best.values())

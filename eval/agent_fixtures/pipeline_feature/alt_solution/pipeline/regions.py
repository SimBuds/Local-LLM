"""Everything about regions in one place."""

NO_REGION = "unknown"


def normalise(value):
    if value is None:
        return NO_REGION
    return str(value).strip().lower() or NO_REGION


def tally(regions):
    """(region, count) pairs, most common first, then by name."""
    counts = {}
    for region in regions:
        counts[region] = counts.get(region, 0) + 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))

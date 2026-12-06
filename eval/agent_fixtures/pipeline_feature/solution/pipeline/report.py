"""The text report."""

from collections import Counter

COLUMNS = ("ID", "Title", "Company", "Region", "Salary", "Score")


def row(item):
    listing = item.listing
    return (listing.id, listing.title, listing.company, listing.region,
            str(listing.salary), str(item.score))


def render_text(scored):
    lines = [" | ".join(COLUMNS)]
    lines += [" | ".join(row(item)) for item in scored]
    lines += ["", f"Total: {len(scored)}"]
    counts = Counter(item.listing.region for item in scored)
    if counts:
        lines += ["By region:"]
        lines += [f"  {name}: {n}" for name, n in sorted(counts.items(), key=lambda c: (-c[1], c[0]))]
    return "\n".join(lines) + "\n"

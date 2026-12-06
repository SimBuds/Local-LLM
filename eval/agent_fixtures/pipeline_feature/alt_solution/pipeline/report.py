"""The text report."""

from pipeline.regions import tally

COLUMNS = ("ID", "Title", "Company", "Region", "Salary", "Score")


def row(item):
    listing = item.listing
    cells = [listing.id, listing.title, listing.company, str(listing.salary), str(item.score)]
    cells.insert(COLUMNS.index("Region"), listing.region)
    return tuple(cells)


def render_text(scored):
    lines = [" | ".join(COLUMNS)]
    lines += [" | ".join(row(item)) for item in scored]
    lines += ["", f"Total: {len(scored)}"]
    if scored:
        lines.append("By region:")
        for region, count in tally(item.listing.region for item in scored):
            lines.append("  " + region + ": " + str(count))
    return "\n".join(lines) + "\n"

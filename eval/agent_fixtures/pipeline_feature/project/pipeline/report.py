"""The text report."""

COLUMNS = ("ID", "Title", "Company", "Salary", "Score")


def row(item):
    listing = item.listing
    return (listing.id, listing.title, listing.company, str(listing.salary), str(item.score))


def render_text(scored):
    lines = [" | ".join(COLUMNS)]
    lines += [" | ".join(row(item)) for item in scored]
    lines += ["", f"Total: {len(scored)}"]
    return "\n".join(lines) + "\n"

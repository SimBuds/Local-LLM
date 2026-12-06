"""The JSON output, for the dashboard that reads it."""

import json


def record(item):
    listing = item.listing
    return {
        "region": listing.region,
        "id": listing.id,
        "title": listing.title,
        "company": listing.company,
        "salary": listing.salary,
        "posted": listing.posted.isoformat(),
        "tags": list(listing.tags),
        "score": item.score,
    }


def to_json(scored):
    return json.dumps([record(item) for item in scored], indent=2) + "\n"

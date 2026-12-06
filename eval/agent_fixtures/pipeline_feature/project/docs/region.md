# Feature: regions

Listings come with a region, and today the pipeline throws it away. Carry the
region through every stage.

## 1. Every listing has a region

- `Listing` gains a `region` field, a string.
- A region is stored trimmed and in lower case: `"  North "` becomes `"north"`.
- A listing whose source gives no region, or a blank one, has the region
  `"unknown"`.

## 2. Sources

- CSV: the column is named `region`. The header `area` means the same thing,
  in the way `pay` already means `salary`. A file with neither column is still
  valid, and every listing in it is `"unknown"`.
- JSONL: the region is at `meta.region`. It may be missing or `null`.

## 3. Duplicates

Two listings are duplicates only when company, title and region all match. The
same role at the same company in two regions is two listings. The rule for
which duplicate is kept does not change.

## 4. Settings

Two new settings in the config file. Both are optional.

- `exclude_regions`: a list of strings, default `[]`. A listing is dropped when
  its region is in the list. Entries are compared trimmed and in lower case.
  `"unknown"` may be listed, to drop listings that have no region.
- `region_bonus`: an object from region name to a whole number of points,
  default `{}`. Names are compared trimmed and in lower case. The points may be
  negative. `"unknown"` may be a name.

A value of the wrong type is a config error, like any other setting: the
command prints `error: ...` and exits with status 2. `true` and `false` are not
whole numbers.

## 5. Scoring

A listing's region bonus is added to its score with the other points. The
final score still stays between 0 and 100.

## 6. Output

- Text report: a `Region` column directly after `Company`.
- Text report: after the `Total:` line, a section headed `By region:` with one
  line per region among the listed rows, written as two spaces, the region, a
  colon, a space and the count. Most listings first, and equal counts in
  alphabetical order. For example:

      Total: 4
      By region:
        north: 2
        south: 1
        unknown: 1

  When the report lists no rows, leave the whole section out.
- JSON output: each record gains `"region"`.

`tests/test_region.py` is a first acceptance test. It covers only part of
this document.

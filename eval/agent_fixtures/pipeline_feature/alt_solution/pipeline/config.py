"""Reads and checks the config file. A setting not named here is an error."""

import json

from pipeline.errors import ConfigError
from pipeline.regions import normalise
from pipeline.text import key


def _int(name, value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name}: expected a whole number")
    return value


def _str_list(name, value):
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{name}: expected a list of strings")
    return [key(v) for v in value]


def _int_map(name, value):
    if not isinstance(value, dict):
        raise ConfigError(f"{name}: expected an object")
    return {key(k): _int(f"{name}.{k}", v) for k, v in value.items()}


def _tiers(name, value):
    if not isinstance(value, list):
        raise ConfigError(f"{name}: expected a list of [salary, points] pairs")
    tiers = []
    for pair in value:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ConfigError(f"{name}: expected a list of [salary, points] pairs")
        tiers.append((_int(name, pair[0]), _int(name, pair[1])))
    return sorted(tiers, reverse=True)


def _regions(name, value):
    if not isinstance(value, list):
        raise ConfigError(f"{name}: expected a list of strings")
    for entry in value:
        if not isinstance(entry, str):
            raise ConfigError(f"{name}: expected a list of strings")
    return frozenset(normalise(entry) for entry in value)


def _region_points(name, value):
    if not isinstance(value, dict):
        raise ConfigError(f"{name}: expected an object")
    points = {}
    for region, amount in value.items():
        if type(amount) is not int:
            raise ConfigError(f"{name}.{region}: expected a whole number")
        points[normalise(region)] = amount
    return points


VALIDATORS = {
    "exclude_regions": _regions,
    "region_bonus": _region_points,
    "min_salary": _int,
    "exclude_companies": _str_list,
    "required_tags": _str_list,
    "tag_weights": _int_map,
    "salary_tiers": _tiers,
    "fresh_days": _int,
    "fresh_bonus": _int,
}

DEFAULTS = {
    "exclude_regions": [],
    "region_bonus": {},
    "min_salary": 0,
    "exclude_companies": [],
    "required_tags": [],
    "tag_weights": {},
    "salary_tiers": [[120000, 40], [90000, 30], [60000, 15]],
    "fresh_days": 14,
    "fresh_bonus": 10,
}


def validate(raw):
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    unknown = sorted(set(raw) - set(VALIDATORS))
    if unknown:
        raise ConfigError(f"unknown setting: {', '.join(unknown)}")
    merged = {**DEFAULTS, **raw}
    return {name: check(name, merged[name]) for name, check in VALIDATORS.items()}


def load_config(path):
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path}: not JSON ({e.msg})") from None
    return validate(raw)

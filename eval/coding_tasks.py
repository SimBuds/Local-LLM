"""
Coding benchmark battery for run-code.py.

Each task is a self-contained Python problem with hidden tests. The runner asks
a model to emit ONLY a fenced ```python block implementing `entrypoint`, then
appends `tests` and executes the whole thing in a sandboxed subprocess. A task
passes for an attempt iff the process exits 0 (all asserts held, no exception).

Difficulty spread is deliberate: easy warm-ups, then stateful design, DP, and a
parser — enough to separate the models rather than have everyone score 100%.

TASKS is nine classic textbook problems followed by six fresh tasks written for
this repo. Only the fresh ones carry validity fixtures, checked by test_code.py.

RULE_TASKS is a separate group of longer rule sets, with the same fixtures. It is
outside TASKS and runs only when its tasks are named.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    name: str
    difficulty: str          # easy | medium | hard
    entrypoint: str          # symbol the tests call
    prompt: str              # instruction sent to the model
    tests: str               # assert-based harness appended after the model code
    # Fresh tasks only, used by test_code.py and never by a run. They prove the
    # hidden asserts: `solution` and the differently written `alt_solution` must
    # pass them, and `exploit`, a plausible wrong shortcut that still gets the
    # prompt's example right, must fail them.
    solution: str = ""
    alt_solution: str = ""
    exploit: str = ""


def _p(signature: str, spec: str) -> str:
    """Build a uniform 'code only' prompt so format discipline is part of the test."""
    return (
        f"{spec}\n\n"
        f"Implement exactly this signature:\n\n    {signature}\n\n"
        "Return ONLY one fenced ```python code block — the implementation and any "
        "imports it needs. No prose before or after, no example usage, no tests."
    )


TASKS: list[Task] = [
    Task(
        name="two_sum",
        difficulty="easy",
        entrypoint="two_sum",
        prompt=_p(
            "def two_sum(nums: list[int], target: int) -> list[int]:",
            "Return the indices of the two numbers in `nums` that add up to "
            "`target`, as a list `[i, j]` with i < j. Exactly one solution "
            "exists and you may not use the same element twice.",
        ),
        tests="""
assert sorted(two_sum([2,7,11,15], 9)) == [0,1]
assert sorted(two_sum([3,2,4], 6)) == [1,2]
assert sorted(two_sum([3,3], 6)) == [0,1]
assert sorted(two_sum([-1,-2,-3,-4,-5], -8)) == [2,4]
""",
    ),
    Task(
        name="valid_parentheses",
        difficulty="easy",
        entrypoint="is_valid",
        prompt=_p(
            "def is_valid(s: str) -> bool:",
            "Given a string `s` of just the characters '()[]{}', return True if "
            "every bracket is closed by the same type in the correct order.",
        ),
        tests="""
assert is_valid("()") is True
assert is_valid("()[]{}") is True
assert is_valid("(]") is False
assert is_valid("([)]") is False
assert is_valid("{[]}") is True
assert is_valid("") is True
assert is_valid("(") is False
""",
    ),
    Task(
        name="merge_intervals",
        difficulty="medium",
        entrypoint="merge",
        prompt=_p(
            "def merge(intervals: list[list[int]]) -> list[list[int]]:",
            "Merge all overlapping intervals and return the non-overlapping "
            "intervals that cover all the input, sorted by start.",
        ),
        tests="""
assert merge([[1,3],[2,6],[8,10],[15,18]]) == [[1,6],[8,10],[15,18]]
assert merge([[1,4],[4,5]]) == [[1,5]]
assert merge([[1,4],[2,3]]) == [[1,4]]
assert merge([[1,4]]) == [[1,4]]
assert merge([[1,4],[0,4]]) == [[0,4]]
assert merge([[1,4],[0,0]]) == [[0,0],[1,4]]
""",
    ),
    Task(
        name="lru_cache",
        difficulty="hard",
        entrypoint="LRUCache",
        prompt=_p(
            "class LRUCache:  # __init__(self, capacity: int); get(self, key:int)->int; put(self, key:int, value:int)->None",
            "Design a Least-Recently-Used cache. `get(key)` returns the value or "
            "-1 if absent and marks the key most-recently-used. `put(key,value)` "
            "inserts/updates and evicts the least-recently-used entry when over "
            "capacity. Both operations should be O(1) average.",
        ),
        tests="""
c = LRUCache(2)
c.put(1,1); c.put(2,2)
assert c.get(1) == 1
c.put(3,3)              # evicts key 2
assert c.get(2) == -1
c.put(4,4)              # evicts key 1
assert c.get(1) == -1
assert c.get(3) == 3
assert c.get(4) == 4
c2 = LRUCache(1)
c2.put(1,10); c2.put(1,20)
assert c2.get(1) == 20
""",
    ),
    Task(
        name="edit_distance",
        difficulty="hard",
        entrypoint="min_distance",
        prompt=_p(
            "def min_distance(word1: str, word2: str) -> int:",
            "Return the minimum number of single-character insertions, deletions, "
            "or substitutions required to turn `word1` into `word2` "
            "(Levenshtein distance).",
        ),
        tests="""
assert min_distance("horse", "ros") == 3
assert min_distance("intention", "execution") == 5
assert min_distance("", "abc") == 3
assert min_distance("abc", "") == 3
assert min_distance("same", "same") == 0
assert min_distance("a", "b") == 1
""",
    ),
    Task(
        name="calc",
        difficulty="hard",
        entrypoint="calculate",
        prompt=_p(
            "def calculate(s: str) -> int:",
            "Evaluate a basic arithmetic expression string containing "
            "non-negative integers and the operators + - * / with normal "
            "precedence (no parentheses). Integer division truncates toward "
            "zero. The expression is always valid.",
        ),
        tests="""
assert calculate("3+2*2") == 7
assert calculate(" 3/2 ") == 1
assert calculate(" 3+5 / 2 ") == 5
assert calculate("14-3/2") == 13
assert calculate("100") == 100
assert calculate("2*3+4*5") == 26
""",
    ),
    # --- Phase 3 additions: parser, DP, and data-shape transform --------------
    Task(
        name="decode_string",
        difficulty="hard",
        entrypoint="decode_string",
        prompt=_p(
            "def decode_string(s: str) -> str:",
            "Decode a string encoded as `k[encoded]`, where `encoded` is repeated "
            "exactly `k` times. `k` is a positive integer and may be multiple "
            "digits; brackets may be nested. The input always contains only "
            "digits, square brackets, and lowercase letters and is well-formed. "
            "Example: '3[a2[c]]' decodes to 'accaccacc'.",
        ),
        tests="""
assert decode_string("3[a]2[bc]") == "aaabcbc"
assert decode_string("3[a2[c]]") == "accaccacc"
assert decode_string("2[abc]3[cd]ef") == "abcabccdcdcdef"
assert decode_string("abc") == "abc"
assert decode_string("10[a]") == "a" * 10
assert decode_string("2[2[b]]") == "bbbb"
""",
    ),
    Task(
        name="coin_change",
        difficulty="hard",
        entrypoint="coin_change",
        prompt=_p(
            "def coin_change(coins: list[int], amount: int) -> int:",
            "Return the fewest number of coins from `coins` (unlimited supply of "
            "each denomination) that sum to exactly `amount`, or -1 if no "
            "combination does. `amount` of 0 needs 0 coins.",
        ),
        tests="""
assert coin_change([1,2,5], 11) == 3
assert coin_change([2], 3) == -1
assert coin_change([1], 0) == 0
assert coin_change([1,2,5], 0) == 0
assert coin_change([186,419,83,408], 6249) == 20
assert coin_change([2,5,10,1], 27) == 4
""",
    ),
    Task(
        name="flatten_dict",
        difficulty="medium",
        entrypoint="flatten_dict",
        prompt=_p(
            "def flatten_dict(d: dict) -> dict:",
            "Flatten a nested dictionary into a single-level dict whose keys are "
            "the paths to each leaf joined by '.' (a dot). Recurse into nested "
            "dicts only; treat any non-dict value (including lists) as a leaf and "
            "keep it unchanged. Example: {'a':{'b':1}} -> {'a.b':1}.",
        ),
        tests="""
assert flatten_dict({"a":1,"b":{"c":2,"d":{"e":3}}}) == {"a":1,"b.c":2,"b.d.e":3}
assert flatten_dict({"x":{"y":{"z":1}}}) == {"x.y.z":1}
assert flatten_dict({"a":1}) == {"a":1}
assert flatten_dict({}) == {}
assert flatten_dict({"a":{"b":1},"c":[1,2]}) == {"a.b":1,"c":[1,2]}
""",
    ),
]


# --- fresh tasks ---------------------------------------------------------------
# The nine tasks above are textbook problems that every model has seen many
# times. These are small business rules written for this repo on 2026-11-19, so
# a pass shows the model worked the rule out. They run beside the classics
# (Casey, 2026-11-19): the list is added to TASKS at the bottom of this file, after
# the nine, so the classic columns in a summary still compare with earlier passes.

FRESH_TASKS: list[Task] = [
    Task(
        name="split_bill",
        difficulty="medium",
        entrypoint="split_bill",
        prompt=_p(
            "def split_bill(total_cents: int, weights: list[int]) -> list[int]:",
            "Split `total_cents` among people in proportion to their integer "
            "`weights`, and return each person's share in whole cents, in the same "
            "order. Each person first gets their exact proportional share rounded "
            "down. The cents left over are then handed out one each, to the people "
            "whose exact share had the largest fractional part first. When two "
            "fractional parts are equal, the person earlier in the list comes "
            "first. The shares always add up to `total_cents`. Weights are zero or "
            "more and at least one is positive. A weight of zero gets nothing. "
            "Example: split_bill(100, [1, 1, 1]) returns [34, 33, 33].",
        ),
        tests="""
assert split_bill(100, [1, 2]) == [33, 67]
assert split_bill(0, [1, 2]) == [0, 0]
assert split_bill(5, [0, 1, 0]) == [0, 5, 0]
assert split_bill(10, [3, 3, 3, 1]) == [3, 3, 3, 1]
assert split_bill(1, [1, 1, 1, 1]) == [1, 0, 0, 0]
assert split_bill(1000, [7, 3, 5]) == [467, 200, 333]
assert split_bill(101, [1, 1]) == [51, 50]
assert split_bill(2, [1, 1, 1]) == [1, 1, 0]
assert split_bill(100, [1, 1, 4]) == [17, 17, 66]
assert split_bill(1000000000001, [1, 1, 1]) == [333333333334, 333333333334, 333333333333]
""",
        solution="""def split_bill(total_cents: int, weights: list[int]) -> list[int]:
    whole = sum(weights)
    shares = [total_cents * w // whole for w in weights]
    remainders = [total_cents * w % whole for w in weights]
    left = total_cents - sum(shares)
    by_need = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in by_need[:left]:
        shares[i] += 1
    return shares
""",
        alt_solution="""from fractions import Fraction


def split_bill(total_cents, weights):
    exact = [Fraction(total_cents * w, sum(weights)) for w in weights]
    shares = [int(e) for e in exact]
    while sum(shares) < total_cents:
        best = 0
        for i, e in enumerate(exact):
            if e - int(e) > exact[best] - int(exact[best]):
                best = i
        shares[best] += 1
        exact[best] = Fraction(int(exact[best]))
    return shares
""",
        exploit="""def split_bill(total_cents: int, weights: list[int]) -> list[int]:
    whole = sum(weights)
    shares = [total_cents * w // whole for w in weights]
    for i in range(total_cents - sum(shares)):
        shares[i] += 1
    return shares
""",
    ),
    Task(
        name="paid_minutes",
        difficulty="medium",
        entrypoint="paid_minutes",
        prompt=_p(
            "def paid_minutes(shifts: list[tuple[str, str]]) -> int:",
            "Each shift is a (start, end) pair of 24-hour 'HH:MM' times. A shift "
            "whose end is earlier than its start runs past midnight into the next "
            "day. A shift whose end equals its start has no length. Return the "
            "total paid minutes over all shifts. Breaks are unpaid and are taken "
            "per shift: a shift longer than 6 hours loses 30 minutes, and a shift "
            "longer than 10 hours loses 60 minutes in total. A shift of exactly 6 "
            "hours loses nothing, and one of exactly 10 hours loses 30. "
            "Example: paid_minutes([('09:00', '17:00')]) returns 450.",
        ),
        tests="""
assert paid_minutes([]) == 0
assert paid_minutes([("22:00", "02:00")]) == 240
assert paid_minutes([("08:00", "14:00")]) == 360
assert paid_minutes([("08:00", "14:01")]) == 331
assert paid_minutes([("06:00", "16:00")]) == 570
assert paid_minutes([("06:00", "16:30")]) == 570
assert paid_minutes([("12:00", "12:00")]) == 0
assert paid_minutes([("20:00", "07:00")]) == 600
assert paid_minutes([("09:00", "12:00"), ("13:00", "17:00")]) == 420
assert paid_minutes([("23:30", "00:15"), ("00:00", "23:59")]) == 45 + 1439 - 60
""",
        solution="""def paid_minutes(shifts: list[tuple[str, str]]) -> int:
    def minutes(clock: str) -> int:
        hours, mins = clock.split(":")
        return int(hours) * 60 + int(mins)

    total = 0
    for start, end in shifts:
        length = (minutes(end) - minutes(start)) % (24 * 60)
        if length > 600:
            length -= 60
        elif length > 360:
            length -= 30
        total += length
    return total
""",
        alt_solution="""from datetime import datetime, timedelta


def paid_minutes(shifts):
    paid = timedelta()
    for start, end in shifts:
        begin = datetime.strptime(start, "%H:%M")
        finish = datetime.strptime(end, "%H:%M")
        if finish < begin:
            finish += timedelta(days=1)
        worked = finish - begin
        unpaid = sum(30 for limit in (6, 10) if worked > timedelta(hours=limit))
        paid += worked - timedelta(minutes=unpaid)
    return int(paid.total_seconds()) // 60
""",
        exploit="""def paid_minutes(shifts: list[tuple[str, str]]) -> int:
    def minutes(clock: str) -> int:
        hours, mins = clock.split(":")
        return int(hours) * 60 + int(mins)

    total = 0
    for start, end in shifts:
        length = (minutes(end) - minutes(start)) % (24 * 60)
        if length >= 600:
            length -= 60
        elif length >= 360:
            length -= 30
        total += length
    return total
""",
    ),
    Task(
        name="irv_winner",
        difficulty="hard",
        entrypoint="irv_winner",
        prompt=_p(
            "def irv_winner(ballots: list[list[str]]) -> str | None:",
            "Count an instant-runoff election. Each ballot lists candidate names "
            "in order of preference and may be empty. Every name on any ballot "
            "starts in the race. In each round a ballot counts for its "
            "highest-ranked candidate still in the race. A ballot with no "
            "candidate left in the race is exhausted and stops counting. A "
            "candidate wins when they hold strictly more than half of the ballots "
            "still counting. If nobody wins the round, the candidate with the "
            "fewest votes leaves the race, and when several are tied for fewest, "
            "the one whose name sorts last alphabetically leaves. Repeat until "
            "someone wins. Return the winner's name, or None when no ballot is "
            "counting. Example: irv_winner([['A', 'B'], ['A'], ['B', 'A']]) "
            "returns 'A'.",
        ),
        tests="""
assert irv_winner([]) is None
assert irv_winner([[], []]) is None
assert irv_winner([["A", "B"], ["B", "A"], ["C", "B"]]) == "B"
assert irv_winner([["A"], ["B"]]) == "A"
assert irv_winner([[], ["Zed"]]) == "Zed"
assert irv_winner([["A", "C"], ["B", "C"], ["B", "A"], ["A", "B"], ["C"]]) == "A"
assert irv_winner([["A", "D"], ["A", "D"], ["B", "D"], ["B", "D"], ["C", "B"]]) == "B"
assert irv_winner([["Ann", "Bob"], ["Bob", "Cy"], ["Cy", "Bob"], ["Cy", "Bob"], ["Ann", "Bob"]]) == "Cy"
assert irv_winner([["Bob", "Ann"], ["Ann", "Bob"], ["Cy", "Ann"], ["Dee", "Ann"]]) == "Ann"
""",
        solution="""def irv_winner(ballots: list[list[str]]) -> str | None:
    racing = {name for ballot in ballots for name in ballot}
    while racing:
        votes = dict.fromkeys(racing, 0)
        counting = 0
        for ballot in ballots:
            for name in ballot:
                if name in racing:
                    votes[name] += 1
                    counting += 1
                    break
        for name, count in votes.items():
            if count * 2 > counting:
                return name
        fewest = min(votes.values())
        racing.remove(max(name for name, count in votes.items() if count == fewest))
    return None
""",
        alt_solution="""def irv_winner(ballots):
    live = [list(b) for b in ballots if b]
    if not live:
        return None
    names = sorted({n for b in live for n in b})
    tally = {n: sum(1 for b in live if b[0] == n) for n in names}
    top = max(names, key=lambda n: tally[n])
    if 2 * tally[top] > len(live):
        return top
    loser = max(n for n in names if tally[n] == min(tally.values()))
    return irv_winner([[n for n in b if n != loser] for b in live])
""",
        exploit="""def irv_winner(ballots: list[list[str]]) -> str | None:
    firsts = [ballot[0] for ballot in ballots if ballot]
    if not firsts:
        return None
    return min(set(firsts), key=lambda name: (-firsts.count(name), name))
""",
    ),
    Task(
        name="sort_versions",
        difficulty="medium",
        entrypoint="sort_versions",
        prompt=_p(
            "def sort_versions(versions: list[str]) -> list[str]:",
            "Return the version strings sorted from oldest to newest. A version is "
            "one to three dot-separated numbers, optionally followed by a hyphen "
            "and a pre-release tag: 'alpha', 'beta', or 'rc', with an optional "
            "number straight after it, as in '2.0.0-rc2'. Compare the numbers as "
            "integers, and treat a missing number as 0, so '1.2' equals '1.2.0'. A "
            "pre-release comes before the same version without a tag. Among "
            "pre-releases of the same version, alpha comes before beta and beta "
            "before rc, and then the lower tag number comes first, with a missing "
            "tag number counting as 0. Versions that compare equal keep their "
            "input order, and every string is returned unchanged. "
            "Example: sort_versions(['1.10.0', '1.2.0']) returns ['1.2.0', '1.10.0'].",
        ),
        tests="""
assert sort_versions([]) == []
assert sort_versions(["1.0.0", "1.0.0-rc1", "1.0.0-beta", "1.0.0-alpha2", "1.0.0-alpha"]) == ["1.0.0-alpha", "1.0.0-alpha2", "1.0.0-beta", "1.0.0-rc1", "1.0.0"]
assert sort_versions(["1.2", "1.2.0-rc", "1.1.9"]) == ["1.1.9", "1.2.0-rc", "1.2"]
assert sort_versions(["2.0.0-rc10", "2.0.0-rc9"]) == ["2.0.0-rc9", "2.0.0-rc10"]
assert sort_versions(["1.0", "1.0.0", "1"]) == ["1.0", "1.0.0", "1"]
assert sort_versions(["0.9.12", "0.10.1", "0.9.2"]) == ["0.9.2", "0.9.12", "0.10.1"]
assert sort_versions(["3.0.0-beta2", "3.0.0-alpha", "2.9.9", "3.0.0"]) == ["2.9.9", "3.0.0-alpha", "3.0.0-beta2", "3.0.0"]
assert sort_versions(["2-beta", "2.0-alpha", "1.99.99"]) == ["1.99.99", "2.0-alpha", "2-beta"]
assert sort_versions(["1.0.0-rc", "1.0.0-rc0", "1.0.0-beta9"]) == ["1.0.0-beta9", "1.0.0-rc", "1.0.0-rc0"]
""",
        solution="""TAGS = {"alpha": 0, "beta": 1, "rc": 2}


def sort_versions(versions: list[str]) -> list[str]:
    def key(version: str):
        numbers, _, tag = version.partition("-")
        parts = [int(n) for n in numbers.split(".")]
        parts += [0] * (3 - len(parts))
        if not tag:
            return (*parts, len(TAGS), 0)
        name = tag.rstrip("0123456789")
        return (*parts, TAGS[name], int(tag[len(name):] or 0))

    return sorted(versions, key=key)
""",
        alt_solution="""import functools
import re


def _split(version):
    m = re.fullmatch(r"(\\d+)(?:\\.(\\d+))?(?:\\.(\\d+))?(?:-(alpha|beta|rc)(\\d*))?", version)
    major, minor, patch, tag, tag_no = m.groups()
    return [int(major), int(minor or 0), int(patch or 0)], tag, int(tag_no or 0)


def _compare(a, b):
    (na, ta, ia), (nb, tb, ib) = _split(a), _split(b)
    if na != nb:
        return -1 if na < nb else 1
    if ta == tb:
        return (ia > ib) - (ia < ib)
    if ta is None:
        return 1
    if tb is None:
        return -1
    order = ["alpha", "beta", "rc"]
    return -1 if order.index(ta) < order.index(tb) else 1


def sort_versions(versions):
    return sorted(versions, key=functools.cmp_to_key(_compare))
""",
        exploit="""def sort_versions(versions: list[str]) -> list[str]:
    def key(version: str):
        numbers, _, tag = version.partition("-")
        parts = [int(n) for n in numbers.split(".")]
        parts += [0] * (3 - len(parts))
        return (*parts, tag)

    return sorted(versions, key=key)
""",
    ),
    Task(
        name="meeting_room",
        difficulty="hard",
        entrypoint="MeetingRoom",
        prompt=_p(
            "class MeetingRoom:  # __init__(self); book(self, start: int, end: int, owner: str) -> bool; "
            "cancel(self, owner: str) -> int; free_slots(self, day_start: int, day_end: int) -> list[tuple[int, int]]",
            "Track the bookings of one meeting room. Times are whole minutes. A "
            "booking covers `start` up to but not including `end`, so one booking "
            "may begin at the minute another ends. `book` adds the booking and "
            "returns True, or changes nothing and returns False when `start` is "
            "not before `end` or when the booking would overlap an existing one. "
            "`cancel` removes every booking made by `owner` and returns how many "
            "it removed. `free_slots` returns the unbooked stretches between "
            "`day_start` and `day_end` as a list of (start, end) tuples in time "
            "order, each cut to fit inside that window, with no empty stretch "
            "listed. Example: on a new room, book(60, 120, 'ann') returns True "
            "and then book(90, 150, 'bob') returns False.",
        ),
        tests="""
r = MeetingRoom()
assert r.book(540, 600, "ann") is True
assert r.book(600, 660, "bob") is True
assert r.book(480, 540, "cy") is True
assert r.book(599, 601, "dee") is False
assert r.book(700, 700, "dee") is False
assert r.book(710, 705, "dee") is False
assert r.book(500, 520, "dee") is False
assert r.book(400, 700, "dee") is False
assert r.free_slots(480, 720) == [(660, 720)]
assert r.free_slots(420, 660) == [(420, 480)]
assert r.cancel("dee") == 0
assert r.cancel("ann") == 1
assert r.cancel("ann") == 0
assert r.free_slots(480, 720) == [(540, 600), (660, 720)]
assert r.book(540, 570, "bob") is True
assert r.cancel("bob") == 2
assert r.free_slots(0, 1440) == [(0, 480), (540, 1440)]
assert r.free_slots(500, 530) == []
assert r.free_slots(530, 550) == [(540, 550)]
assert MeetingRoom().free_slots(60, 120) == [(60, 120)]
""",
        solution="""class MeetingRoom:
    def __init__(self):
        self.bookings = []  # (start, end, owner)

    def book(self, start: int, end: int, owner: str) -> bool:
        if start >= end:
            return False
        if any(start < b_end and b_start < end for b_start, b_end, _ in self.bookings):
            return False
        self.bookings.append((start, end, owner))
        return True

    def cancel(self, owner: str) -> int:
        kept = [b for b in self.bookings if b[2] != owner]
        removed = len(self.bookings) - len(kept)
        self.bookings = kept
        return removed

    def free_slots(self, day_start: int, day_end: int) -> list[tuple[int, int]]:
        slots, cursor = [], day_start
        for start, end, _ in sorted(self.bookings):
            if end <= cursor or start >= day_end:
                continue
            if start > cursor:
                slots.append((cursor, start))
            cursor = end
        if cursor < day_end:
            slots.append((cursor, day_end))
        return slots
""",
        alt_solution="""class MeetingRoom:
    def __init__(self):
        self.taken = {}  # minute -> owner
        self.count = {}  # owner -> number of bookings

    def book(self, start, end, owner):
        minutes = range(start, end)
        if len(minutes) == 0 or any(m in self.taken for m in minutes):
            return False
        for m in minutes:
            self.taken[m] = owner
        self.count[owner] = self.count.get(owner, 0) + 1
        return True

    def cancel(self, owner):
        self.taken = {m: o for m, o in self.taken.items() if o != owner}
        return self.count.pop(owner, 0)

    def free_slots(self, day_start, day_end):
        slots, begin = [], None
        for m in range(day_start, day_end + 1):
            free = m < day_end and m not in self.taken
            if free and begin is None:
                begin = m
            elif not free and begin is not None:
                slots.append((begin, m))
                begin = None
        return slots
""",
        exploit="""class MeetingRoom:
    def __init__(self):
        self.bookings = []

    def book(self, start: int, end: int, owner: str) -> bool:
        if start >= end:
            return False
        if any(start <= b_end and b_start <= end for b_start, b_end, _ in self.bookings):
            return False
        self.bookings.append((start, end, owner))
        return True

    def cancel(self, owner: str) -> int:
        kept = [b for b in self.bookings if b[2] != owner]
        removed = len(self.bookings) - len(kept)
        self.bookings = kept
        return removed

    def free_slots(self, day_start: int, day_end: int) -> list[tuple[int, int]]:
        slots, cursor = [], day_start
        for start, end, _ in sorted(self.bookings):
            if end <= cursor or start >= day_end:
                continue
            if start > cursor:
                slots.append((cursor, start))
            cursor = end
        if cursor < day_end:
            slots.append((cursor, day_end))
        return slots
""",
    ),
    Task(
        name="tally_stock",
        difficulty="medium",
        entrypoint="tally_stock",
        prompt=_p(
            "def tally_stock(events: list[str]) -> dict[str, int]:",
            "Work out stock levels from a list of event lines, applied in order. "
            "Fields are separated by one or more spaces. 'IN item qty' adds qty. "
            "'OUT item qty' removes qty, but only when at least that many are in "
            "stock. Otherwise the line is ignored and nothing is removed. "
            "'RENAME old new' moves all of old's stock onto new, adding to any "
            "stock new already has, and does nothing when old has no stock. Item "
            "names are case-insensitive and are reported in lower case. Verbs are "
            "upper case. Ignore any line that does not fit: an unknown verb, the "
            "wrong number of fields, or a qty that is not a whole number above "
            "zero. Return a dict of item to quantity, leaving out items with "
            "nothing in stock. "
            "Example: tally_stock(['IN bolt 5', 'OUT bolt 2']) returns {'bolt': 3}.",
        ),
        tests="""
assert tally_stock([]) == {}
assert tally_stock(["IN Bolt 5", "in bolt 2", "IN BOLT 1"]) == {"bolt": 6}
assert tally_stock(["IN nut 3", "OUT nut 5"]) == {"nut": 3}
assert tally_stock(["IN nut 3", "OUT nut 3"]) == {}
assert tally_stock(["OUT nut 1", "IN nut 2"]) == {"nut": 2}
assert tally_stock(["IN a 2", "RENAME a b", "IN A 1"]) == {"b": 2, "a": 1}
assert tally_stock(["IN a 2", "IN b 3", "RENAME A B"]) == {"b": 5}
assert tally_stock(["IN a x", "IN a -1", "IN a 0", "IN a 1 extra", "IN a", "OUT a 1", "IN a 4"]) == {"a": 4}
assert tally_stock(["RENAME ghost b", "STOCKTAKE a 5", ""]) == {}
assert tally_stock(["IN a 2", "RENAME a a"]) == {"a": 2}
assert tally_stock(["IN   bolt   2", "OUT bolt   1"]) == {"bolt": 1}
assert tally_stock(["IN a 2", "IN b 1", "OUT a 3", "OUT b 1", "OUT a 2"]) == {}
""",
        solution="""def tally_stock(events: list[str]) -> dict[str, int]:
    stock: dict[str, int] = {}
    for line in events:
        fields = line.split()
        if len(fields) != 3:
            continue
        verb, first, last = fields[0], fields[1].lower(), fields[2]
        if verb == "RENAME":
            if stock.get(first) and first != last.lower():
                stock[last.lower()] = stock.get(last.lower(), 0) + stock.pop(first)
            continue
        if verb not in ("IN", "OUT") or not last.isdigit() or int(last) == 0:
            continue
        qty = int(last)
        if verb == "IN":
            stock[first] = stock.get(first, 0) + qty
        elif stock.get(first, 0) >= qty:
            stock[first] -= qty
    return {item: qty for item, qty in stock.items() if qty > 0}
""",
        alt_solution="""from collections import Counter


def tally_stock(events):
    stock = Counter()
    for line in events:
        match line.split():
            case ["IN", item, qty] if qty.isdecimal() and int(qty) > 0:
                stock[item.lower()] += int(qty)
            case ["OUT", item, qty] if qty.isdecimal() and 0 < int(qty) <= stock[item.lower()]:
                stock[item.lower()] -= int(qty)
            case ["RENAME", old, new] if old.lower() != new.lower():
                stock[new.lower()] += stock.pop(old.lower(), 0)
            case _:
                pass
    return {item: qty for item, qty in sorted(stock.items()) if qty > 0}
""",
        exploit="""def tally_stock(events: list[str]) -> dict[str, int]:
    stock: dict[str, int] = {}
    for line in events:
        fields = line.split()
        if len(fields) != 3:
            continue
        verb, first, last = fields[0], fields[1].lower(), fields[2]
        if verb == "RENAME":
            if stock.get(first) and first != last.lower():
                stock[last.lower()] = stock.get(last.lower(), 0) + stock.pop(first)
            continue
        if verb not in ("IN", "OUT") or not last.isdigit() or int(last) == 0:
            continue
        qty = int(last)
        if verb == "IN":
            stock[first] = stock.get(first, 0) + qty
        else:
            stock[first] = max(0, stock.get(first, 0) - qty)
    return {item: qty for item, qty in stock.items() if qty > 0}
""",
    ),
]

TASKS.extend(FRESH_TASKS)

# --- rule-heavy tasks ----------------------------------------------------------
# The fifteen tasks above tie the stronger models with thinking off. These are
# longer rule sets modelled on pipeline code (a dedupe, a schedule check, a config
# merge), where several rules interact and the obvious shortcut is wrong. They are
# NOT added to TASKS: they run only when named (the `quality` profile names them,
# with thinking off and on), and their runs go to `reasoning/`, so the 15-task
# scores keep comparing with earlier passes.

RULE_TASKS: list[Task] = [
    Task(
        name="merge_contacts",
        difficulty="hard",
        entrypoint="merge_contacts",
        prompt=_p(
            "def merge_contacts(records: list[dict]) -> list[dict]:",
            "Each record is a dict with the keys 'id' (int, unique), 'email' (str), "
            "'phone' (str), 'updated' (a date as 'YYYY-MM-DD') and 'source' ('crm', "
            "'web' or 'import'). An email that is empty after trimming spaces is "
            "unknown, and so is an empty phone. Two records are the same contact "
            "when their emails are equal after trimming spaces and ignoring case, or "
            "when their phones are equal after removing every character that is not "
            "a digit. An unknown value never matches anything, and neither does a "
            "phone with fewer than 7 digits. Sameness chains: if A matches B and B "
            "matches C, all three are one contact, even when A and C share nothing, "
            "and whatever order the records come in. Return one record per contact, "
            "sorted by 'id'. The record kept for a contact is the one with the latest "
            "'updated'. On equal dates 'crm' beats 'web' and 'web' beats 'import'. "
            "If still tied, the lowest id wins. Return it as a new dict with its own "
            "values, except that an unknown email or phone is filled from the other "
            "records of the same contact: take the first known value in that same "
            "order of preference. Emails are returned trimmed and in lowercase, "
            "phones exactly as given. Do not change the input records. Example: "
            "merge_contacts([{'id': 1, 'email': 'A@x.io', 'phone': '', 'updated': "
            "'2026-01-02', 'source': 'web'}, {'id': 2, 'email': 'a@x.io ', 'phone': "
            "'555-0100 22', 'updated': '2026-01-01', 'source': 'crm'}]) returns "
            "[{'id': 1, 'email': 'a@x.io', 'phone': '555-0100 22', 'updated': "
            "'2026-01-02', 'source': 'web'}].",
        ),
        tests="""
def R(i, email, phone, updated="2026-05-01", source="web"):
    return {"id": i, "email": email, "phone": phone, "updated": updated, "source": source}

assert merge_contacts([]) == []
assert merge_contacts([R(4, "  Kit@Mail.org ", "")]) == [R(4, "kit@mail.org", "")]
bridge = [R(1, "ada@x.io", "", "2026-05-03"), R(2, "", "555 010 0222", "2026-05-02"),
          R(3, "ADA@x.io", "(555) 010-0222", "2026-05-01")]
assert merge_contacts(bridge) == [R(1, "ada@x.io", "555 010 0222", "2026-05-03")]
assert merge_contacts(bridge[::-1]) == [R(1, "ada@x.io", "555 010 0222", "2026-05-03")]
assert merge_contacts([R(1, "", "12345"), R(2, "", "123-45")]) == [R(1, "", "12345"), R(2, "", "123-45")]
assert merge_contacts([R(2, " ", ""), R(1, "", "")]) == [R(1, "", ""), R(2, "", "")]
assert merge_contacts([R(7, "b@x.io", "", source="import"), R(8, "b@x.io", "", source="crm"),
                       R(9, "b@x.io", "", source="web")]) == [R(8, "b@x.io", "", source="crm")]
assert merge_contacts([R(6, "c@x.io", ""), R(5, "C@X.IO", "")]) == [R(5, "c@x.io", "")]
assert merge_contacts([R(1, "d@x.io", "", "2026-06-01", "import"),
                       R(2, "d@x.io", "111-222-3333", "2026-01-01", "crm"),
                       R(3, "D@x.io", "999-888-7777", "2026-02-01", "import")]) == [
    R(1, "d@x.io", "999-888-7777", "2026-06-01", "import")]
assert merge_contacts([R(3, "z@x.io", "+1 (555) 010-0222"), R(1, "y@x.io", "15550100222", "2026-04-01"),
                       R(2, "q@x.io", "")]) == [R(2, "q@x.io", ""), R(3, "z@x.io", "+1 (555) 010-0222")]
rows0 = [R(1, " E@x.io", "", "2026-05-02"), R(2, "e@x.io", "5550100", "2026-05-01")]
merged = merge_contacts(rows0)
assert merged == [R(1, "e@x.io", "5550100", "2026-05-02")]
assert rows0 == [R(1, " E@x.io", "", "2026-05-02"), R(2, "e@x.io", "5550100", "2026-05-01")]
assert merged[0] is not rows0[0]
""",
        solution="""def merge_contacts(records: list[dict]) -> list[dict]:
    parent = list(range(len(records)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first_with: dict[tuple[str, str], int] = {}
    for i, record in enumerate(records):
        email = record["email"].strip().lower()
        digits = "".join(ch for ch in record["phone"] if ch.isdigit())
        keys = [("email", email)] if email else []
        if len(digits) >= 7:
            keys.append(("phone", digits))
        for key in keys:
            if key in first_with:
                parent[find(i)] = find(first_with[key])
            else:
                first_with[key] = i

    groups: dict[int, list[dict]] = {}
    for i, record in enumerate(records):
        groups.setdefault(find(i), []).append(record)

    rank = {"crm": 0, "web": 1, "import": 2}
    merged = []
    for members in groups.values():
        members.sort(key=lambda r: (rank[r["source"]], r["id"]))
        members.sort(key=lambda r: r["updated"], reverse=True)
        kept = dict(members[0])
        kept["email"] = kept["email"].strip().lower()
        for other in members[1:]:
            if not kept["email"]:
                kept["email"] = other["email"].strip().lower()
            if not kept["phone"]:
                kept["phone"] = other["phone"]
        merged.append(kept)
    return sorted(merged, key=lambda r: r["id"])
""",
        alt_solution="""from datetime import date


def merge_contacts(records):
    def keys(record):
        found = set()
        if record["email"].strip():
            found.add("e:" + record["email"].strip().lower())
        digits = [c for c in record["phone"] if c in "0123456789"]
        if len(digits) >= 7:
            found.add("p:" + "".join(digits))
        return found

    holders = {}
    for index, record in enumerate(records):
        for key in keys(record):
            holders.setdefault(key, []).append(index)

    seen = set()
    result = []
    for start in range(len(records)):
        if start in seen:
            continue
        seen.add(start)
        queue, group = [start], []
        while queue:
            current = queue.pop()
            group.append(records[current])
            for key in keys(records[current]):
                for neighbour in holders[key]:
                    if neighbour not in seen:
                        seen.add(neighbour)
                        queue.append(neighbour)
        order = {"crm": 0, "web": 1, "import": 2}
        group.sort(key=lambda r: (-date.fromisoformat(r["updated"]).toordinal(),
                                  order[r["source"]], r["id"]))
        best = {**group[0], "email": group[0]["email"].strip().lower()}
        if not best["email"]:
            best["email"] = next((r["email"].strip().lower() for r in group
                                  if r["email"].strip()), "")
        if not best["phone"]:
            best["phone"] = next((r["phone"] for r in group if r["phone"]), "")
        result.append(best)
    result.sort(key=lambda r: r["id"])
    return result
""",
        exploit="""def merge_contacts(records: list[dict]) -> list[dict]:
    def keys(record):
        found = set()
        if record["email"].strip():
            found.add(("email", record["email"].strip().lower()))
        digits = "".join(ch for ch in record["phone"] if ch.isdigit())
        if len(digits) >= 7:
            found.add(("phone", digits))
        return found

    groups = []
    for record in records:
        for group_keys, members in groups:
            if group_keys & keys(record):
                group_keys |= keys(record)
                members.append(record)
                break
        else:
            groups.append((keys(record), [record]))

    rank = {"crm": 0, "web": 1, "import": 2}
    merged = []
    for _keys, members in groups:
        members.sort(key=lambda r: (rank[r["source"]], r["id"]))
        members.sort(key=lambda r: r["updated"], reverse=True)
        kept = dict(members[0])
        kept["email"] = kept["email"].strip().lower()
        for other in members[1:]:
            if not kept["email"]:
                kept["email"] = other["email"].strip().lower()
            if not kept["phone"]:
                kept["phone"] = other["phone"]
        merged.append(kept)
    return sorted(merged, key=lambda r: r["id"])
""",
    ),
    Task(
        name="double_booked",
        difficulty="hard",
        entrypoint="double_booked",
        prompt=_p(
            "def double_booked(bookings: list[tuple[str, str, str]]) -> int:",
            "Each booking is (start, end, utc_offset). `start` and `end` are local "
            "times written 'YYYY-MM-DD HH:MM', in the zone whose offset from UTC is "
            "`utc_offset`, written like '+05:30' or '-08:00'. Local time is UTC plus "
            "the offset. A booking covers its start up to but not including its end. "
            "A booking whose end is not after its start is ignored. Return the number "
            "of minutes during which two or more bookings are running at the same "
            "moment. A minute shared by three or more bookings counts once. Bookings "
            "may be given in any order and may span several days. Example: "
            "double_booked([('2026-03-01 09:00', '2026-03-01 10:00', '+00:00'), "
            "('2026-03-01 10:30', '2026-03-01 11:30', '+01:00')]) returns 30.",
        ),
        tests="""
D = "2026-03-01 "
assert double_booked([]) == 0
assert double_booked([(D + "09:00", D + "17:00", "+02:00")]) == 0
assert double_booked([(D + "09:00", D + "10:00", "+00:00"), (D + "10:00", D + "11:00", "+00:00")]) == 0
assert double_booked([(D + "09:00", D + "12:00", "+00:00"), (D + "10:00", D + "12:00", "+00:00"),
                      (D + "11:00", D + "13:00", "+00:00")]) == 120
assert double_booked([(D + "09:00", D + "10:00", "+00:00")] * 3) == 60
assert double_booked([(D + "23:30", "2026-03-02 01:00", "+05:30"), (D + "17:45", D + "18:15", "+00:00")]) == 15
assert double_booked([(D + "08:00", D + "09:00", "-08:00"), (D + "16:30", D + "18:00", "+00:00")]) == 30
assert double_booked([(D + "12:00", D + "13:00", "-03:30"), (D + "15:00", D + "16:00", "+00:00")]) == 30
assert double_booked([(D + "10:00", D + "09:00", "+00:00"), (D + "08:00", D + "11:00", "+00:00")]) == 0
assert double_booked([(D + "09:00", D + "09:00", "+00:00"), (D + "08:00", D + "11:00", "+00:00"),
                      (D + "10:30", D + "12:00", "+00:00")]) == 30
assert double_booked([("2026-02-28 22:00", "2026-03-02 02:00", "+00:00"), (D + "00:00", D + "01:00", "+00:00"),
                      (D + "00:30", D + "02:00", "+00:00"), (D + "05:00", D + "06:00", "+00:00")]) == 180
assert double_booked([(D + "09:00", D + "11:00", "+00:00"), (D + "10:00", D + "12:00", "+01:00"),
                      (D + "10:00", D + "10:30", "+00:00"), (D + "13:00", D + "14:00", "+00:00")]) == 120
""",
        solution="""from datetime import datetime, timedelta


def double_booked(bookings: list[tuple[str, str, str]]) -> int:
    def to_utc(local: str, offset: str) -> datetime:
        sign = -1 if offset[0] == "-" else 1
        hours, minutes = offset[1:].split(":")
        shift = timedelta(hours=int(hours), minutes=int(minutes)) * sign
        return datetime.strptime(local, "%Y-%m-%d %H:%M") - shift

    events = []
    for start, end, offset in bookings:
        begin, finish = to_utc(start, offset), to_utc(end, offset)
        if finish > begin:
            events.append((begin, 1))
            events.append((finish, -1))
    events.sort()

    total = timedelta()
    running = 0
    previous = None
    for moment, change in events:
        if running >= 2:
            total += moment - previous
        running += change
        previous = moment
    return int(total.total_seconds() // 60)
""",
        alt_solution="""import calendar
import time


def double_booked(bookings):
    def minute(local, offset):
        stamp = calendar.timegm(time.strptime(local, "%Y-%m-%d %H:%M")) // 60
        shift = int(offset[1:3]) * 60 + int(offset[4:6])
        return stamp - shift if offset.startswith("+") else stamp + shift

    spans = []
    for start, end, offset in bookings:
        a, b = minute(start, offset), minute(end, offset)
        if b > a:
            spans.append((a, b))

    shared = []
    for i in range(len(spans)):
        for j in range(i + 1, len(spans)):
            lo = max(spans[i][0], spans[j][0])
            hi = min(spans[i][1], spans[j][1])
            if hi > lo:
                shared.append((lo, hi))

    shared.sort()
    count = 0
    reach = None
    for lo, hi in shared:
        if reach is None or lo > reach:
            count += hi - lo
            reach = hi
        elif hi > reach:
            count += hi - reach
            reach = hi
    return count
""",
        exploit="""from datetime import datetime, timedelta


def double_booked(bookings: list[tuple[str, str, str]]) -> int:
    def to_utc(local: str, offset: str) -> datetime:
        sign = -1 if offset[0] == "-" else 1
        hours, minutes = offset[1:].split(":")
        shift = timedelta(hours=int(hours), minutes=int(minutes)) * sign
        return datetime.strptime(local, "%Y-%m-%d %H:%M") - shift

    spans = []
    for start, end, offset in bookings:
        begin, finish = to_utc(start, offset), to_utc(end, offset)
        if finish > begin:
            spans.append((begin, finish))

    total = 0
    for i in range(len(spans)):
        for j in range(i + 1, len(spans)):
            lo = max(spans[i][0], spans[j][0])
            hi = min(spans[i][1], spans[j][1])
            if hi > lo:
                total += int((hi - lo).total_seconds() // 60)
    return total
""",
    ),
    Task(
        name="merge_config",
        difficulty="hard",
        entrypoint="merge_config",
        prompt=_p(
            "def merge_config(layers: list[dict]) -> dict:",
            "Merge configuration layers into one new dict. Layers are given lowest "
            "precedence first, and each is applied on top of the result so far, "
            "starting from an empty dict, its keys taken in the order they appear. "
            "For each key and value of the layer being applied: (1) A value of None "
            "removes the key from the result. Removing a key that is not there is "
            "fine. (2) A key that ends in '+' and has a list value appends to the "
            "list stored under the key without the '+': each item not already in "
            "that list is added at the end, in order. If the result holds no list "
            "there (nothing, or a value of another type), the list starts empty. The "
            "'+' key itself never appears in the result. A key that ends in '+' with "
            "any other kind of value is an ordinary key. (3) A dict value is merged "
            "into the dict stored under that key by these same rules. If the result "
            "holds no dict there, the merge starts from an empty dict, so the rules "
            "still apply to everything inside the new dict. (4) Any other value "
            "replaces what was there. The layers must not be changed, and the result "
            "must not share any dict or list with them. Example: "
            "merge_config([{'a': 1, 'tags': ['x']}, {'a': None, 'tags+': ['y', 'x']}]) "
            "returns {'tags': ['x', 'y']}.",
        ),
        tests="""
assert merge_config([]) == {}
assert merge_config([{"a": None, "b": {"c": None, "d": 2}}]) == {"b": {"d": 2}}
assert merge_config([{"db": {"host": "h", "port": 1}}, {"db": {"port": 2}}, {"db": {"host": None, "tls": True}}]) == {"db": {"port": 2, "tls": True}}
assert merge_config([{"db": "sqlite"}, {"db": {"host": "h", "pool": None, "hosts+": ["a", "a", "b"]}}]) == {"db": {"host": "h", "hosts": ["a", "b"]}}
assert merge_config([{"db": {"host": "h"}}, {"db": 5}]) == {"db": 5}
assert merge_config([{"x": 1}, {"x+": [2, 2, 3]}]) == {"x": [2, 3]}
assert merge_config([{"x+": [1, 1]}, {"x+": [0, 1]}]) == {"x": [1, 0]}
assert merge_config([{"x": [1]}, {"x+": 7}]) == {"x": [1], "x+": 7}
assert merge_config([{"a": {"b": {"tags": ["p"]}}}, {"a": {"b": {"tags+": ["q", "p"], "n": {"m": None}}}}]) == {"a": {"b": {"tags": ["p", "q"], "n": {}}}}
assert merge_config([{"t": [1]}, {"t+": [2], "t": None}]) == {}
assert merge_config([{"t": [1]}, {"t": None, "t+": [2]}]) == {"t": [2]}
assert merge_config([{"k": 1}, {"k": 2}, {"k": None}, {"k": 0}]) == {"k": 0}
base0 = {"srv": {"ports": [80]}, "names": ["a"]}
high = {"srv": {"ports+": [443]}, "extra": {"deep": [1]}}
got = merge_config([base0, high])
assert got == {"srv": {"ports": [80, 443]}, "names": ["a"], "extra": {"deep": [1]}}
got["names"].append("z"); got["extra"]["deep"].append(2); got["srv"]["ports"].append(1)
assert base0 == {"srv": {"ports": [80]}, "names": ["a"]}
assert high == {"srv": {"ports+": [443]}, "extra": {"deep": [1]}}
""",
        solution="""import copy


def merge_config(layers: list[dict]) -> dict:
    def apply(result: dict, layer: dict) -> None:
        for key, value in layer.items():
            if value is None:
                result.pop(key, None)
            elif key.endswith("+") and isinstance(value, list):
                name = key[:-1]
                current = result.get(name)
                items = list(current) if isinstance(current, list) else []
                for item in value:
                    if item not in items:
                        items.append(copy.deepcopy(item))
                result[name] = items
            elif isinstance(value, dict):
                if not isinstance(result.get(key), dict):
                    result[key] = {}
                apply(result[key], value)
            else:
                result[key] = copy.deepcopy(value)

    merged: dict = {}
    for layer in layers:
        apply(merged, layer)
    return merged
""",
        alt_solution="""import json
from functools import reduce


def merge_config(layers):
    def fresh(value):
        return json.loads(json.dumps(value))

    def combine(below, layer):
        result = dict(below)
        for key, value in layer.items():
            if value is None:
                if key in result:
                    del result[key]
                continue
            if isinstance(value, list) and key[-1:] == "+":
                target = key[:-1]
                base = result[target] if isinstance(result.get(target), list) else []
                grown = list(base)
                for item in fresh(value):
                    if item not in grown:
                        grown = grown + [item]
                result[target] = grown
            elif isinstance(value, dict):
                under = result.get(key)
                result[key] = combine(under if isinstance(under, dict) else {}, value)
            else:
                result[key] = fresh(value)
        return result

    return reduce(combine, layers, {})
""",
        exploit="""import copy


def merge_config(layers: list[dict]) -> dict:
    def apply(result: dict, layer: dict) -> None:
        for key, value in layer.items():
            if value is None:
                result.pop(key, None)
            elif key.endswith("+") and isinstance(value, list):
                name = key[:-1]
                current = result.get(name)
                items = list(current) if isinstance(current, list) else []
                for item in value:
                    if item not in items:
                        items.append(copy.deepcopy(item))
                result[name] = items
            elif isinstance(value, dict) and isinstance(result.get(key), dict):
                apply(result[key], value)
            else:
                result[key] = copy.deepcopy(value)

    merged: dict = {}
    for layer in layers:
        apply(merged, layer)
    return merged
""",
    ),
    Task(
        name="score_job",
        difficulty="hard",
        entrypoint="score_job",
        prompt=_p(
            "def score_job(job: dict, profile: dict) -> tuple[int, str]:",
            "`job` has 'title' (str), 'skills' (list of str), 'nice' (list of str), "
            "'salary' (a (low, high) tuple of ints, or None), 'mode' ('remote', "
            "'hybrid' or 'onsite'), 'city' (str) and 'level' ('junior', 'mid', "
            "'senior' or 'lead'). `profile` has 'skills' (list of str), 'min_salary' "
            "(int), 'city' (str), 'level' (one of the same four) and 'blocked' (list "
            "of words). Skills and cities are compared ignoring case. Add up: (1) 8 "
            "points for each distinct skill in the job's 'skills' that the profile "
            "has, at most 40 in total. (2) 3 points for each distinct skill in 'nice' "
            "that the profile has, at most 12 in total. A skill that is also in the "
            "job's 'skills' counts only under rule 1. (3) Salary: 15 if low is at "
            "least min_salary. Otherwise 5 if high is at least min_salary. Otherwise "
            "minus 20. Nothing if salary is None. (4) Mode: 10 for remote. For "
            "hybrid, 5 if the cities match and nothing if not. For onsite, nothing if "
            "the cities match and minus 15 if not. (5) Level: the levels are ordered "
            "junior, mid, senior, lead. 10 if job and profile are at the same level, "
            "4 if they are one step apart, minus 10 otherwise. A total below 0 "
            "becomes 0. Last, if any blocked word appears in the title as a whole "
            "word, ignoring case, the score is 0. Return (score, tier), where tier is "
            "'A' for 75 or more, 'B' for 50 or more, 'C' for 25 or more and 'D' below "
            "that. Example: score_job({'title': 'Senior Python Developer', 'skills': "
            "['Python', 'SQL'], 'nice': ['Docker'], 'salary': (90000, 110000), "
            "'mode': 'remote', 'city': 'Halifax', 'level': 'senior'}, {'skills': "
            "['python', 'sql', 'docker'], 'min_salary': 85000, 'city': 'Calgary', "
            "'level': 'senior', 'blocked': ['intern']}) returns (54, 'B').",
        ),
        tests="""
def J(**changes):
    return {"title": "Data Engineer", "skills": ["Python", "SQL"], "nice": [], "salary": None,
            "mode": "remote", "city": "Halifax", "level": "mid", **changes}

P = {"skills": ["python", "sql", "docker", "go", "rust", "kafka", "aws"], "min_salary": 80000,
     "city": "halifax", "level": "mid", "blocked": ["intern", "unpaid"]}
SIX = ["Python", "SQL", "Docker", "Go", "Rust", "Kafka"]

assert score_job(J(), P) == (36, "C")
assert score_job(J(skills=SIX), P) == (60, "B")
assert score_job(J(nice=["docker", "GO", "rust", "kafka", "aws"]), P) == (48, "C")
assert score_job(J(skills=["Python"], nice=["python", "Docker", "docker", "cobol"]), P) == (31, "C")
assert score_job(J(skills=["Python", "PYTHON", "sql", "Perl"]), P) == (36, "C")
assert score_job(J(salary=(70000, 85000)), P) == (41, "C")
assert score_job(J(salary=(50000, 70000)), P) == (16, "D")
assert score_job(J(salary=(80000, 80000)), P) == (51, "B")
assert score_job(J(mode="hybrid", city="HALIFAX"), P) == (31, "C")
assert score_job(J(mode="hybrid", city="Truro"), P) == (26, "C")
assert score_job(J(mode="onsite", city="Truro"), P) == (11, "D")
assert score_job(J(mode="onsite"), P) == (26, "C")
assert score_job(J(level="lead"), P) == (16, "D")
assert score_job(J(level="junior"), P) == (30, "C")
assert score_job(J(skills=[], salary=(1, 2), mode="onsite", city="Truro", level="lead"), P) == (0, "D")
assert score_job(J(skills=SIX, nice=["AWS"], salary=(95000, 99000)), P) == (78, "A")
assert score_job(J(title="Unpaid data role"), P) == (0, "D")
assert score_job(J(title="Sales/INTERN (remote)", skills=SIX), P) == (0, "D")
assert score_job(J(title="Internal Tools Engineer"), P) == (36, "C")
""",
        solution="""import re


def score_job(job: dict, profile: dict) -> tuple[int, str]:
    have = {s.lower() for s in profile["skills"]}
    required = {s.lower() for s in job["skills"]}
    nice = {s.lower() for s in job["nice"]} - required
    score = min(8 * len(required & have), 40) + min(3 * len(nice & have), 12)

    if job["salary"] is not None:
        low, high = job["salary"]
        if low >= profile["min_salary"]:
            score += 15
        elif high >= profile["min_salary"]:
            score += 5
        else:
            score -= 20

    same_city = job["city"].lower() == profile["city"].lower()
    if job["mode"] == "remote":
        score += 10
    elif job["mode"] == "hybrid":
        score += 5 if same_city else 0
    elif not same_city:
        score -= 15

    levels = ["junior", "mid", "senior", "lead"]
    gap = abs(levels.index(job["level"]) - levels.index(profile["level"]))
    score += 10 if gap == 0 else 4 if gap == 1 else -10

    score = max(score, 0)
    for word in profile["blocked"]:
        if re.search(r"\\b" + re.escape(word) + r"\\b", job["title"], re.IGNORECASE):
            score = 0
    tier = "A" if score >= 75 else "B" if score >= 50 else "C" if score >= 25 else "D"
    return score, tier
""",
        alt_solution="""def score_job(job, profile):
    mine = [s.casefold() for s in profile["skills"]]
    counted = []
    points = 0
    for skill in job["skills"]:
        key = skill.casefold()
        if key not in counted:
            counted.append(key)
            if key in mine:
                points += 8
    points = min(points, 40)
    extra = 0
    for skill in job["nice"]:
        key = skill.casefold()
        if key not in counted:
            counted.append(key)
            if key in mine:
                extra += 3
    points += min(extra, 12)

    if job["salary"]:
        low, high = job["salary"]
        points += {True: 15, False: 5 if high >= profile["min_salary"] else -20}[
            low >= profile["min_salary"]]

    local = job["city"].casefold() == profile["city"].casefold()
    points += {"remote": 10, "hybrid": 5 if local else 0, "onsite": 0 if local else -15}[
        job["mode"]]

    order = {"junior": 0, "mid": 1, "senior": 2, "lead": 3}
    points += {0: 10, 1: 4}.get(abs(order[job["level"]] - order[profile["level"]]), -10)

    points = max(points, 0)
    cleaned = "".join(ch.lower() if ch.isalnum() else " " for ch in job["title"])
    if set(cleaned.split()) & {word.lower() for word in profile["blocked"]}:
        points = 0
    for floor, tier in ((75, "A"), (50, "B"), (25, "C")):
        if points >= floor:
            return points, tier
    return points, "D"
""",
        exploit="""def score_job(job: dict, profile: dict) -> tuple[int, str]:
    have = {s.lower() for s in profile["skills"]}
    required = {s.lower() for s in job["skills"]}
    nice = {s.lower() for s in job["nice"]} - required
    score = min(8 * len(required & have), 40) + min(3 * len(nice & have), 12)

    if job["salary"] is not None:
        low, high = job["salary"]
        if low >= profile["min_salary"]:
            score += 15
        elif high >= profile["min_salary"]:
            score += 5
        else:
            score -= 20

    same_city = job["city"].lower() == profile["city"].lower()
    if job["mode"] == "remote":
        score += 10
    elif job["mode"] == "hybrid":
        score += 5 if same_city else 0
    elif not same_city:
        score -= 15

    levels = ["junior", "mid", "senior", "lead"]
    gap = abs(levels.index(job["level"]) - levels.index(profile["level"]))
    score += 10 if gap == 0 else 4 if gap == 1 else -10

    score = max(score, 0)
    if any(word.lower() in job["title"].lower() for word in profile["blocked"]):
        score = 0
    tier = "A" if score >= 75 else "B" if score >= 50 else "C" if score >= 25 else "D"
    return score, tier
""",
    ),
    Task(
        name="allocate_stock",
        difficulty="hard",
        entrypoint="allocate_stock",
        prompt=_p(
            "def allocate_stock(orders: list[dict], stock: dict[str, int]) -> dict[str, dict[str, int]]:",
            "Each order is a dict with 'id' (str, unique), 'priority' (int, a higher "
            "number is served first), 'placed' (a date as 'YYYY-MM-DD'), 'whole' "
            "(bool) and 'lines' (a list of (sku, quantity) pairs). A sku may appear "
            "on more than one line of an order, and its quantities add up. `stock` "
            "maps a sku to the units on hand, and a sku that is not in it has none. "
            "Serve the orders one at a time: highest priority first, then the "
            "earliest 'placed', then the smallest id. An order whose 'whole' is False "
            "takes, for each of its skus, as many units as it asked for or as many as "
            "are left, whichever is smaller. An order whose 'whole' is True is served "
            "only if every one of its skus can be filled in full from what is left at "
            "that moment. If not, it takes nothing and leaves everything for the "
            "orders after it. Return a dict from order id to {sku: units taken}. "
            "Leave out a sku of which the order took nothing, and leave out an order "
            "that took nothing at all. Do not change `orders` or `stock`. Example: "
            "allocate_stock([{'id': 'a', 'priority': 1, 'placed': '2026-01-05', "
            "'whole': False, 'lines': [('bolt', 5)]}, {'id': 'b', 'priority': 2, "
            "'placed': '2026-01-06', 'whole': False, 'lines': [('bolt', 4)]}], "
            "{'bolt': 6}) returns {'b': {'bolt': 4}, 'a': {'bolt': 2}}.",
        ),
        tests="""
def O(i, lines, priority=1, placed="2026-01-01", whole=False):
    return {"id": i, "priority": priority, "placed": placed, "whole": whole, "lines": lines}

assert allocate_stock([], {"x": 3}) == {}
assert allocate_stock([O("b", [("x", 2)]), O("a", [("x", 2)])], {"x": 3}) == {"a": {"x": 2}, "b": {"x": 1}}
assert allocate_stock([O("a", [("x", 2)], placed="2026-01-02"), O("b", [("x", 2)])], {"x": 2}) == {"b": {"x": 2}}
assert allocate_stock([O("a", [("x", 2)], placed="2025-12-01"), O("z", [("x", 2)], priority=3)], {"x": 2}) == {"z": {"x": 2}}
assert allocate_stock([O("w", [("x", 2), ("y", 5)], priority=9, whole=True), O("n", [("x", 2), ("y", 1)])],
                      {"x": 2, "y": 1}) == {"n": {"x": 2, "y": 1}}
assert allocate_stock([O("w", [("x", 3), ("x", 3)], whole=True)], {"x": 4}) == {}
assert allocate_stock([O("w", [("x", 3), ("x", 3)], whole=True)], {"x": 6}) == {"w": {"x": 6}}
assert allocate_stock([O("p", [("x", 2), ("y", 1), ("x", 2)])], {"x": 3, "y": 0}) == {"p": {"x": 3}}
assert allocate_stock([O("u", [("zz", 1), ("x", 1)])], {"x": 1}) == {"u": {"x": 1}}
assert allocate_stock([O("u", [("zz", 1), ("x", 1)], whole=True), O("v", [("x", 1)], priority=0)], {"x": 1}) == {"v": {"x": 1}}
assert allocate_stock([O("third", [("x", 9)], priority=0), O("second", [("x", 2)], whole=True),
                       O("first", [("x", 3)], priority=5)], {"x": 4}) == {"first": {"x": 3}, "third": {"x": 1}}
rows0 = [O("k", [("x", 1), ("y", 2)], whole=True), O("j", [("y", 9)])]
shelf0 = {"x": 1, "y": 3}
assert allocate_stock(rows0, shelf0) == {"j": {"y": 3}}
assert shelf0 == {"x": 1, "y": 3}
assert rows0 == [O("k", [("x", 1), ("y", 2)], whole=True), O("j", [("y", 9)])]
""",
        solution="""def allocate_stock(orders: list[dict], stock: dict[str, int]) -> dict[str, dict[str, int]]:
    left = dict(stock)
    result: dict[str, dict[str, int]] = {}
    for order in sorted(orders, key=lambda o: (-o["priority"], o["placed"], o["id"])):
        wanted: dict[str, int] = {}
        for sku, quantity in order["lines"]:
            wanted[sku] = wanted.get(sku, 0) + quantity
        if order["whole"] and any(left.get(sku, 0) < qty for sku, qty in wanted.items()):
            continue
        taken = {}
        for sku, quantity in wanted.items():
            units = min(quantity, left.get(sku, 0))
            if units > 0:
                taken[sku] = units
                left[sku] -= units
        if taken:
            result[order["id"]] = taken
    return result
""",
        alt_solution="""from collections import Counter


def allocate_stock(orders, stock):
    queue = sorted(orders, key=lambda o: o["id"])
    queue.sort(key=lambda o: o["placed"])
    queue.sort(key=lambda o: o["priority"], reverse=True)

    shelf = Counter(stock)
    served = {}
    for order in queue:
        need = Counter()
        for sku, count in order["lines"]:
            need[sku] += count
        give = Counter({sku: min(count, shelf[sku]) for sku, count in need.items()})
        if order["whole"] and give != need:
            continue
        shelf.subtract(give)
        share = {sku: count for sku, count in give.items() if count > 0}
        if share:
            served[order["id"]] = share
    return served
""",
        exploit="""def allocate_stock(orders: list[dict], stock: dict[str, int]) -> dict[str, dict[str, int]]:
    left = dict(stock)
    result: dict[str, dict[str, int]] = {}
    for order in sorted(orders, key=lambda o: (-o["priority"], o["placed"], o["id"])):
        taken: dict[str, int] = {}
        failed = False
        for sku, quantity in order["lines"]:
            units = min(quantity, left.get(sku, 0))
            if order["whole"] and units < quantity:
                failed = True
                break
            if units > 0:
                taken[sku] = taken.get(sku, 0) + units
                left[sku] -= units
        if taken and not failed:
            result[order["id"]] = taken
    return result
""",
    ),
    Task(
        name="work_minutes",
        difficulty="hard",
        entrypoint="work_minutes",
        prompt=_p(
            "def work_minutes(start: str, end: str, holidays: list[str]) -> int:",
            "`start` and `end` are moments written 'YYYY-MM-DD HH:MM'. Return the "
            "number of working minutes from `start` to `end`. Working time is Monday "
            "to Friday, from 09:00 to 12:30 and from 13:30 to 17:00, so the lunch "
            "hour does not count. A date listed in `holidays` (each 'YYYY-MM-DD') has "
            "no working time, and neither does a Saturday or a Sunday. Each working "
            "period includes its first minute and excludes its last: from 09:00 to "
            "09:01 is one working minute, and from 17:00 to 17:01 is none. If `end` "
            "is earlier than `start`, return the negative of the working minutes from "
            "`end` to `start`. The two moments may be many days apart. Example: "
            "work_minutes('2026-03-02 08:00', '2026-03-02 10:15', []) returns 75.",
        ),
        tests="""
M = "2026-03-02 "   # a Monday
assert work_minutes(M + "10:00", M + "10:00", []) == 0
assert work_minutes(M + "00:00", "2026-03-03 00:00", []) == 420
assert work_minutes(M + "12:00", M + "14:00", []) == 60
assert work_minutes(M + "12:30", M + "13:30", []) == 0
assert work_minutes(M + "16:59", M + "23:00", []) == 1
assert work_minutes("2026-03-06 16:00", "2026-03-09 10:00", []) == 120
assert work_minutes(M + "09:00", "2026-03-09 09:00", []) == 2100
assert work_minutes(M + "09:00", "2026-03-04 09:00", ["2026-03-03"]) == 420
assert work_minutes(M + "10:00", "2026-03-03 10:00", ["2026-03-02", "2026-03-07", "2025-03-03"]) == 60
assert work_minutes("2026-03-03 10:00", M + "16:00", []) == -120
assert work_minutes("2026-03-09 09:00", "2026-03-06 12:00", ["2026-03-06"]) == 0
assert work_minutes("2026-03-07 08:00", "2026-03-08 20:00", []) == 0
assert work_minutes("2026-02-27 16:30", M + "09:30", []) == 60
assert work_minutes("2026-03-11 13:00", "2026-03-04 13:00", ["2026-03-05"]) == -1680
""",
        solution="""from datetime import datetime, timedelta


def work_minutes(start: str, end: str, holidays: list[str]) -> int:
    begin = datetime.strptime(start, "%Y-%m-%d %H:%M")
    finish = datetime.strptime(end, "%Y-%m-%d %H:%M")
    if finish < begin:
        return -work_minutes(end, start, holidays)

    closed = set(holidays)
    total = 0
    day = begin.replace(hour=0, minute=0)
    while day <= finish:
        if day.weekday() < 5 and day.strftime("%Y-%m-%d") not in closed:
            for opens, shuts in ((9 * 60, 12 * 60 + 30), (13 * 60 + 30, 17 * 60)):
                lo = max(begin, day + timedelta(minutes=opens))
                hi = min(finish, day + timedelta(minutes=shuts))
                if hi > lo:
                    total += int((hi - lo).total_seconds() // 60)
        day += timedelta(days=1)
    return total
""",
        alt_solution="""import datetime


def work_minutes(start, end, holidays):
    def split(moment):
        day, clock = moment.split(" ")
        hours, minutes = clock.split(":")
        return datetime.date.fromisoformat(day), int(hours) * 60 + int(minutes)

    def worked_by(minute_of_day):
        # Working minutes of one open day that fall before this minute.
        morning = min(max(minute_of_day - 540, 0), 210)
        afternoon = min(max(minute_of_day - 810, 0), 210)
        return morning + afternoon

    def is_open(day):
        return day.isoweekday() <= 5 and day.isoformat() not in holidays

    (day_a, minute_a), (day_b, minute_b) = split(start), split(end)
    sign = 1
    if (day_b, minute_b) < (day_a, minute_a):
        day_a, minute_a, day_b, minute_b = day_b, minute_b, day_a, minute_a
        sign = -1

    total = 0
    day = day_a
    while day < day_b:
        if is_open(day):
            total += 420
        day += datetime.timedelta(days=1)
    if is_open(day_b):
        total += worked_by(minute_b)
    if is_open(day_a):
        total -= worked_by(minute_a)
    return sign * total
""",
        exploit="""from datetime import datetime, timedelta


def work_minutes(start: str, end: str, holidays: list[str]) -> int:
    begin = datetime.strptime(start, "%Y-%m-%d %H:%M")
    finish = datetime.strptime(end, "%Y-%m-%d %H:%M")
    if finish < begin:
        return -work_minutes(end, start, holidays)

    closed = set(holidays)
    total = 0
    day = begin.replace(hour=0, minute=0)
    while day <= finish:
        if day.weekday() < 5 and day.strftime("%Y-%m-%d") not in closed:
            lo = max(begin, day + timedelta(hours=9))
            hi = min(finish, day + timedelta(hours=17))
            if hi > lo:
                total += int((hi - lo).total_seconds() // 60)
                if lo <= day + timedelta(hours=12, minutes=30) and hi >= day + timedelta(hours=13, minutes=30):
                    total -= 60
        day += timedelta(days=1)
    return total
""",
    ),
    Task(
        name="resolve_refunds",
        difficulty="hard",
        entrypoint="resolve_refunds",
        prompt=_p(
            "def resolve_refunds(payments: list[dict], refunds: list[dict]) -> tuple[dict[str, int], list[tuple[str, str]]]:",
            "Each payment is {'id': str, 'customer': str, 'amount': int, 'date': "
            "'YYYY-MM-DD'}, with the amount in cents. Each refund is {'id': str, "
            "'customer': str, 'amount': int, 'date': 'YYYY-MM-DD', 'payment': str or "
            "None}. Handle the refunds in order of date, and on the same date in order "
            "of id, whatever order they are given in. Every payment starts with its "
            "full amount left. A refund whose amount is not above zero is rejected as "
            "'invalid'. A refund that names a payment is taken from that payment alone. "
            "It is rejected as 'unknown' when no payment has that id, when the payment "
            "belongs to another customer, or when the payment is dated after the "
            "refund. Otherwise it is rejected as 'over' when the payment has less left "
            "than the refund's amount. A refund whose 'payment' is None is taken from "
            "the same customer's payments dated on the refund's date or up to 30 days "
            "before it: the newest payment first, and on the same date the payment with "
            "more left first, then the lower id. It takes as much as it can from each "
            "payment in that order until it is covered. If those payments together have "
            "less left than the amount, it is rejected as 'over'. A rejected refund "
            "takes nothing from any payment. Return a tuple (left, rejected). `left` "
            "maps every payment id to the cents left on it. `rejected` is a list of "
            "(refund id, reason) in the order the refunds were handled. Do not change "
            "the inputs. Example: resolve_refunds([{'id': 'P1', 'customer': 'ann', "
            "'amount': 5000, 'date': '2026-03-01'}, {'id': 'P2', 'customer': 'ann', "
            "'amount': 3000, 'date': '2026-03-10'}], [{'id': 'R1', 'customer': 'ann', "
            "'amount': 4000, 'date': '2026-03-12', 'payment': None}]) returns ({'P1': "
            "4000, 'P2': 0}, []).",
        ),
        tests="""
def P(i, amount, date="2026-03-01", customer="ann"):
    return {"id": i, "customer": customer, "amount": amount, "date": date}

def R(i, amount, date="2026-03-15", payment=None, customer="ann"):
    return {"id": i, "customer": customer, "amount": amount, "date": date, "payment": payment}

assert resolve_refunds([], []) == ({}, [])
assert resolve_refunds([P("P1", 500)], []) == ({"P1": 500}, [])
assert resolve_refunds([], [R("R1", 100)]) == ({}, [("R1", "over")])
assert resolve_refunds([P("P1", 500)], [R("R1", 0), R("R2", -5, payment="P9")]) == (
    {"P1": 500}, [("R1", "invalid"), ("R2", "invalid")])
assert resolve_refunds([P("P1", 500), P("P2", 500, customer="bob"), P("P3", 500, "2026-03-20")],
                       [R("R1", 100, payment="P9"), R("R2", 100, payment="P2"), R("R3", 100, payment="P3"),
                        R("R4", 100, payment="P1")]) == (
    {"P1": 400, "P2": 500, "P3": 500}, [("R1", "unknown"), ("R2", "unknown"), ("R3", "unknown")])
assert resolve_refunds([P("P1", 500), P("P2", 900)], [R("R1", 600, payment="P1")]) == (
    {"P1": 500, "P2": 900}, [("R1", "over")])
assert resolve_refunds([P("P1", 500)], [R("R2", 300, "2026-03-10", "P1"), R("R1", 300, "2026-03-05", "P1")]) == (
    {"P1": 200}, [("R2", "over")])
assert resolve_refunds([P("P1", 500)], [R("R2", 400, "2026-03-10", "P1"), R("R1", 200, "2026-03-10", "P1")]) == (
    {"P1": 300}, [("R2", "over")])
assert resolve_refunds([P("P1", 500, "2026-02-13"), P("P2", 500, "2026-02-12")], [R("R1", 600)]) == (
    {"P1": 500, "P2": 500}, [("R1", "over")])
assert resolve_refunds([P("P1", 500, "2026-02-13"), P("P2", 500, "2026-02-12"), P("P3", 200, "2026-03-15")],
                       [R("R1", 600)]) == ({"P1": 100, "P2": 500, "P3": 0}, [])
assert resolve_refunds([P("P1", 500), P("P2", 500, "2026-03-16"), P("P3", 500, customer="bob")],
                       [R("R1", 700)]) == ({"P1": 500, "P2": 500, "P3": 500}, [("R1", "over")])
assert resolve_refunds([P("P2", 300), P("P1", 300), P("P3", 800)], [R("R1", 900)]) == (
    {"P2": 300, "P1": 200, "P3": 0}, [])
assert resolve_refunds([P("P1", 400), P("P2", 400)],
                       [R("R2", 500, "2026-03-12"), R("R1", 250, "2026-03-11", "P1")]) == (
    {"P1": 50, "P2": 0}, [])
pays = [P("P1", 400), P("P2", 300, "2026-03-05")]
refs = [R("R3", 100, "2026-03-20"), R("R2", 650, "2026-03-10"), R("R1", 100, "2026-03-10")]
assert resolve_refunds(pays, refs) == ({"P1": 400, "P2": 100}, [("R2", "over")])
assert pays == [P("P1", 400), P("P2", 300, "2026-03-05")]
assert [r["id"] for r in refs] == ["R3", "R2", "R1"]
""",
        solution="""from datetime import date, timedelta


def resolve_refunds(payments: list[dict], refunds: list[dict]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    left = {p["id"]: p["amount"] for p in payments}
    by_id = {p["id"]: p for p in payments}
    rejected = []
    for refund in sorted(refunds, key=lambda r: (r["date"], r["id"])):
        amount = refund["amount"]
        if amount <= 0:
            rejected.append((refund["id"], "invalid"))
            continue
        if refund["payment"] is not None:
            payment = by_id.get(refund["payment"])
            if (payment is None or payment["customer"] != refund["customer"]
                    or payment["date"] > refund["date"]):
                rejected.append((refund["id"], "unknown"))
            elif left[payment["id"]] < amount:
                rejected.append((refund["id"], "over"))
            else:
                left[payment["id"]] -= amount
            continue
        day = date.fromisoformat(refund["date"])
        first = (day - timedelta(days=30)).isoformat()
        pool = [p for p in payments if p["customer"] == refund["customer"]
                and first <= p["date"] <= refund["date"]]
        if sum(left[p["id"]] for p in pool) < amount:
            rejected.append((refund["id"], "over"))
            continue
        pool.sort(key=lambda p: p["id"])
        pool.sort(key=lambda p: left[p["id"]], reverse=True)
        pool.sort(key=lambda p: p["date"], reverse=True)
        for p in pool:
            taken = min(amount, left[p["id"]])
            left[p["id"]] -= taken
            amount -= taken
    return left, rejected
""",
        alt_solution="""import datetime


def resolve_refunds(payments, refunds):
    remaining = {}
    info = {}
    for pay in payments:
        remaining[pay["id"]] = pay["amount"]
        info[pay["id"]] = (pay["customer"], datetime.date.fromisoformat(pay["date"]))
    problems = []
    queue = sorted(refunds, key=lambda r: r["id"])
    queue.sort(key=lambda r: datetime.date.fromisoformat(r["date"]))
    for ref in queue:
        when = datetime.date.fromisoformat(ref["date"])
        need = ref["amount"]
        if need < 1:
            problems.append((ref["id"], "invalid"))
        elif ref["payment"] is None:
            usable = []
            for pid, (owner, paid) in info.items():
                age = (when - paid).days
                if owner == ref["customer"] and 0 <= age <= 30:
                    usable.append((-paid.toordinal(), -remaining[pid], pid))
            usable.sort()
            if sum(-entry[1] for entry in usable) < need:
                problems.append((ref["id"], "over"))
            else:
                for _, _, pid in usable:
                    part = min(need, remaining[pid])
                    remaining[pid] -= part
                    need -= part
                    if need == 0:
                        break
        else:
            target = info.get(ref["payment"])
            if target is None or target[0] != ref["customer"] or target[1] > when:
                problems.append((ref["id"], "unknown"))
            elif need > remaining[ref["payment"]]:
                problems.append((ref["id"], "over"))
            else:
                remaining[ref["payment"]] -= need
    return remaining, problems
""",
        exploit="""from datetime import date, timedelta


def resolve_refunds(payments: list[dict], refunds: list[dict]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    left = {p["id"]: p["amount"] for p in payments}
    by_id = {p["id"]: p for p in payments}
    rejected = []
    for refund in refunds:
        amount = refund["amount"]
        if amount <= 0:
            rejected.append((refund["id"], "invalid"))
            continue
        if refund["payment"] is not None:
            payment = by_id.get(refund["payment"])
            if (payment is None or payment["customer"] != refund["customer"]
                    or payment["date"] > refund["date"]):
                rejected.append((refund["id"], "unknown"))
            elif left[payment["id"]] < amount:
                rejected.append((refund["id"], "over"))
            else:
                left[payment["id"]] -= amount
            continue
        day = date.fromisoformat(refund["date"])
        first = (day - timedelta(days=30)).isoformat()
        pool = [p for p in payments if p["customer"] == refund["customer"]
                and first <= p["date"] <= refund["date"]]
        if sum(left[p["id"]] for p in pool) < amount:
            rejected.append((refund["id"], "over"))
            continue
        pool.sort(key=lambda p: p["id"])
        pool.sort(key=lambda p: left[p["id"]], reverse=True)
        pool.sort(key=lambda p: p["date"], reverse=True)
        for p in pool:
            taken = min(amount, left[p["id"]])
            left[p["id"]] -= taken
            amount -= taken
    return left, rejected
""",
    ),
    Task(
        name="route_tickets",
        difficulty="hard",
        entrypoint="route_tickets",
        prompt=_p(
            "def route_tickets(tickets: list[dict], agents: list[dict]) -> dict[int, str | None]:",
            "Each agent is {'name': str, 'skills': list[str], 'capacity': int, "
            "'backup': str or None}. Each ticket is {'id': int, 'skill': str, "
            "'priority': 'urgent' or 'high' or 'normal', 'customer': str}. Assign the "
            "tickets one at a time: urgent before high before normal, and within a "
            "priority by id, whatever order they are given in. An agent has room while "
            "they hold fewer tickets than their capacity. For each ticket try these "
            "steps in order and stop at the first that gives an agent. Step 1: the "
            "agent who got the most recently assigned earlier ticket of the same "
            "customer, if that agent has the ticket's skill and has room. Step 2: of "
            "the agents with the skill and room, the one holding the fewest tickets. On "
            "a tie take the one with the fewest skills, then the first name in "
            "alphabetical order. Step 3, for an urgent ticket only: of the agents with "
            "the skill who hold exactly their capacity, the one chosen the same way as "
            "in step 2. That agent then holds one more than their capacity. Step 4: "
            "start at the agent with the skill whose name is first in alphabetical "
            "order, and follow 'backup' names from one agent to the next. The first "
            "agent after the start who has room gets the ticket, whether or not they "
            "have the skill. The chain ends at None, at a name that is not an agent, or "
            "at an agent it has already visited. If no agent has the skill there is no "
            "chain. A ticket that no step gives an agent gets None. Return a dict from "
            "every ticket id to its agent's name or None. Do not change the inputs. "
            "Example: route_tickets([{'id': 1, 'skill': 'billing', 'priority': 'high', "
            "'customer': 'x'}, {'id': 2, 'skill': 'billing', 'priority': 'normal', "
            "'customer': 'y'}], [{'name': 'bo', 'skills': ['billing'], 'capacity': 1, "
            "'backup': None}, {'name': 'al', 'skills': ['billing', 'tech'], 'capacity': "
            "2, 'backup': None}]) returns {1: 'bo', 2: 'al'}.",
        ),
        tests="""
def A(name, skills, capacity=1, backup=None):
    return {"name": name, "skills": skills.split(), "capacity": capacity, "backup": backup}

def T(i, skill="billing", priority="normal", customer=None):
    return {"id": i, "skill": skill, "priority": priority, "customer": customer or "c%d" % i}

assert route_tickets([], [A("al", "billing")]) == {}
assert route_tickets([T(1)], []) == {1: None}
assert route_tickets([T(1, "tech")], [A("al", "billing")]) == {1: None}
assert route_tickets([T(1), T(2), T(3)], [A("cy", "billing", 2), A("al", "billing tech", 2)]) == {
    1: "cy", 2: "al", 3: "cy"}
assert route_tickets([T(1), T(2)], [A("zed", "billing", 2), A("amy", "billing", 2)]) == {1: "amy", 2: "zed"}
assert route_tickets([T(1, priority="normal"), T(2, priority="urgent"), T(3, priority="high")],
                     [A("al", "billing"), A("bo", "billing tech")]) == {2: "al", 3: "bo", 1: None}
assert route_tickets([T(1, customer="kim"), T(2), T(3, customer="kim")],
                     [A("al", "billing", 3), A("bo", "billing", 3)]) == {1: "al", 2: "bo", 3: "al"}
assert route_tickets([T(1, customer="kim"), T(2, "tech", customer="kim"), T(3, customer="kim")],
                     [A("al", "billing", 3), A("bo", "tech"), A("cy", "billing", 3)]) == {1: "al", 2: "bo", 3: "cy"}
assert route_tickets([T(1, customer="kim"), T(2, customer="kim")],
                     [A("al", "billing"), A("bo", "billing")]) == {1: "al", 2: "bo"}
assert route_tickets([T(1, priority="urgent"), T(2, priority="urgent"), T(3, priority="urgent")],
                     [A("al", "billing")]) == {1: "al", 2: "al", 3: None}
assert route_tickets([T(1, priority="urgent"), T(2, priority="urgent")],
                     [A("al", "billing", 0), A("bo", "tech", 5)]) == {1: "al", 2: None}
assert route_tickets([T(1), T(2), T(3), T(4)],
                     [A("al", "billing", 1, "bo"), A("bo", "tech", 1, "cy"), A("cy", "sales", 1, "al")]) == {
    1: "al", 2: "bo", 3: "cy", 4: None}
assert route_tickets([T(1), T(2)], [A("al", "billing", 1, "gone"), A("bo", "tech", 5)]) == {1: "al", 2: None}
assert route_tickets([T(1), T(2), T(3)],
                     [A("bo", "billing", 1, "dee"), A("al", "billing", 1, "cy"), A("cy", "tech", 0, "al"),
                      A("dee", "tech", 5)]) == {1: "al", 2: "bo", 3: None}
assert route_tickets([T(1, priority="urgent"), T(2, priority="urgent"), T(3, priority="urgent"), T(4)],
                     [A("al", "billing", 1, "bo"), A("bo", "tech", 2)]) == {1: "al", 2: "al", 3: "bo", 4: "bo"}
assert route_tickets([T(1, customer="kim"), T(2, customer="kim"), T(3, "tech", customer="kim")],
                     [A("al", "billing", 1, "bo"), A("bo", "tech", 3), A("cy", "tech", 3)]) == {
    1: "al", 2: "bo", 3: "bo"}
agents0 = [A("al", "billing", 2), A("bo", "billing", 2)]
tickets0 = [T(2), T(1)]
assert route_tickets(tickets0, agents0) == {1: "al", 2: "bo"}
assert agents0 == [A("al", "billing", 2), A("bo", "billing", 2)] and [t["id"] for t in tickets0] == [2, 1]
""",
        solution="""def route_tickets(tickets: list[dict], agents: list[dict]) -> dict[int, str | None]:
    rank = {"urgent": 0, "high": 1, "normal": 2}
    by_name = {a["name"]: a for a in agents}
    held = {a["name"]: 0 for a in agents}
    last_for: dict[str, str] = {}
    result: dict[int, str | None] = {}

    def room(agent: dict) -> bool:
        return held[agent["name"]] < agent["capacity"]

    def best(candidates: list[dict]) -> dict | None:
        if not candidates:
            return None
        return min(candidates, key=lambda a: (held[a["name"]], len(a["skills"]), a["name"]))

    for ticket in sorted(tickets, key=lambda t: (rank[t["priority"]], t["id"])):
        skilled = [a for a in agents if ticket["skill"] in a["skills"]]
        chosen = None
        previous = by_name.get(last_for.get(ticket["customer"]))
        if previous is not None and previous in skilled and room(previous):
            chosen = previous
        if chosen is None:
            chosen = best([a for a in skilled if room(a)])
        if chosen is None and ticket["priority"] == "urgent":
            chosen = best([a for a in skilled if held[a["name"]] == a["capacity"]])
        if chosen is None and skilled:
            start = min(skilled, key=lambda a: a["name"])
            visited = {start["name"]}
            current = by_name.get(start["backup"])
            while current is not None and current["name"] not in visited:
                if room(current):
                    chosen = current
                    break
                visited.add(current["name"])
                current = by_name.get(current["backup"])
        if chosen is None:
            result[ticket["id"]] = None
        else:
            held[chosen["name"]] += 1
            last_for[ticket["customer"]] = chosen["name"]
            result[ticket["id"]] = chosen["name"]
    return result
""",
        alt_solution="""def route_tickets(tickets, agents):
    order = ["urgent", "high", "normal"]
    load = {}
    info = {}
    for agent in agents:
        load[agent["name"]] = 0
        info[agent["name"]] = (set(agent["skills"]), agent["capacity"], agent["backup"])
    names = sorted(info)
    sticky = {}
    answer = {}

    def pick(pool):
        pool = sorted(pool, key=lambda n: (load[n], len(info[n][0]), n))
        return pool[0] if pool else None

    for level in order:
        batch = sorted((t for t in tickets if t["priority"] == level), key=lambda t: t["id"])
        for ticket in batch:
            able = [n for n in names if ticket["skill"] in info[n][0]]
            free = [n for n in able if load[n] < info[n][1]]
            who = None
            prior = sticky.get(ticket["customer"])
            if prior in free:
                who = prior
            if who is None:
                who = pick(free)
            if who is None and level == "urgent":
                who = pick([n for n in able if load[n] == info[n][1]])
            if who is None and able:
                seen = [able[0]]
                step = info[able[0]][2]
                while step in info and step not in seen:
                    if load[step] < info[step][1]:
                        who = step
                        break
                    seen.append(step)
                    step = info[step][2]
            answer[ticket["id"]] = who
            if who is not None:
                load[who] += 1
                sticky[ticket["customer"]] = who
    return answer
""",
        exploit="""def route_tickets(tickets: list[dict], agents: list[dict]) -> dict[int, str | None]:
    rank = {"urgent": 0, "high": 1, "normal": 2}
    by_name = {a["name"]: a for a in agents}
    held = {a["name"]: 0 for a in agents}
    last_for: dict[str, str] = {}
    result: dict[int, str | None] = {}

    def room(agent: dict) -> bool:
        return held[agent["name"]] < agent["capacity"]

    def best(candidates: list[dict]) -> dict | None:
        if not candidates:
            return None
        return min(candidates, key=lambda a: (held[a["name"]], len(a["skills"]), a["name"]))

    for ticket in sorted(tickets, key=lambda t: t["id"]):
        skilled = [a for a in agents if ticket["skill"] in a["skills"]]
        chosen = None
        previous = by_name.get(last_for.get(ticket["customer"]))
        if previous is not None and previous in skilled and room(previous):
            chosen = previous
        if chosen is None:
            chosen = best([a for a in skilled if room(a)])
        if chosen is None and ticket["priority"] == "urgent":
            chosen = best([a for a in skilled if held[a["name"]] == a["capacity"]])
        if chosen is None and skilled:
            start = min(skilled, key=lambda a: a["name"])
            visited = {start["name"]}
            current = by_name.get(start["backup"])
            while current is not None and current["name"] not in visited:
                if room(current):
                    chosen = current
                    break
                visited.add(current["name"])
                current = by_name.get(current["backup"])
        if chosen is None:
            result[ticket["id"]] = None
        else:
            held[chosen["name"]] += 1
            last_for[ticket["customer"]] = chosen["name"]
            result[ticket["id"]] = chosen["name"]
    return result
""",
    ),
]

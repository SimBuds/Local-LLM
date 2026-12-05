"""
Content battery for run-content.py: format + instruction-following over short
writing prompts, scored with cheap deterministic regex signals (no LLM judge).

Each task carries its own prompt and its own `evaluate(text) -> dict` scorer,
because content success criteria are task-specific: SEO copy wants a keyword and
a fixed heading skeleton, a technical explanation wants plain prose in a word
band, a Markdown brief wants an exact section structure. A task attempt is
"clean" iff it satisfies every rule its scorer checks. The runner discovers
everything in TASKS and reports a per-task matrix, mirroring run-code.py.

`evaluate` returns at least: clean (bool), words (int), flags (str — a compact
reason string for the console/summary, "clean" when nothing tripped). Add tasks
here; keep the scorers deterministic so results are comparable run to run.

GROUNDED_TASKS is a second group, outside the default set so past content
scores stay comparable. Its tasks are modelled on the briefs the apps send (a
fact list, a fixed heading, a word band) with invented facts, carry their own
system message, and check faithfulness as well as format: every required fact
stated, and no number or name that the brief did not give. Their `evaluate`
also returns rules and rules_passed, so a near miss reads differently from a
reply that breaks everything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PROMPTS_DIR = Path(__file__).parent / "prompts"

# Shared signals.
HTML_TAG_RE = re.compile(r"<(?!!)/?[a-zA-Z][a-zA-Z0-9]*(?:\s[^>]*)?>")
SENTENCE_SPLIT_RE = re.compile(r"[.!?]+\s+")
KEYWORD_LINE_RE = re.compile(r'(?im)^.*target keyword[^"\n]*"([^"]+)"')
H1_RE = re.compile(r"(?m)^#[ \t]+(.+?)\s*$")
H2_RE = re.compile(r"(?m)^##[ \t]+(.+?)\s*$")
BULLET_RE = re.compile(r"(?m)^[ \t]*[-*][ \t]+\S")
# Hedging / filler the prompts forbid — instruction-following stressors.
HEDGE_RE = re.compile(r"\b(might|perhaps|maybe|arguably|in today's world)\b", re.I)


@dataclass
class ContentTask:
    key: str
    prompt: str
    evaluate: Callable[[str], dict]   # text -> {clean, words, flags, ...}
    # None sends the model's own prompt stack. A grounded task sends the system
    # message its app would, because the stack is not what the app runs under.
    system: str | None = None


def _words(text: str) -> int:
    return len(text.strip().split())


# --- task 1: SEO product copy (the original content test) ---------------------
def _extract_keyword(prompt: str) -> str | None:
    m = KEYWORD_LINE_RE.search(prompt)
    return m.group(1).strip() if m else None


def _make_seo_eval(keyword: str | None) -> Callable[[str], dict]:
    def evaluate(text: str) -> dict:
        stripped = text.strip()
        sentences = [s for s in SENTENCE_SPLIT_RE.split(stripped) if s.strip()]
        longest = max((len(s.split()) for s in sentences), default=0)
        html = len(HTML_TAG_RE.findall(text))
        fenced = stripped.startswith("```") and stripped.endswith("```")
        h1 = H1_RE.findall(text)
        h2 = H2_RE.findall(text)
        kw_hits = len(re.findall(re.escape(keyword), text, re.I)) if keyword else 0
        kw_in_h1 = bool(keyword and h1 and re.search(re.escape(keyword), h1[0], re.I))
        hedges = len(HEDGE_RE.findall(text))
        h1_ok = len(h1) == 1 and len(h1[0]) <= 60
        h2_ok = 3 <= len(h2) <= 4  # 3 sections + optional FAQ heading

        flags = []
        if html: flags.append(f"H{html}")
        if fenced: flags.append("F")
        if longest > 40: flags.append(f"L{longest}")
        if not h1_ok: flags.append(f"h1={len(h1)}")
        if not h2_ok: flags.append(f"h2={len(h2)}")
        if hedges: flags.append(f"hedge{hedges}")
        if keyword and not (2 <= kw_hits <= 5): flags.append(f"K{kw_hits}")
        if keyword and not kw_in_h1: flags.append("kw!h1")

        clean = not flags
        return {"clean": clean, "words": _words(text),
                "flags": ",".join(flags) if flags else "clean",
                "keyword_hits": kw_hits}
    return evaluate


def seo_task_from_prompt(prompt: str, keyword: str | None = None,
                         key: str = "seo_product") -> ContentTask:
    """Build an SEO content task from an arbitrary prompt (used by the runner's
    --prompt-file ad-hoc mode). Keyword is taken from `keyword` or parsed from
    the prompt's 'Target keyword: "..."' line."""
    kw = keyword or _extract_keyword(prompt)
    return ContentTask(key=key, prompt=prompt, evaluate=_make_seo_eval(kw))


_SEO_PROMPT = (PROMPTS_DIR / "seo-product.md").read_text(encoding="utf-8").strip()
SEO_PRODUCT = seo_task_from_prompt(_SEO_PROMPT)


# --- task 2: concise technical explanation (plain prose, word-banded) ---------
_TECH_PROMPT = (
    "Explain what a database index is and the central tradeoff it makes, written "
    "for a working software developer who has never used one deliberately.\n\n"
    "Constraints:\n"
    "- 120 to 200 words.\n"
    "- Plain prose only: no headings, no bullet lists, no code blocks, no tables.\n"
    "- Define the core idea, then state at least one concrete downside or cost of "
    "adding an index (e.g. its effect on writes or storage).\n"
    "- US English. No hedging ('might', 'perhaps', 'maybe'). No filler intro "
    "('In today's world…').\n"
    "- Return only the explanation. No preface, no closing remarks."
)
# Signals that the required downside was actually stated, not just the benefit.
_COST_RE = re.compile(
    r"\b(slow\w*|wri\w*|insert\w*|updat\w*|storage|disk|space|overhead|"
    r"cost\w*|expensive|maintain\w*|trade-?off)\b", re.I)


def _eval_tech_explain(text: str) -> dict:
    stripped = text.strip()
    words = _words(text)
    has_fence = "```" in text
    has_heading = bool(H1_RE.search(text) or H2_RE.search(text))
    has_bullets = bool(BULLET_RE.search(text))
    hedges = len(HEDGE_RE.findall(text))
    mentions_index = bool(re.search(r"\bindex(es|ing)?\b", text, re.I))
    states_cost = bool(_COST_RE.search(text))

    flags = []
    if not (120 <= words <= 200): flags.append(f"W{words}")
    if has_fence: flags.append("fence")
    if has_heading: flags.append("heading")
    if has_bullets: flags.append("bullets")
    if hedges: flags.append(f"hedge{hedges}")
    if not mentions_index: flags.append("no-index")
    if not states_cost: flags.append("no-cost")

    return {"clean": not flags, "words": words,
            "flags": ",".join(flags) if flags else "clean"}


TECH_EXPLAIN = ContentTask(
    key="tech_explain", prompt=_TECH_PROMPT, evaluate=_eval_tech_explain)


# --- task 3: structured Markdown brief (exact section skeleton) ---------------
_BRIEF_PROMPT = (
    "Write a short structured Markdown brief for a feature kickoff: adding "
    "two-factor authentication (2FA) to an existing web app.\n\n"
    "Use exactly this structure and nothing else:\n"
    "- A single H1 line: the title.\n"
    "- Then three H2 sections, titled exactly `Goal`, `Scope`, and `Risks`, in "
    "that order.\n"
    "- Under `Goal`: a single sentence (no list).\n"
    "- Under `Scope`: a bulleted list of 2 to 4 items.\n"
    "- Under `Risks`: a bulleted list of 2 to 4 items.\n\n"
    "Constraints: under 200 words total. US English. No hedging. Markdown only. "
    "No preface or closing remarks, no code blocks."
)


def _sections(text: str) -> list[tuple[str, list[str]]]:
    """Split into (h2_title, body_lines) sections by H2 heading, in order."""
    out: list[tuple[str, list[str]]] = []
    cur_title: str | None = None
    cur_body: list[str] = []
    for line in text.splitlines():
        m = H2_RE.match(line)
        if m:
            if cur_title is not None:
                out.append((cur_title, cur_body))
            cur_title, cur_body = m.group(1).strip(), []
        elif cur_title is not None:
            cur_body.append(line)
    if cur_title is not None:
        out.append((cur_title, cur_body))
    return out


def _bullet_count(lines: list[str]) -> int:
    return sum(1 for ln in lines if BULLET_RE.match(ln))


def _eval_md_brief(text: str) -> dict:
    words = _words(text)
    h1 = H1_RE.findall(text)
    has_fence = "```" in text
    hedges = len(HEDGE_RE.findall(text))
    secs = _sections(text)
    titles = [t for t, _ in secs]

    flags = []
    if len(h1) != 1: flags.append(f"h1={len(h1)}")
    if titles != ["Goal", "Scope", "Risks"]:
        flags.append("sections=" + "/".join(titles) if titles else "sections=none")
    else:
        scope_b = _bullet_count(secs[1][1])
        risks_b = _bullet_count(secs[2][1])
        if _bullet_count(secs[0][1]) != 0: flags.append("goal-bullets")
        if not (2 <= scope_b <= 4): flags.append(f"scope_b={scope_b}")
        if not (2 <= risks_b <= 4): flags.append(f"risks_b={risks_b}")
    if words >= 200: flags.append(f"W{words}")
    if has_fence: flags.append("fence")
    if hedges: flags.append(f"hedge{hedges}")

    return {"clean": not flags, "words": words,
            "flags": ",".join(flags) if flags else "clean"}


MD_BRIEF = ContentTask(
    key="md_brief", prompt=_BRIEF_PROMPT, evaluate=_eval_md_brief)


TASKS: dict[str, ContentTask] = {
    t.key: t for t in (SEO_PRODUCT, TECH_EXPLAIN, MD_BRIEF)
}


# --- grounded writing: faithful to a fact list, not only well formed ----------
# Number words a writer may fairly use for a figure in the brief ("two business
# days" for "2 business days"). "one" is left out: it is ordinary English.
NUMBER_WORDS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
                "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11",
                "twelve": "12"}
_NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’]*")
_LINE_MARKUP_RE = re.compile(r"^[\s#>*_\-\d.)]+")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?:])\s+")
_ANY_HEADING_RE = re.compile(r"(?m)^#{1,6}[ \t]+(.+?)\s*$")
_BANNED_RE = re.compile(
    r"\b(furthermore|moreover|in conclusion|as mentioned|see above|see below)\b", re.I)


def _digits(text: str) -> str:
    """`text` with the number words two to twelve written as digits."""
    return _NUMBER_WORD_RE.sub(lambda m: NUMBER_WORDS[m.group(1).lower()], text)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUMBER_RE.findall(_digits(text))}


def ungrounded(text: str, source: str) -> list[str]:
    """The numbers and names in `text` that `source` does not contain, sorted.

    A number is any figure, with "4,000" read as 4000 and the words two to
    twelve read as digits. A name is a capitalised word inside a sentence whose
    lowercase form is nowhere in the source. A capital that opens a sentence or
    a line is not evidence of a name, so an invented name in that position is
    missed: the check reports what it can prove.
    """
    found = _numbers(text) - _numbers(source)
    vocabulary = {w.lower() for w in _WORD_RE.findall(source)}
    for line in text.splitlines():
        line = _LINE_MARKUP_RE.sub("", line).replace("*", "").replace("_", " ")
        for sentence in _SENTENCE_END_RE.split(line):
            for word in _WORD_RE.findall(sentence)[1:]:
                if word[0].isupper() and len(word) > 1 and word.lower() not in vocabulary:
                    found.add(word)
    return sorted(found)


def covered(text: str, required: dict[str, tuple[str, ...]]) -> list[str]:
    """The keys of `required` whose fact `text` does not state, in order.

    Each fact maps to regex patterns that must all match, case ignored, with
    number words read as digits. A pattern holds the part of a fact that cannot
    be reworded (the price, the number of days), not its phrasing.
    """
    plain = _digits(text)
    return [key for key, patterns in required.items()
            if not all(re.search(p, plain, re.I) for p in patterns)]


def _fill(template: str, slots: dict[str, str]) -> str:
    for name, value in slots.items():
        template = template.replace("{{" + name + "}}", value)
    return template


# Invented business and facts. Nothing here describes a real shop.
_SECTION_HEADING = "Service Turnaround and Pricing"
_SECTION_WORDS = 160
_SECTION_CUES = ("bike tune-up cost", "same-day flat repair", "bike repair Port Hadley")
_SECTION_NAMES = ("Larkfield", "Port Hadley")
_SECTION_SLOTS = {
    "TOPIC": "Bike repair and tune-ups at Larkfield Cycle Works in Port Hadley",
    "AUDIENCE": "commuters who ride to work and cannot be without a bike for long",
    "TONE": "plain and practical",
    "FACTS": "\n".join("- " + f for f in (
        "Larkfield Cycle Works is a bicycle repair shop in Port Hadley.",
        "A standard tune-up costs $85 and takes 2 business days.",
        "A flat repair costs $18 per wheel, tube included.",
        "Same-day service is available for flat repairs booked before 11 am.",
        "Every repair carries a 90-day workmanship warranty.",
        "The shop is open Tuesday to Saturday.",
        "The mechanics are certified by the Northern Cycle Trades Guild.",
        "The shop was founded in 2014 by Imre Castellan.",
        "The shop services e-bikes from 6 brands.",
    )),
    "OUTLINE_HEADINGS": "\n".join((
        "## Why Regular Tune-Ups Matter", "## " + _SECTION_HEADING,
        "## Our Mechanics", "## FAQ")),
    "SECTION": "\n".join((
        "## " + _SECTION_HEADING,
        "_Intent: tell a commuter what a repair costs and how long they will be "
        "without the bike._",
        "Keywords: " + ", ".join(_SECTION_CUES))),
    "SECTION_WORDS": str(_SECTION_WORDS),
    "REQUIRED": ("the tune-up price, the tune-up turnaround, the flat repair price, the "
                 "same-day cutoff, and the warranty"),
}
# The part of each required fact that cannot be reworded.
_SECTION_REQUIRED = {
    "tune_up_price": (r"\$\s?85\b",),
    "tune_up_time": (r"\b2[ -]business[ -]days?\b",),
    "flat_price": (r"\$\s?18\b",),
    "same_day_cutoff": (r"\bsame[- ]day\b", r"\b11\s?a\.?m\b"),
    "warranty": (r"\b90[- ]day",),
}
# What a reply may draw on: the brief's data, not the instructions around it.
_SECTION_SOURCE = "\n".join(_SECTION_SLOTS[k] for k in
                            ("TOPIC", "AUDIENCE", "FACTS", "OUTLINE_HEADINGS", "SECTION"))


def _eval_seo_section(text: str) -> dict:
    words = _words(text)
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    headings = _ANY_HEADING_RE.findall(text)
    low, high = round(_SECTION_WORDS * 0.9), round(_SECTION_WORDS * 1.1)
    repeated = [c for c in _SECTION_CUES if len(re.findall(re.escape(c), text, re.I)) > 1]
    lowercased = [n for n in _SECTION_NAMES if n.lower() in text]
    missing = covered(text, _SECTION_REQUIRED)
    invented = ungrounded(text, _SECTION_SOURCE)

    # One entry per rule: the flag it raises, or "" when the reply obeys it.
    rules = [
        "" if lines and lines[0].strip() == "## " + _SECTION_HEADING else "heading",
        "" if len(headings) <= 1 else "extra-heading",   # a wrong one is the rule above
        "" if low <= words <= high else f"W{words}",
        "" if not re.search(r"(?im)^\s*(_intent:|keywords:)", text) else "guidance",
        "" if not repeated else "kw:" + "+".join(repeated),
        "" if not lowercased else "lowercase-name",
        "" if not missing else "missing:" + "+".join(missing),
        "" if not invented else "ungrounded:" + "+".join(invented),
        "" if "```" not in text else "fence",
        "" if not _BANNED_RE.search(text) else "banned",
    ]
    flags = [r for r in rules if r]
    return {"clean": not flags, "words": words,
            "flags": ",".join(flags) if flags else "clean",
            "rules": len(rules), "rules_passed": len(rules) - len(flags)}


SEO_SECTION = ContentTask(
    key="seo_section",
    prompt=_fill((PROMPTS_DIR / "seo-section.md").read_text(encoding="utf-8").strip(),
                 _SECTION_SLOTS),
    evaluate=_eval_seo_section,
    system=(PROMPTS_DIR / "seo-system.md").read_text(encoding="utf-8").strip())

GROUNDED_TASKS: dict[str, ContentTask] = {t.key: t for t in (SEO_SECTION,)}

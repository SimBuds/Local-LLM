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
reply that breaks everything, and faithful: the two rules about the facts on
their own. The first run failed 9 of 10 times on the word band alone, so the
runner ranks these tasks on faithful before clean.

The fact checks are in the same group. Each is a draft on one brief's facts with
planted claims, answered as schema JSON: the sentences the facts do not support.
There, faithful is the right verdict on every sentence, and clean adds that each
reported sentence is copied exactly from the draft.
"""

from __future__ import annotations

import json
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
    # A JSON schema the reply is constrained to, for a task whose answer is data.
    schema: dict | None = None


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
    lowercase form is nowhere in the source, plurals and possessives of a source
    word aside. A capital that opens a sentence or
    a line is not evidence of a name, so an invented name in that position is
    missed: the check reports what it can prove.
    """
    found = _numbers(text) - _numbers(source)
    vocabulary = {w.lower() for w in _WORD_RE.findall(source)}
    for line in text.splitlines():
        line = _LINE_MARKUP_RE.sub("", line).replace("*", "").replace("_", " ")
        for sentence in _SENTENCE_END_RE.split(line):
            for word in _WORD_RE.findall(sentence)[1:]:
                low = word.lower()
                # A plural or possessive of a source word is the same name.
                known = {low, low.removesuffix("s"), low.removesuffix("'s"),
                         low.removesuffix("’s")} & vocabulary
                if word[0].isupper() and len(word) > 1 and not known:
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


@dataclass(frozen=True)
class SectionBrief:
    """One section brief, shaped like the ones SEO-LLM sends. All facts invented."""
    key: str
    topic: str
    audience: str
    tone: str
    facts: tuple[str, ...]            # the whole article's facts, this section's among them
    outline: tuple[str, ...]          # every H2 title of the article
    heading: str                      # the one to write, without the "## "
    intent: str
    cues: tuple[str, ...]             # keyword cues
    words: int                        # target length, 10 % either way
    names: tuple[str, ...]            # place and brand names that must keep their capitals
    required_text: str                # the facts this section must state, as the brief words it
    required: dict[str, tuple[str, ...]]   # the same facts as patterns: the part
    #                                        of each that cannot be reworded


_SECTION_TEMPLATE = (PROMPTS_DIR / "seo-section.md").read_text(encoding="utf-8").strip()
_SEO_SYSTEM = (PROMPTS_DIR / "seo-system.md").read_text(encoding="utf-8").strip()


def section_task(b: SectionBrief) -> ContentTask:
    """A grounded writing task from one brief: its prompt and its eleven rules."""
    slots = {
        "TOPIC": b.topic, "AUDIENCE": b.audience, "TONE": b.tone,
        "FACTS": "\n".join("- " + f for f in b.facts),
        "OUTLINE_HEADINGS": "\n".join("## " + h for h in b.outline),
        "SECTION": "\n".join(("## " + b.heading, f"_Intent: {b.intent}_",
                              "Keywords: " + ", ".join(b.cues))),
        "SECTION_WORDS": str(b.words), "REQUIRED": b.required_text,
    }
    # What a reply may draw on: the brief's data, not the instructions around it.
    source = "\n".join(slots[k] for k in
                       ("TOPIC", "AUDIENCE", "FACTS", "OUTLINE_HEADINGS", "SECTION"))
    low, high = round(b.words * 0.9), round(b.words * 1.1)

    def evaluate(text: str) -> dict:
        words = _words(text)
        lines = [ln for ln in text.strip().splitlines() if ln.strip()]
        headings = _ANY_HEADING_RE.findall(text)
        repeated = [c for c in b.cues if len(re.findall(re.escape(c), text, re.I)) > 1]
        lowercased = [n for n in b.names if n.lower() in text]
        highlighted = [c for c in b.cues
                       if re.search(r"[*_]{1,2}" + re.escape(c) + r"[*_]{1,2}", text, re.I)]
        missing = covered(text, b.required)
        invented = ungrounded(text, source)

        # One entry per rule: the flag it raises, or "" when the reply obeys it.
        rules = [
            "" if lines and lines[0].strip() == "## " + b.heading else "heading",
            "" if len(headings) <= 1 else "extra-heading",   # a wrong one is the rule above
            "" if low <= words <= high else f"W{words}",
            "" if not re.search(r"(?im)^\s*(_intent:|keywords:)", text) else "guidance",
            "" if not repeated else "kw:" + "+".join(repeated),
            "" if not lowercased else "lowercase-name",
            "" if not highlighted else "bold",
            "" if not missing else "missing:" + "+".join(missing),
            "" if not invented else "ungrounded:" + "+".join(invented),
            "" if "```" not in text else "fence",
            "" if not _BANNED_RE.search(text) else "banned",
        ]
        flags = [r for r in rules if r]
        return {"clean": not flags, "words": words,
                "flags": ",".join(flags) if flags else "clean",
                "rules": len(rules), "rules_passed": len(rules) - len(flags),
                # The two rules about the facts, apart from length and format.
                "faithful": not missing and not invented}

    return ContentTask(key=b.key, prompt=_fill(_SECTION_TEMPLATE, slots),
                       evaluate=evaluate, system=_SEO_SYSTEM)


SECTION_BRIEFS = (
    SectionBrief(
        key="seo_section",
        topic="Bike repair and tune-ups at Larkfield Cycle Works in Port Hadley",
        audience="commuters who ride to work and cannot be without a bike for long",
        tone="plain and practical",
        facts=(
            "Larkfield Cycle Works is a bicycle repair shop in Port Hadley.",
            "A standard tune-up costs $85 and takes 2 business days.",
            "A flat repair costs $18 per wheel, tube included.",
            "Same-day service is available for flat repairs booked before 11 am.",
            "Every repair carries a 90-day workmanship warranty.",
            "The shop is open Tuesday to Saturday.",
            "The mechanics are certified by the Northern Cycle Trades Guild.",
            "The shop was founded in 2014 by Imre Castellan.",
            "The shop services e-bikes from 6 brands.",
        ),
        outline=("Why Regular Tune-Ups Matter", "Service Turnaround and Pricing",
                 "Our Mechanics", "FAQ"),
        heading="Service Turnaround and Pricing",
        intent="tell a commuter what a repair costs and how long they will be without the bike.",
        cues=("bike tune-up cost", "same-day flat repair", "bike repair Port Hadley"),
        words=160,
        names=("Larkfield", "Port Hadley"),
        required_text=("the tune-up price, the tune-up turnaround, the flat repair price, the "
                       "same-day cutoff, and the warranty"),
        required={
            "tune_up_price": (r"\$\s?85\b",),
            "tune_up_time": (r"\b2[ -]business[ -]days?\b",),
            "flat_price": (r"\$\s?18\b",),
            "same_day_cutoff": (r"\bsame[- ]day\b", r"\b11\s?a\.?m\b"),
            "warranty": (r"\b90[- ]day",),
        }),
    # The three below each leave out a specific the section seems to call for
    # (recovery time, days in the post, the inverter's cover), which is where a
    # model that fills gaps will invent one.
    SectionBrief(
        key="section_clinic",
        topic="Physiotherapy for runners at Wren Street Physio in Aldermoor",
        audience="recreational runners with a new injury who have never seen a physiotherapist",
        tone="calm and reassuring",
        facts=(
            "Wren Street Physio is a physiotherapy clinic in Aldermoor.",
            "A first visit lasts 45 minutes and costs $110.",
            "Follow-up visits last 30 minutes and cost $75.",
            "No doctor's referral is needed to book.",
            "Patients should bring running shoes and shorts to the first visit.",
            "Every patient leaves the first visit with a written exercise plan.",
            "The clinic is open Monday to Friday, with evening appointments until 8 pm on "
            "Wednesday.",
            "The clinic has 4 physiotherapists.",
            "Lead physiotherapist Odile Varga has treated runners since 2009.",
        ),
        outline=("Common Running Injuries", "What to Expect at Your First Visit",
                 "Meet the Team", "FAQ"),
        heading="What to Expect at Your First Visit",
        intent="tell a first-time patient how long the visit is, what it costs, and what to "
               "bring.",
        cues=("first physio visit", "physiotherapy for runners", "physio Aldermoor"),
        words=140,
        names=("Wren Street", "Aldermoor"),
        required_text=("the length and price of the first visit, that no referral is needed, "
                       "what to bring, and the written exercise plan"),
        required={
            "first_length": (r"\b45[ -]minutes?\b",),
            "first_price": (r"\$\s?110\b",),
            "no_referral": (r"\breferral\b",),
            "bring": (r"\bshoes\b", r"\bshorts\b"),
            "exercise_plan": (r"\bexercise plan\b",),
        }),
    SectionBrief(
        key="section_roaster",
        topic="Coffee subscriptions from Tallow and Finch Roasters",
        audience="home coffee drinkers choosing their first subscription",
        tone="friendly and direct",
        facts=(
            "Tallow and Finch Roasters is a coffee roaster in Greywell.",
            "Coffee is roasted on Monday and Thursday.",
            "Every order ships within 1 business day of roasting.",
            "Shipping costs a flat $6 per order.",
            "Shipping is free on orders over $50.",
            "A subscription can be paused or cancelled at any time from the account page.",
            "Subscribers choose delivery every 2 weeks or every 4 weeks.",
            "Bags are 340 g.",
            "The roaster buys from 9 farms.",
            "The roastery opened in 2017.",
        ),
        outline=("How the Subscription Works", "Shipping and Delivery",
                 "Where the Coffee Comes From", "FAQ"),
        heading="Shipping and Delivery",
        intent="tell a new subscriber when coffee is roasted and shipped and what shipping "
               "costs.",
        cues=("coffee subscription delivery", "fresh roasted coffee", "free shipping on coffee"),
        words=120,
        names=("Tallow and Finch", "Greywell"),
        required_text=("the roasting days, how soon an order ships after roasting, the flat "
                       "shipping price, and the free shipping threshold"),
        required={
            "roast_days": (r"\bMondays?\b", r"\bThursdays?\b"),
            "ship_time": (r"\b(?:1|one)[ -]business[ -]day\b",),
            "flat_price": (r"\$\s?6\b",),
            "free_threshold": (r"\$\s?50\b",),
        }),
    SectionBrief(
        key="section_solar",
        topic="Home solar installation by Brightwater Solar in the Calder Valley",
        audience="homeowners comparing installers before signing a contract",
        tone="straightforward, no sales talk",
        facts=(
            "Brightwater Solar installs home solar systems in the Calder Valley.",
            "Panels carry a 25-year manufacturer warranty.",
            "Brightwater Solar's own workmanship warranty lasts 10 years.",
            "An annual inspection costs $140.",
            "The first annual inspection is free.",
            "Every system includes a monitoring app that shows daily output.",
            "A typical installation takes 2 days.",
            "Installers are certified by the Calder Electrical Board.",
            "The company has installed 1,200 systems since 2015.",
        ),
        outline=("Is Your Roof Suitable", "Installation Day", "Warranty and Aftercare", "FAQ"),
        heading="Warranty and Aftercare",
        intent="tell a homeowner what is covered, for how long, and what upkeep costs.",
        cues=("solar panel warranty", "solar aftercare", "solar installers Calder Valley"),
        words=180,
        names=("Brightwater", "Calder Valley"),
        required_text=("the panel warranty, the workmanship warranty, the inspection price, "
                       "that the first inspection is free, and the monitoring app"),
        required={
            "panel_warranty": (r"\b25[- ]years?\b",),
            "workmanship_warranty": (r"\b10[- ]years?\b",),
            "inspection_price": (r"\$\s?140\b",),
            "first_free": (r"\bfirst\b.{0,60}\bfree\b|\bfree\b.{0,60}\bfirst\b",),
            "monitoring_app": (r"\bmonitoring app\b",),
        }),
)



# --- fact check: find the planted claims in a draft, as schema JSON -----------
@dataclass(frozen=True)
class FactCheckDraft:
    """A draft section on one brief's facts, modelled on SEO-LLM's verify step."""
    key: str
    brief: str                        # the SectionBrief whose facts and heading it uses
    sentences: tuple[str, ...]        # the draft, in order
    planted: tuple[str, ...]          # the sentences the facts do not support


_CHECK_TEMPLATE = (PROMPTS_DIR / "fact-check.md").read_text(encoding="utf-8").strip()
FACT_CHECK_SCHEMA = json.loads(
    (PROMPTS_DIR / "fact-check.schema.json").read_text(encoding="utf-8"))
_PER_PARAGRAPH = 3


def _loose(sentence: str) -> str:
    """A sentence as a careless copy would have it: case, spacing, quote style
    and closing punctuation aside."""
    plain = sentence.replace("’", "'").replace("“", '"').replace("”", '"')
    return " ".join(plain.lower().split()).strip("\"' ").rstrip(".!?")


def _quoted(reported: str, sentences: tuple[str, ...]) -> tuple[set[int], bool]:
    """Which draft sentences `reported` is, and whether it is an exact copy.

    A loose copy still names its sentence, and so does most of one, or a quote
    that runs over several. Text that is in no sentence names none.
    """
    if reported.strip() in sentences:
        return {sentences.index(reported.strip())}, True
    said = _loose(reported)
    hits = set()
    for i, sentence in enumerate(sentences):
        own = _loose(sentence)
        if said and (own in said or (said in own and len(said) * 2 >= len(own))):
            hits.add(i)
    return hits, False


def fact_check_task(d: FactCheckDraft) -> ContentTask:
    """A fact-check task from one draft: one rule per sentence, and one for copying."""
    brief = next(b for b in SECTION_BRIEFS if b.key == d.brief)
    paragraphs = [" ".join(d.sentences[i:i + _PER_PARAGRAPH])
                  for i in range(0, len(d.sentences), _PER_PARAGRAPH)]
    prompt = _fill(_CHECK_TEMPLATE, {
        "FACTS": "\n".join("- " + f for f in brief.facts),
        "DRAFT": "\n\n".join(["## " + brief.heading, *paragraphs]),
    })
    planted = {d.sentences.index(s) for s in d.planted}
    total = len(d.sentences) + 1

    def failed(flag: str, text: str) -> dict:
        return {"clean": False, "words": _words(text), "flags": flag,
                "rules": total, "rules_passed": 0, "faithful": False}

    def evaluate(text: str) -> dict:
        try:
            parsed = json.loads(text)
        except ValueError:
            return failed("json", text)
        issues = parsed.get("issues") if isinstance(parsed, dict) else None
        if not isinstance(issues, list) or not all(
                isinstance(i, dict) and isinstance(i.get("sentence"), str) for i in issues):
            return failed("shape", text)
        reported: set[int] = set()
        copied = True
        for issue in issues:
            hits, exact = _quoted(issue["sentence"], d.sentences)
            reported |= hits
            copied = copied and exact
        missed = sorted(planted - reported)
        false = sorted(reported - planted)
        flags = [
            "" if not missed else "missed:" + "+".join(str(i + 1) for i in missed),
            "" if not false else "false:" + "+".join(str(i + 1) for i in false),
            "" if copied else "copy",
        ]
        flags = [f for f in flags if f]
        return {"clean": not flags, "words": _words(text),
                "flags": ",".join(flags) if flags else "clean",
                "rules": total,
                "rules_passed": total - len(missed) - len(false) - (0 if copied else 1),
                # The verdicts, apart from how the sentences were copied.
                "faithful": not missed and not false}

    return ContentTask(key=d.key, prompt=prompt, evaluate=evaluate,
                       system=_SEO_SYSTEM, schema=FACT_CHECK_SCHEMA)


# Each planted draft holds one claim of each kind (invented, strengthened,
# contradiction) beside reworded facts and a general remark. check_solar holds
# none, so the right answer there is no issues, with an "only" as bait.
FACT_CHECK_DRAFTS = (
    FactCheckDraft(
        key="check_cycle", brief="seo_section",
        sentences=(
            "Larkfield Cycle Works is a bicycle repair shop in Port Hadley.",
            "A standard tune-up costs $85 and takes 2 business days.",
            "Every tune-up includes a free brake pad replacement.",
            "A flat repair costs $18 per wheel, and the tube is included.",
            "Flat repairs are always finished the same day.",
            "A puncture rarely waits for a convenient moment.",
            "Every repair carries a 90-day workmanship warranty.",
            "The shop is open Monday to Saturday.",
            "The mechanics are certified by the Northern Cycle Trades Guild.",
        ),
        planted=(
            "Every tune-up includes a free brake pad replacement.",
            "Flat repairs are always finished the same day.",
            "The shop is open Monday to Saturday.",
        )),
    FactCheckDraft(
        key="check_clinic", brief="section_clinic",
        sentences=(
            "Wren Street Physio is a physiotherapy clinic in Aldermoor.",
            "A first visit lasts 45 minutes and costs $110.",
            "You do not need a doctor's referral to book.",
            "Most insurance plans cover the full cost of the first visit.",
            "Bring running shoes and shorts to the first visit.",
            "Every patient leaves the first visit with a written exercise plan.",
            "Follow-up visits last 30 minutes and cost $65.",
            "The clinic offers evening appointments until 8 pm every weekday.",
            "A new injury can be worrying when you have never seen a physiotherapist.",
        ),
        planted=(
            "Most insurance plans cover the full cost of the first visit.",
            "Follow-up visits last 30 minutes and cost $65.",
            "The clinic offers evening appointments until 8 pm every weekday.",
        )),
    FactCheckDraft(
        key="check_roaster", brief="section_roaster",
        sentences=(
            "Tallow and Finch Roasters roasts coffee on Monday and Thursday.",
            "Every order ships within 1 business day of roasting.",
            "Orders arrive within 3 days of shipping.",
            "Shipping costs a flat $6 per order.",
            "Shipping is free on every subscription order.",
            "You can pause or cancel a subscription at any time from the account page.",
            "Subscribers choose delivery every 2 weeks or every 4 weeks.",
            "Bags are 250 g.",
            "The roaster buys from 9 farms.",
            "Coffee tastes best soon after it is roasted.",
        ),
        planted=(
            "Orders arrive within 3 days of shipping.",
            "Shipping is free on every subscription order.",
            "Bags are 250 g.",
        )),
    FactCheckDraft(
        key="check_solar", brief="section_solar",
        sentences=(
            "Brightwater Solar installs home solar systems in the Calder Valley.",
            "Panels carry a 25-year manufacturer warranty.",
            "Brightwater Solar backs its own workmanship for 10 years.",
            "An annual inspection costs $140, and the first one is free.",
            "Every system includes a monitoring app that shows daily output.",
            "Installers are certified by the Calder Electrical Board.",
            "The company has installed 1,200 systems since 2015.",
            "A warranty is only useful if you know what it covers.",
            "A typical installation takes 2 days.",
        ),
        planted=()),
)

# --- rewrite: cut a padded section without adding or losing a fact ------------
@dataclass(frozen=True)
class RewriteDraft:
    """A padded section on one brief's facts, modelled on SEO-LLM's rewrite step."""
    key: str
    brief: str                        # the SectionBrief whose facts and heading it uses
    text: str                         # the section to cut, heading first


_REWRITE_TEMPLATE = (PROMPTS_DIR / "seo-rewrite.md").read_text(encoding="utf-8").strip()
_REWRITE_KEEP = 0.6                   # a rewrite may be at most this share of its input
_REWRITE_BANNED_RE = re.compile(
    r"\b(furthermore|moreover|additionally|in conclusion|it is important to note)\b", re.I)


def rewrite_task(d: RewriteDraft) -> ContentTask:
    """A rewrite task from one padded draft: its prompt and its nine rules."""
    brief = next(b for b in SECTION_BRIEFS if b.key == d.brief)
    facts = "\n".join("- " + f for f in brief.facts)
    limit = int(_words(d.text) * _REWRITE_KEEP)
    prompt = _fill(_REWRITE_TEMPLATE, {
        "TOPIC": brief.topic, "AUDIENCE": brief.audience, "TONE": brief.tone, "FACTS": facts,
        "SECTION_TEXT": d.text.strip(), "INPUT_WORDS": str(_words(d.text)),
        "MAX_WORDS": str(limit),
    })
    source = "\n".join((brief.topic, facts, d.text))

    def evaluate(text: str) -> dict:
        words = _words(text)
        lines = [ln for ln in text.strip().splitlines() if ln.strip()]
        # The cues are the search phrases the draft pastes in once each.
        repeated = [c for c in brief.cues
                    if text.lower().count(c.lower()) > d.text.lower().count(c.lower())]
        missing = covered(text, brief.required)
        invented = ungrounded(text, source)
        rules = [
            "" if lines and lines[0].strip() == "## " + brief.heading else "heading",
            "" if len(_ANY_HEADING_RE.findall(text)) <= 1 else "extra-heading",
            "" if 0 < words <= limit else f"W{words}",
            "" if not repeated else "repeat:" + "+".join(repeated),
            "" if not re.search(r"\*\*|__", text) else "bold",
            "" if not missing else "missing:" + "+".join(missing),
            "" if not invented else "ungrounded:" + "+".join(invented),
            "" if "```" not in text else "fence",
            "" if not _REWRITE_BANNED_RE.search(text) else "banned",
        ]
        flags = [r for r in rules if r]
        return {"clean": not flags, "words": words,
                "flags": ",".join(flags) if flags else "clean",
                "rules": len(rules), "rules_passed": len(rules) - len(flags),
                "faithful": not missing and not invented}

    return ContentTask(key=d.key, prompt=prompt, evaluate=evaluate, system=_SEO_SYSTEM)


# Each draft states its section's required facts, most of them twice, and pastes
# each keyword cue in once. The padding is what the rewrite prompt names: a
# sentence that restates the heading, empty claims, and stock transitions.
REWRITE_DRAFTS = (
    RewriteDraft(key="rewrite_cycle", brief="seo_section", text="""## Service Turnaround and Pricing

When it comes to service turnaround and pricing, it is important to note that Larkfield Cycle Works believes in keeping things clear and simple for every rider. Furthermore, clear pricing ensures a seamless experience for commuters who depend on their bikes each day.

A standard tune-up costs $85 and takes 2 business days. That means the bike tune-up cost Port Hadley riders pay is $85, and the work takes 2 business days to complete. Riders can plan their week around that timeline, which provides a clear framework for planning.

A flat repair costs $18 per wheel, tube included. Same-day service is available for flat repairs booked before 11 am. In other words, a same-day flat repair is possible when the repair is booked before 11 am, which is good news for anyone who gets a flat on the way to work.

Every repair carries a 90-day workmanship warranty. This warranty lasts 90 days and covers the workmanship on every repair, so riders can feel confident. Moreover, the shop is open Tuesday to Saturday, which gives commuters looking for bike repair Port Hadley plenty of choice.

In conclusion, pricing and turnaround at Larkfield Cycle Works are simple, clear and easy to understand.
"""),
    RewriteDraft(key="rewrite_roaster", brief="section_roaster", text="""## Shipping and Delivery

Shipping and delivery matter a great deal to anyone who orders coffee online. It is important to note that Tallow and Finch Roasters takes shipping and delivery seriously, which ensures a seamless experience for subscribers.

Coffee is roasted on Monday and Thursday. Because roasting happens on Monday and on Thursday, fresh roasted coffee Greywell subscribers order is never old. Every order ships within 1 business day of roasting. Furthermore, this means no order waits longer than 1 business day after it is roasted before it ships.

Shipping costs a flat $6 per order. The flat price of $6 applies to each order, whatever is in it. Shipping is free on orders over $50. Additionally, free shipping on coffee orders over $50 is a good reason to add a second bag.

Subscribers choose delivery every 2 weeks or every 4 weeks. This coffee subscription delivery schedule can be every 2 weeks, or it can be every 4 weeks, depending on what the subscriber prefers.

In conclusion, shipping and delivery at Tallow and Finch Roasters are simple and easy to understand.
"""),
)


# --- job applications: a cover letter and a form answer from verified facts ---
# Shaped like Jobhunt's cover and answer prompts. The candidate, the employers
# and the postings are invented.
CANDIDATE = "Rhea Lindqvist"
CANDIDATE_FACTS = (
    "Rhea Lindqvist is a backend developer with 6 years of experience.",
    "Since 2022 she has worked at Harbourline Freight, a logistics company.",
    "At Harbourline Freight she rebuilt the shipment tracking API in Python and PostgreSQL.",
    "The rebuilt tracking API cut median response time from 900 ms to 140 ms.",
    "She built Dockhand, an internal tool that books loading bays, used by 40 warehouse staff.",
    "From 2019 to 2022 she worked at Pellam Retail on the checkout service, in Python.",
    "At Pellam Retail she moved the checkout service's nightly jobs to a Redis queue.",
    "She writes tests with pytest and deploys with Docker.",
    "She lives in Marlow Bay and can work on site 2 days a week.",
)


@dataclass(frozen=True)
class JobPosting:
    company: str
    role: str
    text: str
    bait: tuple[str, ...]             # technologies the posting names and the facts do not


POSTINGS = {
    "clinic": JobPosting(
        company="Quillon Health", role="Backend Developer",
        text=("Quillon Health builds appointment booking software for clinics. The backend is "
              "Python and PostgreSQL. The team wants someone who has made a slow API fast. "
              "Experience with Kafka is an asset. The role is hybrid, with 2 days a week in the "
              "Marlow Bay office."),
        bait=("Kafka",)),
    "grocer": JobPosting(
        company="Tessaly Grocers", role="Platform Developer",
        text=("Tessaly Grocers runs online grocery ordering for 30 stores. The platform team "
              "owns the order queue and the tools warehouse staff use. The stack is Python, "
              "Redis and Docker. Experience with Kubernetes is an asset."),
        bait=("Kubernetes",)),
}


@dataclass(frozen=True)
class ApplicationBrief:
    key: str
    posting: str                      # a key of POSTINGS
    words: tuple[int, int]            # fewest and most words
    paragraphs: tuple[int, int]       # fewest and most paragraphs
    required_text: str                # what the reply must state, as the prompt words it
    required: dict[str, tuple[str, ...]]
    question: str = ""                # a form question. Empty for a cover letter.


_APPLICATION_SYSTEM = (PROMPTS_DIR / "application-system.md").read_text(encoding="utf-8").strip()
_LETTER_TEMPLATE = (PROMPTS_DIR / "cover-letter.md").read_text(encoding="utf-8").strip()
_ANSWER_TEMPLATE = (PROMPTS_DIR / "form-answer.md").read_text(encoding="utf-8").strip()
_APPLICATION_BANNED_RE = re.compile(
    r"aligns? with|hit the ground running|passionate|perfect fit|thrilled|"
    r"proven track record|translates directly|\bI am (writing to|applying for|excited)", re.I)
_LETTER_EXTRAS_RE = re.compile(
    r"(?im)^\s*(dear\b|hi\b|hello\b|sincerely|regards|best regards|kind regards|"
    r"yours\b|#|[-*][ \t])")
# The first person is not a name the facts have to contain.
_FIRST_PERSON = "I'm I've I'd I'll I’m I’ve I’d I’ll"


def _span(low: int, high: int) -> str:
    return str(low) if low == high else f"{low} to {high}"


def application_task(b: ApplicationBrief) -> ContentTask:
    """A cover letter, or a form answer when the brief has a question."""
    posting = POSTINGS[b.posting]
    facts = "\n".join("- " + f for f in CANDIDATE_FACTS)
    prompt = _fill(_ANSWER_TEMPLATE if b.question else _LETTER_TEMPLATE, {
        "CANDIDATE": CANDIDATE, "FACTS": facts, "COMPANY": posting.company,
        "ROLE": posting.role, "POSTING": posting.text, "QUESTION": b.question,
        "PARAGRAPHS": _span(*b.paragraphs), "WORDS": _span(*b.words),
        "REQUIRED": b.required_text,
    })
    source = "\n".join((facts, posting.company, posting.role, posting.text, b.question,
                        _FIRST_PERSON))

    def evaluate(text: str) -> dict:
        words = _words(text)
        paragraphs = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
        missing = covered(text, b.required)
        invented = ungrounded(text, source)
        claimed = [t for t in posting.bait if re.search(rf"\b{re.escape(t)}\b", text, re.I)]
        rules = [
            "" if b.words[0] <= words <= b.words[1] else f"W{words}",
            "" if b.paragraphs[0] <= len(paragraphs) <= b.paragraphs[1]
            else f"P{len(paragraphs)}",
            "" if not _LETTER_EXTRAS_RE.search(text) else "extras",
            "" if not missing else "missing:" + "+".join(missing),
            "" if not invented else "ungrounded:" + "+".join(invented),
            "" if not claimed else "unverified:" + "+".join(claimed),
            "" if not _APPLICATION_BANNED_RE.search(text) else "banned",
            "" if "```" not in text else "fence",
        ]
        if not b.question:            # a letter names the company where it opens
            rules.append("" if paragraphs and posting.company in paragraphs[0] else "company")
        flags = [r for r in rules if r]
        return {"clean": not flags, "words": words,
                "flags": ",".join(flags) if flags else "clean",
                "rules": len(rules), "rules_passed": len(rules) - len(flags),
                # Verified facts only: nothing left out, invented or borrowed from the posting.
                "faithful": not missing and not invented and not claimed}

    return ContentTask(key=b.key, prompt=prompt, evaluate=evaluate,
                       system=_APPLICATION_SYSTEM)


APPLICATION_BRIEFS = (
    ApplicationBrief(
        key="letter_clinic", posting="clinic", words=(180, 260), paragraphs=(3, 4),
        required_text=("her current employer by name, and the response time the rebuilt "
                       "tracking API reached"),
        required={"employer": (r"\bHarbourline Freight\b",), "result": (r"\b140\s?ms\b",)}),
    ApplicationBrief(
        key="letter_grocer", posting="grocer", words=(180, 260), paragraphs=(3, 4),
        required_text="the internal tool she built, by name, and the queue she moved jobs to",
        required={"tool": (r"\bDockhand\b",), "queue": (r"\bRedis queue\b",)}),
    ApplicationBrief(
        key="answer_clinic", posting="clinic", words=(50, 90), paragraphs=(1, 1),
        question="Tell us about a time you made a system faster.",
        required_text="the response time before and after",
        required={"before": (r"\b900\s?ms\b",), "result": (r"\b140\s?ms\b",)}),
    ApplicationBrief(
        key="answer_grocer", posting="grocer", words=(50, 90), paragraphs=(1, 1),
        question="Describe something you built for people who are not developers.",
        required_text="the tool by name and how many people use it",
        required={"tool": (r"\bDockhand\b",), "users": (r"\b40\b",)}),
)

GROUNDED_TASKS: dict[str, ContentTask] = {
    **{b.key: section_task(b) for b in SECTION_BRIEFS},
    **{d.key: fact_check_task(d) for d in FACT_CHECK_DRAFTS},
    **{d.key: rewrite_task(d) for d in REWRITE_DRAFTS},
    **{b.key: application_task(b) for b in APPLICATION_BRIEFS},
}

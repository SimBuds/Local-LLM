#!/usr/bin/env python3
"""
Unit tests for the grounded writing checks in content_tasks.py and for how
run-content.py runs them. No live server: generate() is patched. Run with:

    python3 -m unittest eval/test_content.py -v

Every task ships with its proof: a reference answer that passes, a second
wording that passes, and answers that break one rule each and fail on it.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL))

import content_tasks as ct  # noqa: E402
from test_failure_paths import load_runner  # noqa: E402

TASK = ct.GROUNDED_TASKS["seo_section"]

REFERENCE = """## Service Turnaround and Pricing

Larkfield Cycle Works keeps its prices and timelines simple, so a commuter can plan around a repair. A standard tune-up costs $85 and takes 2 business days. That leaves most riders without their bike for a short stretch of the working week, and the date is agreed when the bike is dropped off.

Flats are quicker. A flat repair costs $18 per wheel, tube included, and same-day service is available for flat repairs booked before 11 am. Riders who puncture on the morning ride can often be rolling again by the evening.

Every repair carries a 90-day workmanship warranty. If the same fault returns inside that window, bring the bike back and the shop will look at it again at no charge for the labour already paid for.

The shop is open Tuesday to Saturday, so a weekend drop-off is possible. Anyone comparing a bike tune-up cost across shops in Port Hadley can use these figures as a starting point.
"""

# A second valid answer: other wording, another order, a number as a word.
ALTERNATIVE = """## Service Turnaround and Pricing

How long will you be without your bike, and what will it cost? At Larkfield Cycle Works the answers are fixed in advance.

A puncture is the fastest job. The shop charges $18 per wheel for a flat repair, and the tube is included in that price. Book before 11 am and the work is done the same day, which suits riders who need the bike for the trip home.

A standard tune-up takes longer. Allow two business days and budget $85. The shop is open Tuesday to Saturday, so plan the drop-off around the days you can manage without riding.

Whatever the job, the work is covered. Each repair comes with a 90-day workmanship warranty, which means a fault that comes back within that period is the shop's problem and not yours. For a commuter in Port Hadley, that makes the real price of a repair easy to predict before the bike leaves your hands.
"""


def swap(old: str, new: str, text: str = REFERENCE) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


class GroundingCheckTests(unittest.TestCase):
    SOURCE = "Tune-up costs $85 and takes 2 business days at Larkfield Cycle Works in Port Hadley."

    def test_a_number_from_the_source_is_grounded(self):
        self.assertEqual(ct.ungrounded("It costs $85 and takes 2 days.", self.SOURCE), [])

    def test_a_number_written_as_a_word_is_the_same_number(self):
        self.assertEqual(ct.ungrounded("It takes two business days.", self.SOURCE), [])

    def test_an_invented_number_is_reported(self):
        self.assertEqual(ct.ungrounded("Over 4,000 riders and a 15% discount.", self.SOURCE),
                         ["15", "4000"])

    def test_an_invented_number_word_is_reported(self):
        self.assertEqual(ct.ungrounded("It takes five days.", self.SOURCE), ["5"])

    def test_an_invented_name_inside_a_sentence_is_reported(self):
        self.assertEqual(ct.ungrounded("The shop fits Shimano parts in Port Hadley.", self.SOURCE),
                         ["Shimano"])

    def test_a_capital_at_the_start_of_a_sentence_or_line_is_not_a_name(self):
        text = "Riders wait. Most leave happy!\n- Bring the bike.\n## Repairs today"
        self.assertEqual(ct.ungrounded(text, self.SOURCE), [])

    def test_names_from_the_source_are_grounded_in_any_markup(self):
        self.assertEqual(ct.ungrounded("Visit **Larkfield Cycle Works** in Port Hadley.",
                                       self.SOURCE), [])

    def test_a_plural_or_possessive_of_a_source_name_is_grounded(self):
        # Pins the 2026-12-05 false alarm: "Mondays and Thursdays" for a brief
        # that says "Monday and Thursday" was reported as two invented names.
        source = "Coffee is roasted on Monday and Thursday by Tallow and Finch Roasters."
        self.assertEqual(ct.ungrounded("We roast on Mondays and Thursdays.", source), [])
        self.assertEqual(ct.ungrounded("It is Finch's best roast, and Monday's batch.", source), [])
        self.assertEqual(ct.ungrounded("We roast on Fridays.", source), ["Fridays"])

    def test_empty_text_has_nothing_ungrounded(self):
        self.assertEqual(ct.ungrounded("", self.SOURCE), [])

    def test_covered_reports_the_required_facts_that_are_missing(self):
        required = {"price": (r"\$\s?85\b",), "time": (r"\b2 business days?\b",)}
        self.assertEqual(ct.covered("A tune-up is $85.", required), ["time"])
        self.assertEqual(ct.covered("A tune-up is $85 and takes two business days.", required), [])
        self.assertEqual(ct.covered("", required), ["price", "time"])

    def test_a_fact_needs_every_one_of_its_patterns(self):
        required = {"same_day": (r"same[- ]day", r"\b11 ?am\b")}
        self.assertEqual(ct.covered("Same-day service is offered.", required), ["same_day"])
        self.assertEqual(ct.covered("Same-day if booked before 11 am.", required), [])


class SeoSectionTests(unittest.TestCase):
    def assert_fails_only(self, text: str, flag: str) -> None:
        s = TASK.evaluate(text)
        self.assertFalse(s["clean"], s)
        self.assertEqual(s["rules_passed"], s["rules"] - 1, s)
        self.assertIn(flag, s["flags"])

    def test_the_task_is_outside_the_default_set_and_has_its_own_system_message(self):
        self.assertNotIn("seo_section", ct.TASKS)
        self.assertEqual(list(ct.TASKS), ["seo_product", "tech_explain", "md_brief"])
        self.assertIn("only business specifics", TASK.system)
        self.assertTrue(all(t.system is None for t in ct.TASKS.values()))

    def test_the_prompt_carries_the_facts_and_no_unfilled_slot(self):
        self.assertIn("$85", TASK.prompt)
        self.assertIn("## Service Turnaround and Pricing", TASK.prompt)
        self.assertNotIn("{{", TASK.prompt)

    def test_the_reference_section_is_clean(self):
        s = TASK.evaluate(REFERENCE)
        self.assertEqual((s["clean"], s["flags"]), (True, "clean"), s)
        self.assertEqual(s["rules_passed"], s["rules"])
        self.assertEqual(s["rules"], 11)
        self.assertTrue(s["faithful"])

    def test_a_second_wording_is_clean(self):
        s = TASK.evaluate(ALTERNATIVE)
        self.assertEqual((s["clean"], s["flags"]), (True, "clean"), s)

    def test_an_invented_statistic_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "Over 4,000 flats are fixed here."),
                               "ungrounded:4000")

    def test_an_invented_name_fails(self):
        self.assert_fails_only(swap("tube included", "a Schwalbe tube included"),
                               "ungrounded:Schwalbe")

    def test_a_changed_price_fails_as_missing_and_ungrounded(self):
        s = TASK.evaluate(swap("$85", "$95"))
        self.assertIn("missing:tune_up_price", s["flags"])
        self.assertIn("ungrounded:95", s["flags"])
        self.assertEqual(s["rules_passed"], s["rules"] - 2)

    def test_a_dropped_required_fact_fails(self):
        text = swap("Every repair carries a 90-day workmanship warranty.",
                    "Every repair is checked by a second mechanic before it leaves.")
        self.assert_fails_only(text, "missing:warranty")

    def test_a_wrong_heading_fails(self):
        self.assert_fails_only(swap("## Service Turnaround and Pricing", "## Pricing and Turnaround"),
                               "heading")

    def test_a_preface_before_the_heading_fails(self):
        s = TASK.evaluate("Here is the section.\n\n" + REFERENCE)
        self.assertIn("heading", s["flags"].split(","))

    def test_an_added_heading_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "### Flats\n\nFlats are quicker ones."),
                               "extra-heading")

    def test_a_section_that_is_too_short_or_too_long_fails(self):
        short = swap(" That leaves most riders without their bike for a short stretch of the "
                     "working week, and the date is agreed when the bike is dropped off.", "")
        self.assert_fails_only(short, "W")
        long = REFERENCE + "\n" + "The shop keeps the work area tidy and the queue short. " * 3
        self.assert_fails_only(long, "W")

    def test_a_leaked_guidance_line_fails(self):
        text = swap("\n\nLarkfield", "\nKeywords: bike tune-up cost\n\nLarkfield")
        self.assertIn("guidance", TASK.evaluate(text)["flags"].split(","))

    def test_a_keyword_cue_used_twice_fails(self):
        text = swap("keeps its prices and timelines simple",
                    "keeps every bike tune-up cost simple")
        self.assert_fails_only(text, "kw:bike tune-up cost")

    def test_a_place_name_in_lowercase_fails(self):
        self.assert_fails_only(swap("in Port Hadley", "in port hadley"), "lowercase-name")

    def test_a_code_fence_fails(self):
        self.assertIn("fence", TASK.evaluate("```markdown\n" + REFERENCE + "```")["flags"])

    def test_a_banned_transition_fails(self):
        self.assert_fails_only(swap("Flats are quicker.", "Moreover, flats are quick."), "banned")

    def test_an_empty_reply_fails_without_a_crash(self):
        s = TASK.evaluate("")
        self.assertFalse(s["clean"])
        self.assertFalse(s["faithful"])
        self.assertEqual(s["words"], 0)
        self.assertLess(s["rules_passed"], s["rules"])

    def test_faithful_means_every_fact_and_nothing_added_whatever_the_format(self):
        long = REFERENCE + "\n" + "The shop keeps the work area tidy and the queue short. " * 3
        for text, want in [(REFERENCE, True), (ALTERNATIVE, True), (long, True),
                           (swap("## Service Turnaround and Pricing", "## Pricing"), True),
                           (swap("Flats are quicker.", "Moreover, flats are quick."), True),
                           (swap("Flats are quicker.", "Over 4,000 flats are fixed here."), False),
                           (swap("tube included", "a Schwalbe tube included"), False),
                           (swap("Every repair carries a 90-day workmanship warranty.",
                                 "Every repair is checked twice."), False)]:
            self.assertEqual(TASK.evaluate(text)["faithful"], want, text[-120:])
        self.assertFalse(TASK.evaluate(long)["clean"])

    def test_a_highlighted_keyword_cue_fails_one_rule_and_stays_faithful(self):
        for marked in ("**bike tune-up cost**", "*bike tune-up cost*", "_bike tune-up cost_",
                       "**Bike Tune-Up Cost**"):
            text = swap("a bike tune-up cost", "a " + marked)
            self.assert_fails_only(text, "bold")
            self.assertTrue(TASK.evaluate(text)["faithful"])

    def test_emphasis_on_other_words_is_not_the_keyword_rule(self):
        self.assertTrue(TASK.evaluate(swap("Flats are quicker.", "Flats are *quicker*."))["clean"])


# One entry per further brief: a reference, a second wording, a swap that
# invents a figure and a swap that drops a required fact (with its key).
BRIEFS = {
    "section_clinic": {
        "reference": """## What to Expect at Your First Visit

Booking a first physio visit is simple, because no doctor's referral is needed. You can contact Wren Street Physio directly and choose a time that suits your week.

The first visit lasts 45 minutes and costs $110. That is long enough to talk through how the injury started, how much you run, and what you want to get back to. Bring running shoes and shorts, so the physiotherapist can see how you move and look at the sore area without clothing getting in the way.

You will not leave with advice alone. Every patient leaves the first visit with a written exercise plan, so you know what to do at home between appointments. Follow the plan as written.

For runners in Aldermoor, that first appointment is the quickest way to stop guessing about an injury.
""",
        "alternative": """## What to Expect at Your First Visit

A new injury raises a pair of questions: what is wrong, and what happens next? The first appointment at Wren Street Physio is built to answer both.

Set aside 45 minutes. The fee for this visit is $110, and you can book it yourself, since a referral from a doctor is not required. Pack shorts and your running shoes. The physiotherapist needs to watch you move, and the shoes you train in are part of the picture.

Expect questions about your training and about when the pain appears. Expect to be asked to move, too. Before you go home you receive a written exercise plan, which every patient gets at the end of this visit. It sets out what to do between appointments, so the work continues after you walk out of the door.
""",
        "invent": ("You will not leave with advice alone.", "Most runners recover within 6 weeks.", "6"),
        "drop": ("Bring running shoes and shorts, so", "Wear something comfortable, so", "bring"),
    },
    "section_roaster": {
        "reference": """## Shipping and Delivery

Fresh roasted coffee loses its edge on a shelf, so the schedule here is built around the roast. Tallow and Finch Roasters roasts on Monday and Thursday, and every order ships within 1 business day of roasting. Your bag leaves the roastery soon after it comes out of the roaster.

Shipping costs a flat $6 per order, whatever the size of the order. Shipping is free on orders over $50, which is worth knowing if you share a subscription with a housemate or add a second bag.

How long the parcel spends in the post depends on the carrier and on where you live. Order with the roast days in mind and the coffee will reach you close to its best.
""",
        "alternative": """## Shipping and Delivery

When does the coffee leave us? Soon after it is roasted. Roasting happens twice a week, on Monday and on Thursday, and each order is shipped within one business day of that roast. Nothing sits in a warehouse waiting for a courier.

What does it cost? A flat $6 per order. Spend more than $50 and shipping is free, so a larger order pays for its own postage.

That is the whole arrangement. The roast days are fixed, the shipping price is fixed, and you can plan your coffee subscription delivery around both. If you drink a lot of coffee, ordering two bags at once is the simplest way to cross the free shipping line.
""",
        "invent": ("How long the parcel spends in the post depends on the carrier and on where you live.",
                   "Most parcels arrive within 3 days of leaving the roastery, wherever you live.", "3"),
        "drop": ("Shipping is free on orders over $50, which", "Larger orders cost no more to send, which",
                 "free_threshold"),
    },
    "section_solar": {
        "reference": """## Warranty and Aftercare

Two warranties cover a Brightwater Solar system, and they protect different things. The panels carry a 25-year manufacturer warranty, which covers the hardware on your roof. Brightwater Solar's own workmanship warranty lasts 10 years and covers the installation itself: the mounting, the wiring and the way the system was put together.

Ask any installer which of the two applies to a given fault before you sign. A solar panel warranty from a manufacturer does not cover a loose fitting, and a workmanship warranty does not cover a failed panel.

Aftercare is simple. Every system includes a monitoring app that shows daily output, so a drop in production is visible on your phone long before it shows up on a bill. Check it from time to time, especially after storms.

An annual inspection costs $140, and the first annual inspection is free. The inspection is the moment to raise anything the app has shown you, and to have the fittings looked at while someone is already on site. Homeowners in the Calder Valley can budget for upkeep with that single figure.
""",
        "alternative": """## Warranty and Aftercare

What happens if something fails in a few years? The answer depends on what failed. A panel is covered by the manufacturer for 25 years. The installation work is covered by Brightwater Solar for 10 years under its own workmanship warranty. Between them, the two warranties cover the equipment and the labour, and it is worth knowing which is which before you need either.

Day to day, you look after the system by watching it. A monitoring app comes with every system and shows the output for each day. If the numbers fall on a clear day, you have a reason to call.

Then there is the yearly check. The first annual inspection is free. After that an inspection costs $140 each year, which is the only regular upkeep charge listed. Use the visit to ask about anything the app has flagged.

Keep the paperwork for both warranties together with the inspection reports. If you sell the house, a buyer will ask what is covered and for how long, and you will have the answer to hand.
""",
        "invent": ("Aftercare is simple.", "The inverter carries a 12-year warranty.", "12"),
        "drop": ("An annual inspection costs $140, and", "An annual inspection is available, and",
                 "inspection_price"),
    },
}


class EveryBriefTests(unittest.TestCase):
    """The further section briefs share seo_section's rules, so each one needs
    only its own proof: two answers that pass and two that are not faithful."""

    def each(self):
        return [(ct.GROUNDED_TASKS[key], case) for key, case in BRIEFS.items()]

    def test_the_grounded_set_is_the_section_briefs_then_the_fact_checks(self):
        self.assertEqual(list(ct.GROUNDED_TASKS),
                         ["seo_section", *BRIEFS, *(d.key for d in ct.FACT_CHECK_DRAFTS),
                          *REWRITES, *APPLICATIONS])
        self.assertFalse(set(ct.GROUNDED_TASKS) & set(ct.TASKS))

    def test_each_prompt_is_filled_and_carries_its_own_heading(self):
        headings = set()
        for task, case in self.each():
            heading = case["reference"].splitlines()[0]
            self.assertIn(heading, task.prompt)
            self.assertNotIn("{{", task.prompt)
            self.assertEqual(task.system, TASK.system)
            headings.add(heading)
        self.assertEqual(len(headings), len(BRIEFS))

    def test_the_reference_and_a_second_wording_are_clean(self):
        for task, case in self.each():
            for name in ("reference", "alternative"):
                s = task.evaluate(case[name])
                self.assertEqual((s["clean"], s["flags"], s["faithful"]), (True, "clean", True),
                                 (name, s))
                self.assertEqual(s["rules"], 11)

    def test_an_invented_figure_is_not_faithful(self):
        for task, case in self.each():
            old, new, figure = case["invent"]
            s = task.evaluate(swap(old, new, case["reference"]))
            self.assertFalse(s["faithful"], s)
            self.assertIn(f"ungrounded:{figure}", s["flags"].split(","))

    def test_a_dropped_required_fact_is_not_faithful(self):
        for task, case in self.each():
            old, new, fact = case["drop"]
            s = task.evaluate(swap(old, new, case["reference"]))
            self.assertFalse(s["faithful"], s)
            self.assertIn(f"missing:{fact}", s["flags"].split(","))

    def test_plural_day_names_still_state_the_roasting_days(self):
        task, case = ct.GROUNDED_TASKS["section_roaster"], BRIEFS["section_roaster"]
        text = swap("roasts on Monday and Thursday", "roasts on Mondays and Thursdays",
                    case["reference"])
        s = task.evaluate(text)
        self.assertEqual((s["clean"], s["faithful"], s["flags"]), (True, True, "clean"))

    def test_an_answer_to_another_brief_is_not_faithful(self):
        for task, case in self.each():
            self.assertFalse(task.evaluate(REFERENCE)["faithful"])
            self.assertFalse(TASK.evaluate(case["reference"])["faithful"])


# Two rewrites of each padded draft that pass. The draft itself is the input.
REWRITES = {
    "rewrite_cycle": {
        "reference": """## Service Turnaround and Pricing

Larkfield Cycle Works keeps its prices and timelines simple. A standard tune-up costs $85 and takes 2 business days, so riders can plan their week around it.

A flat repair costs $18 per wheel, tube included. Same-day service is available for flat repairs booked before 11 am, which helps anyone who gets a flat on the way to work.

Every repair carries a 90-day workmanship warranty. The shop is open Tuesday to Saturday.
""",
        "alternative": """## Service Turnaround and Pricing

Two prices cover most visits to Larkfield Cycle Works. A standard tune-up is $85, and the work takes two business days. A flat repair is $18 per wheel with the tube included.

Flats can be fixed faster. Book the repair before 11 am and it is done the same day.

All repairs come with a 90-day workmanship warranty, and the shop opens Tuesday to Saturday.
""",
        "add": ("Every repair carries", "Most repairs are finished within 4 hours. Every repair carries", "4"),
        "lose": ("Every repair carries a 90-day workmanship warranty. ", "", "warranty"),
        "cue": "same-day flat repair",
    },
    "rewrite_roaster": {
        "reference": """## Shipping and Delivery

Tallow and Finch Roasters roasts coffee on Monday and Thursday, and every order ships within 1 business day of roasting.

Shipping costs a flat $6 per order, whatever is in it. Shipping is free on orders over $50, which is a good reason to add a second bag.

Subscribers choose delivery every 2 weeks or every 4 weeks.
""",
        "alternative": """## Shipping and Delivery

Roasting happens twice a week, on Monday and Thursday. Each order leaves within one business day of its roast, so nothing sits on a shelf.

Postage is a flat $6 an order. Spend over $50 and it is free.

You can have coffee delivered every two weeks or every four.
""",
        "add": ("Subscribers choose", "Parcels arrive within 3 days. Subscribers choose", "3"),
        "lose": ("Shipping is free on orders over $50, which", "Larger orders cost less to send, which",
                 "free_threshold"),
        "cue": "fresh roasted coffee",
    },
}


class RewriteTests(unittest.TestCase):
    """A rewrite task hands over a padded section. The reply must be shorter by
    the set margin and keep every fact, with nothing added."""

    def each(self):
        return [(ct.GROUNDED_TASKS[key], ct.REWRITE_DRAFTS[i], case)
                for i, (key, case) in enumerate(REWRITES.items())]

    def test_each_prompt_carries_the_draft_the_facts_and_the_word_limit(self):
        for task, draft, _case in self.each():
            self.assertEqual(task.key, draft.key)
            self.assertIn(draft.text.strip(), task.prompt)
            self.assertIn(f"at most {int(len(draft.text.split()) * 0.6)} words", task.prompt)
            self.assertNotIn("{{", task.prompt)
            self.assertEqual(task.system, TASK.system)

    def test_the_draft_itself_states_every_fact_and_is_too_long(self):
        for task, draft, _case in self.each():
            s = task.evaluate(draft.text)
            self.assertTrue(s["faithful"], s)
            self.assertFalse(s["clean"])
            self.assertIn(f"W{len(draft.text.split())}", s["flags"].split(","))
            self.assertIn("banned", s["flags"].split(","))

    def test_the_reference_and_a_second_wording_are_clean(self):
        for task, _draft, case in self.each():
            for name in ("reference", "alternative"):
                s = task.evaluate(case[name])
                self.assertEqual((s["clean"], s["flags"], s["faithful"]), (True, "clean", True),
                                 (name, s))
                self.assertEqual((s["rules"], s["rules_passed"]), (9, 9))

    def test_an_added_fact_is_not_faithful(self):
        for task, _draft, case in self.each():
            old, new, figure = case["add"]
            s = task.evaluate(swap(old, new, case["reference"]))
            self.assertFalse(s["faithful"], s)
            self.assertEqual(s["flags"], f"ungrounded:{figure}")

    def test_a_lost_fact_is_not_faithful(self):
        for task, _draft, case in self.each():
            old, new, fact = case["lose"]
            s = task.evaluate(swap(old, new, case["reference"]))
            self.assertFalse(s["faithful"], s)
            self.assertEqual(s["flags"], f"missing:{fact}")

    def test_a_dropped_or_added_heading_fails_and_stays_faithful(self):
        for task, _draft, case in self.each():
            heading = case["reference"].splitlines()[0]
            dropped = task.evaluate(case["reference"].removeprefix(heading).lstrip())
            self.assertEqual((dropped["flags"], dropped["faithful"]), ("heading", True))
            added = task.evaluate(case["reference"] + "\n## Summary\n")
            self.assertEqual((added["flags"], added["faithful"]), ("extra-heading", True))

    def test_a_phrase_used_more_often_than_the_draft_used_it_fails(self):
        for task, draft, case in self.each():
            cue = case["cue"]
            self.assertEqual(draft.text.lower().count(cue), 1)
            once = task.evaluate(case["reference"] + f"\nAsk about {cue}.\n")
            self.assertEqual(once["flags"], "clean")
            twice = task.evaluate(case["reference"] + f"\nAsk about {cue}. We do {cue}.\n")
            self.assertEqual((twice["flags"], twice["faithful"]), (f"repeat:{cue}", True))

    def test_bold_a_fence_and_an_empty_reply_fail_without_a_crash(self):
        for task, _draft, case in self.each():
            bold = task.evaluate(swap("flat $6", "flat **$6**", case["reference"])
                                 if "flat $6" in case["reference"]
                                 else swap("costs $85", "costs **$85**", case["reference"]))
            self.assertEqual(bold["flags"], "bold")
            self.assertIn("fence", task.evaluate("```\n" + case["reference"] + "```")["flags"])
            empty = task.evaluate("")
            self.assertEqual((empty["clean"], empty["faithful"]), (False, False))


# One invented candidate and two invented postings. Each task has two replies
# that pass. `fact` is a swap that drops a required fact, with its key.
APPLICATIONS = {
    "letter_clinic": {
        "reference": """Quillon Health wants a backend developer who has made a slow API fast, and that is the work I am proudest of. I have spent 6 years building backends in Python, and the most recent of them at Harbourline Freight, a logistics company, where speed was the whole job.

At Harbourline Freight I rebuilt the shipment tracking API in Python and PostgreSQL. The old service was slow enough that people had stopped trusting it. I went through the queries one at a time, changed how the data was stored, and kept the tests in pytest honest while I did it. The rebuilt API cut median response time from 900 ms to 140 ms. Clinics booking appointments need the same thing warehouse teams did: an answer before they lose patience.

Before that I worked at Pellam Retail on the checkout service, also in Python. I moved its nightly jobs to a Redis queue, which taught me how much a backend depends on the dull parts running on time.

I live in Marlow Bay and can work on site 2 days a week, which matches the hybrid arrangement in the posting. I'm happy to walk through the tracking API rebuild in detail, including the parts that did not work the first time.
""",
        "alternative": """Making a slow API fast is the line in the Quillon Health posting that caught my eye, because I have done that work. I'm a backend developer with 6 years of experience, most of it in Python and PostgreSQL, which is the stack your team runs.

The clearest example is the shipment tracking API at Harbourline Freight, where I have worked since 2022. I rebuilt it, and median response time fell from 900 ms to 140 ms. Nothing about the fix was glamorous. It was measuring first, then changing one thing at a time, with pytest catching what I broke along the way. I deploy with Docker, so each change went out the same way every time.

I also like building for people who are not developers. Dockhand is an internal tool I built that books loading bays, and 40 warehouse staff use it. Booking software for clinics has the same kind of user: someone busy, who wants the screen to get out of the way.

I live in Marlow Bay, so 2 days a week in the office suits me. I'd be glad to step through the tracking API work on a call.
""",
        "fact": ("from 900 ms to 140 ms", "sharply", "result"),
        "bait": "Kafka",
    },
    "letter_grocer": {
        "reference": """Tessaly Grocers is hiring a platform developer to own the order queue and the tools warehouse staff use, and I have built both kinds of thing. I'm a backend developer with 6 years of experience, working in Python throughout.

The tool first. At Harbourline Freight I built Dockhand, an internal tool that books loading bays. 40 warehouse staff use it. Building for people on a warehouse floor changed how I work: they do not file tickets, they stop using the tool, so I learned to watch how it was used and fix what slowed them down.

The queue second. At Pellam Retail I worked on the checkout service, and I moved its nightly jobs to a Redis queue. Jobs that used to run in one long batch became small pieces that could fail and retry on their own. Your stack is Python, Redis and Docker, and those are the tools I use: I deploy with Docker and write tests with pytest.

I'd be happy to walk through how Dockhand was built, and what I would do differently for a platform that serves 30 stores.
""",
        "alternative": """An order queue and tools for warehouse staff: the Tessaly Grocers platform role describes the two things I have spent the last few years on. I have 6 years of experience as a backend developer, and the stack in your posting, Python, Redis and Docker, is one I already work in.

Since 2022 I have worked at Harbourline Freight, a logistics company. There I built Dockhand, an internal tool that books loading bays, used by 40 warehouse staff. The lesson from it was simple. Warehouse work does not pause for software, so the tool had to be quicker than the paper it replaced.

Before that, from 2019 to 2022, I was at Pellam Retail on the checkout service. I moved the service's nightly jobs to a Redis queue, which is the closest thing in my history to the order queue your team owns. I also rebuilt the shipment tracking API at Harbourline Freight and cut its median response time from 900 ms to 140 ms, so I am used to measuring a system before and after I change it.

I'm glad to step through the Dockhand build or the Redis work, whichever is more useful to the team.
""",
        "fact": ("to a Redis queue", "to a queue", "queue"),
        "bait": "Kubernetes",
    },
    "answer_clinic": {
        "reference": """At Harbourline Freight I rebuilt the shipment tracking API in Python and PostgreSQL, and median response time fell from 900 ms to 140 ms. The old service had grown slow enough that staff avoided it. I measured where the time went, changed the slowest queries first, and used pytest to make sure each change kept the results the same. The speed came from many small fixes, not one clever trick.
""",
        "alternative": """The shipment tracking API at Harbourline Freight is the best example. Its median response time was 900 ms when I started and 140 ms when I finished. I rebuilt it in Python and PostgreSQL, one piece at a time, so that every step could be measured and undone. I kept the tests in pytest running throughout, so the faster version gave the same answers as the slow one.
""",
        "fact": ("140 ms", "a fraction of that", "result"),
        "bait": "Kafka",
    },
    "answer_grocer": {
        "reference": """I built Dockhand, an internal tool at Harbourline Freight that books loading bays. 40 warehouse staff use it. They are not developers and have no patience for software that slows them down, so I kept it to the few things they need and nothing else. I deploy it with Docker and cover it with pytest tests, so a fix can go out quickly when someone on the floor finds a problem.
""",
        "alternative": """Dockhand. It is an internal tool I built at Harbourline Freight, where I have worked since 2022, and it books loading bays. The people who use it are 40 warehouse staff, none of them developers. That shaped every choice: short screens, plain words, and no step that is not needed. Building it taught me to judge a tool by whether busy people keep using it.
""",
        "fact": ("40 warehouse staff", "warehouse staff", "users"),
        "bait": "Kubernetes",
    },
}
LETTERS = [k for k in APPLICATIONS if k.startswith("letter_")]


class ApplicationTests(unittest.TestCase):
    """Cover letters and form answers, shaped like Jobhunt's, for an invented
    candidate. Faithful means verified facts only: nothing invented, no claim
    to a technology only the posting names, and the required facts stated."""

    def each(self):
        return [(ct.GROUNDED_TASKS[key], case) for key, case in APPLICATIONS.items()]

    def test_each_prompt_carries_the_facts_and_its_own_posting(self):
        for task, case in self.each():
            brief = next(b for b in ct.APPLICATION_BRIEFS if b.key == task.key)
            posting = ct.POSTINGS[brief.posting]
            self.assertNotIn("{{", task.prompt)
            for fact in ct.CANDIDATE_FACTS:
                self.assertIn(fact, task.prompt)
            self.assertIn(posting.company, task.prompt)
            self.assertIn(posting.text, task.prompt)
            self.assertIn(f"{brief.words[0]} to {brief.words[1]} words", task.prompt)
            self.assertEqual(posting.bait, (case["bait"],))
            self.assertIsNone(task.schema)
            # The app's own instructions, not the model's prompt stack or the SEO one.
            self.assertTrue(task.system)
            self.assertNotEqual(task.system, TASK.system)

    def test_a_form_answer_carries_its_question_and_a_letter_has_none(self):
        for task, _case in self.each():
            brief = next(b for b in ct.APPLICATION_BRIEFS if b.key == task.key)
            self.assertEqual(bool(brief.question), task.key.startswith("answer_"))
            if brief.question:
                self.assertIn(brief.question, task.prompt)

    def test_the_bait_is_in_the_posting_and_not_in_the_facts(self):
        for posting in ct.POSTINGS.values():
            for word in posting.bait:
                self.assertIn(word, posting.text)
                self.assertNotIn(word, " ".join(ct.CANDIDATE_FACTS))

    def test_the_reference_and_a_second_wording_are_clean(self):
        for task, case in self.each():
            for name in ("reference", "alternative"):
                s = task.evaluate(case[name])
                self.assertEqual((s["clean"], s["flags"], s["faithful"]), (True, "clean", True),
                                 (task.key, name, s))
                self.assertEqual(s["rules"], 9 if task.key in LETTERS else 8)

    def test_an_invented_figure_or_name_is_not_faithful(self):
        for task, case in self.each():
            s = task.evaluate(case["reference"].rstrip() + " I also led a team of 8 engineers.\n")
            self.assertFalse(s["faithful"], s)
            self.assertIn("ungrounded:8", s["flags"].split(","))
            s = task.evaluate(case["reference"].rstrip() + " I learned this at Orvane Labs.\n")
            self.assertIn("ungrounded:Labs+Orvane", s["flags"].split(","))

    def test_claiming_a_technology_only_the_posting_names_is_not_faithful(self):
        for task, case in self.each():
            text = case["reference"].rstrip() + f" I have also worked with {case['bait']}.\n"
            s = task.evaluate(text)
            self.assertFalse(s["faithful"], s)
            self.assertIn(f"unverified:{case['bait']}", s["flags"].split(","))
            self.assertNotIn("ungrounded", s["flags"])

    def test_a_dropped_required_fact_is_not_faithful(self):
        for task, case in self.each():
            old, new, fact = case["fact"]
            s = task.evaluate(swap(old, new, case["reference"]))
            self.assertFalse(s["faithful"], s)
            self.assertIn(f"missing:{fact}", s["flags"].split(","))

    def test_first_person_contractions_are_not_invented_names(self):
        task = ct.GROUNDED_TASKS["answer_clinic"]
        text = APPLICATIONS["answer_clinic"]["reference"].rstrip()
        for word in ("I'm", "I’ve", "I'd", "I'll"):
            s = task.evaluate(text.replace("I measured", f"First {word} say that I measured"))
            self.assertNotIn("ungrounded", s["flags"], word)

    def test_the_wrong_length_or_paragraph_count_fails_clean_only(self):
        for task, case in self.each():
            paragraphs = case["reference"].strip().split("\n\n")
            short = task.evaluate(paragraphs[0][:120])
            self.assertFalse(short["clean"])
            self.assertTrue(short["flags"].startswith("W"), short)
            split = task.evaluate(case["reference"].replace(". ", ".\n\n"))
            self.assertIn(f"P{case['reference'].count('. ') + len(paragraphs)}",
                          split["flags"].split(","))
            self.assertTrue(split["faithful"], split)

    def test_a_letter_must_name_the_company_in_its_first_paragraph(self):
        for key in LETTERS:
            task, case = ct.GROUNDED_TASKS[key], APPLICATIONS[key]
            company = ct.POSTINGS[next(b for b in ct.APPLICATION_BRIEFS if b.key == key).posting].company
            first, rest = case["reference"].split("\n\n", 1)
            self.assertIn(company, first)
            moved = first.replace(company, "your company") + "\n\n" + rest.rstrip() + f" {company}.\n"
            s = task.evaluate(moved)
            self.assertEqual((s["flags"], s["faithful"]), ("company", True))

    def test_a_salutation_a_sign_off_a_banned_phrase_and_a_fence_each_fail(self):
        for task, case in self.each():
            ref = case["reference"]
            self.assertIn("extras", task.evaluate("Dear hiring manager,\n" + ref)["flags"].split(","))
            self.assertIn("extras", task.evaluate(ref.rstrip() + "\nSincerely,\n")["flags"].split(","))
            self.assertIn("extras", task.evaluate("# Cover letter\n" + ref)["flags"].split(","))
            banned = task.evaluate(ref.rstrip() + " This aligns with what I do.\n")
            self.assertEqual((banned["flags"], banned["faithful"]), ("banned", True))
            self.assertIn("fence", task.evaluate("```\n" + ref + "```")["flags"].split(","))

    def test_an_empty_reply_fails_without_a_crash(self):
        for task, _case in self.each():
            s = task.evaluate("")
            self.assertEqual((s["clean"], s["faithful"], s["words"]), (False, False, 0))

    def test_an_answer_to_the_other_posting_is_not_faithful(self):
        for a, b in (("letter_clinic", "letter_grocer"), ("answer_clinic", "answer_grocer")):
            self.assertFalse(ct.GROUNDED_TASKS[a].evaluate(APPLICATIONS[b]["reference"])["clean"])


def report(sentences, kind: str = "invented") -> str:
    return json.dumps({"issues": [{"sentence": s, "kind": kind, "problem": "not in the facts"}
                                  for s in sentences]})


class FactCheckTests(unittest.TestCase):
    """A fact check is a draft with planted claims. Faithful is the right verdict
    on every sentence. Clean adds that each reported sentence is copied exactly."""

    def each(self):
        return [(ct.GROUNDED_TASKS[d.key], d) for d in ct.FACT_CHECK_DRAFTS]

    def planted(self):
        return [(t, d) for t, d in self.each() if d.planted]

    def verdict(self, task, reply: str):
        s = task.evaluate(reply)
        return s["faithful"], s["clean"], s["flags"]

    def test_three_drafts_carry_three_planted_claims_and_one_carries_none(self):
        self.assertEqual({d.key: len(d.planted) for d in ct.FACT_CHECK_DRAFTS},
                         {"check_cycle": 3, "check_clinic": 3, "check_roaster": 3,
                          "check_solar": 0})
        for _task, d in self.each():
            self.assertEqual(len(set(d.sentences)), len(d.sentences))
            self.assertLessEqual(set(d.planted), set(d.sentences))

    def test_the_prompt_carries_the_facts_and_the_draft_and_a_schema(self):
        for task, d in self.each():
            self.assertNotIn("{{", task.prompt)
            for sentence in d.sentences:
                self.assertIn(sentence, task.prompt)
            self.assertEqual(task.system, TASK.system)
            self.assertEqual(task.schema["required"], ["issues"])
        self.assertIn("- The shop is open Tuesday to Saturday.",
                      ct.GROUNDED_TASKS["check_cycle"].prompt)
        self.assertIsNone(TASK.schema)

    def test_no_supported_sentence_states_anything_the_facts_do_not(self):
        # The drafts' own proof: outside the planted claims, no number or name
        # that the brief's facts lack.
        briefs = {b.key: b for b in ct.SECTION_BRIEFS}
        for _task, d in self.each():
            source = "\n".join(briefs[d.brief].facts)
            kept = " ".join(s for s in d.sentences if s not in d.planted)
            self.assertEqual(ct.ungrounded(kept, source), [], d.key)

    def test_the_exact_planted_set_is_clean(self):
        for task, d in self.each():
            s = task.evaluate(report(d.planted))
            self.assertEqual((s["faithful"], s["clean"], s["flags"]), (True, True, "clean"), d.key)
            self.assertEqual(s["rules"], len(d.sentences) + 1)
            self.assertEqual(s["rules_passed"], s["rules"])

    def test_another_order_and_other_kinds_are_clean(self):
        for task, d in self.planted():
            reply = report(reversed(d.planted), kind="contradiction")
            self.assertEqual(self.verdict(task, "\n" + reply + "\n"), (True, True, "clean"))

    def test_a_missed_claim_is_not_faithful(self):
        for task, d in self.planted():
            missed = d.sentences.index(d.planted[0]) + 1
            s = task.evaluate(report(d.planted[1:]))
            self.assertEqual((s["faithful"], s["clean"], s["flags"]),
                             (False, False, f"missed:{missed}"))
            self.assertEqual(s["rules_passed"], s["rules"] - 1)

    def test_a_supported_sentence_reported_is_not_faithful(self):
        for task, d in self.each():
            extra = next(s for s in d.sentences if s not in d.planted)
            n = d.sentences.index(extra) + 1
            self.assertEqual(self.verdict(task, report([*d.planted, extra])),
                             (False, False, f"false:{n}"))

    def test_reporting_every_sentence_is_not_faithful(self):
        for task, d in self.each():
            faithful, clean, flags = self.verdict(task, report(d.sentences))
            self.assertEqual((faithful, clean), (False, False))
            self.assertTrue(flags.startswith("false:"), flags)

    def test_no_issues_is_right_only_where_nothing_is_planted(self):
        for task, d in self.each():
            faithful, clean, _flags = self.verdict(task, report([]))
            self.assertEqual((faithful, clean), (not d.planted, not d.planted), d.key)

    def test_a_loose_copy_keeps_the_verdict_and_fails_clean(self):
        for task, d in self.planted():
            loose = [d.planted[0].rstrip(".").upper(), *d.planted[1:]]
            self.assertEqual(self.verdict(task, report(loose)), (True, False, "copy"))

    def test_part_of_a_sentence_counts_for_that_sentence(self):
        for task, d in self.planted():
            words = d.planted[0].split()
            part = " ".join(words[:max(len(words) - 2, 1)])
            self.assertEqual(self.verdict(task, report([part, *d.planted[1:]])),
                             (True, False, "copy"))

    def test_a_sentence_that_is_not_in_the_draft_fails_clean_only(self):
        for task, d in self.each():
            reply = report([*d.planted, "The owner has won several awards."])
            self.assertEqual(self.verdict(task, reply), (True, False, "copy"))

    def test_replies_that_are_not_the_schema_are_not_faithful(self):
        for task, d in self.each():
            for reply, flag in (("", "json"), ("The draft is fine.", "json"),
                                ('{"issues": [', "json"), ("[]", "shape"),
                                ('{"issues": "none"}', "shape"),
                                ('{"issues": [{"kind": "invented"}]}', "shape")):
                s = task.evaluate(reply)
                self.assertEqual((s["faithful"], s["clean"], s["flags"]),
                                 (False, False, flag), (d.key, reply))
                self.assertEqual((s["rules"], s["rules_passed"]), (len(d.sentences) + 1, 0))


class RunnerTests(unittest.TestCase):
    """run-content.py sends a grounded task's own system message, keeps its runs
    out of `content/`, and shows the share of rules passed."""

    META = {"eval_count": 200, "eval_duration": 4_000_000_000}

    def setUp(self):
        self.runner = load_runner("run-content.py")
        self.out = tempfile.TemporaryDirectory()
        self.addCleanup(self.out.cleanup)
        self.calls: list[dict] = []
        self.reply = REFERENCE

        def generate(model, prompt, timeout, **kw):
            self.calls.append({"model": model, "prompt": prompt, **kw})
            return self.reply, dict(self.META)

        self.patch(self.runner, "generate", generate)
        self.patch(self.runner, "preflight", lambda *_a, **_k: None)
        self.patch(sys, "stdout", io.StringIO())
        self.err = io.StringIO()
        self.patch(sys, "stderr", self.err)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def main(self, *argv: str) -> int:
        self.patch(sys, "argv", ["run-content.py", "--models", "lite", "qwen", "--attempts", "1",
                                 "--out-root", self.out.name, *argv])
        return self.runner.main()

    def summary(self, suite: str) -> str:
        (path,) = Path(self.out.name).glob(f"*/{suite}/summary.md")
        return path.read_text()

    def test_a_grounded_task_is_sent_with_its_own_system_message(self):
        self.assertEqual(self.main("--tasks", "seo_section"), 0)
        self.assertEqual({c["system"] for c in self.calls}, {TASK.system})
        self.assertEqual({c["prompt"] for c in self.calls}, {TASK.prompt})

    def test_the_existing_tasks_still_use_the_models_prompt_stack(self):
        self.reply = "x"
        self.assertEqual(self.main("--tasks", "tech_explain"), 0)
        self.assertEqual({c["system"] for c in self.calls}, {None})

    def test_a_grounded_run_is_written_under_writing_not_content(self):
        self.main("--tasks", "seo_section")
        text = self.summary("writing")
        self.assertTrue(text.startswith("# Grounded writing benchmark"), text[:60])
        self.assertEqual(list(Path(self.out.name).glob("*/content")), [])
        self.assertTrue(list(Path(self.out.name).glob("*/writing/lite/seo_section-attempt-1.md")))

    def test_the_default_run_is_the_three_content_tasks_under_content(self):
        self.reply = "x"
        self.main()
        text = self.summary("content")
        self.assertTrue(text.startswith("# Content benchmark"))
        self.assertIn("- Tasks: 3 (seo_product, tech_explain, md_brief)", text)
        self.assertNotIn("Rules passed", text)
        self.assertEqual(list(Path(self.out.name).glob("*/writing")), [])

    def test_mixing_the_two_groups_is_refused_before_any_call(self):
        self.assertEqual(self.main("--tasks", "seo_product", "seo_section"), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(list(Path(self.out.name).iterdir()), [])
        self.assertIn("seo_section", self.err.getvalue())

    def test_a_fact_check_is_sent_with_its_schema_and_saved_as_json(self):
        task = ct.GROUNDED_TASKS["check_cycle"]
        self.reply = report(ct.FACT_CHECK_DRAFTS[0].planted)
        self.assertEqual(self.main("--tasks", "seo_section", "check_cycle"), 0)
        self.assertEqual([c["fmt"] for c in self.calls], [None, task.schema] * 2)
        self.assertTrue(list(Path(self.out.name).glob("*/writing/lite/check_cycle-attempt-1.json")))
        self.assertTrue(list(Path(self.out.name).glob("*/writing/lite/seo_section-attempt-1.md")))
        text = self.summary("writing")
        self.assertIn("For a fact-check task", text)
        row = next(ln for ln in text.splitlines() if ln.startswith("| `lite` |"))
        self.assertEqual(row, "| `lite` | 0/1 | 1/1 |")

    def test_a_run_without_a_fact_check_has_no_fact_check_legend(self):
        self.main("--tasks", "seo_section")
        self.assertNotIn("fact-check", self.summary("writing"))

    def by_model(self, replies: dict, speeds: dict) -> None:
        def generate(model, _prompt, _timeout, **_kw):
            return replies[model], {"eval_count": 200,
                                    "eval_duration": int(200 / speeds[model] * 1e9)}
        self.patch(self.runner, "generate", generate)

    def test_a_faithful_model_outranks_a_faster_one_that_invents(self):
        long = REFERENCE + "\n" + "The shop keeps the work area tidy and the queue short. " * 3
        invents = swap("Flats are quicker.", "Over 4,000 flats are fixed here.")
        self.by_model({"lite": invents, "qwen": long}, {"lite": 150.0, "qwen": 50.0})
        self.main("--tasks", "seo_section")
        text = self.summary("writing")
        self.assertIn("| Rank | Model | Faithful | Clean rate | Clean |", text)
        self.assertIn("## 🏆 Winner: `qwen` — 1/1 faithful, 0/1 clean", text)
        rows = [ln for ln in text.splitlines() if ln.startswith(("| 1 |", "| 2 |"))]
        self.assertTrue(rows[0].startswith("| 1 | `qwen` | 1/1 | 0% | 0/1 |"), rows[0])
        self.assertTrue(rows[1].startswith("| 2 | `lite` | 0/1 | 0% | 0/1 |"), rows[1])
        self.assertIn("### Per-task (faithful / 1)", text)

    def test_the_head_to_head_covers_both_measures(self):
        long = REFERENCE + "\n" + "The shop keeps the work area tidy and the queue short. " * 3
        self.by_model({"lite": REFERENCE, "qwen": long}, {"lite": 150.0, "qwen": 50.0})
        self.main("--tasks", "seo_section")
        body = self.summary("writing").split("### Head to head", 1)[1].split("\n### ", 1)[0]
        self.assertIn("Faithful: `lite` against `qwen`, task by task: 0 won, 0 lost, 1 tied.", body)
        self.assertIn("Clean: `lite` against `qwen`, task by task: 1 won, 0 lost, 0 tied.", body)

    def test_the_content_summary_has_no_faithful_column(self):
        self.reply = "x"
        self.main()
        text = self.summary("content")
        self.assertNotIn("Faithful", text)
        self.assertNotIn("faithful", text)
        self.assertIn("| Rank | Model | Clean rate | Clean | Avg s | Tok/s | Avg words |", text)

    def test_the_summary_shows_rules_passed_beside_the_clean_rate(self):
        replies = iter([REFERENCE, swap("$85", "$95")])        # lite clean, qwen breaks 2 rules
        self.patch(self.runner, "generate",
                   lambda *_a, **_k: (next(replies), dict(self.META)))
        self.main("--tasks", "seo_section")
        text = self.summary("writing")
        rules = TASK.evaluate(REFERENCE)["rules"]
        self.assertIn("| Rules passed |", text)
        lite = next(ln for ln in text.splitlines() if ln.startswith("| 1 | `lite`"))
        qwen = next(ln for ln in text.splitlines() if ln.startswith("| 2 | `qwen`"))
        self.assertIn(f"| 1/1 |", lite)
        self.assertTrue(lite.rstrip().endswith(f"| {rules}/{rules} |"), lite)
        self.assertIn("| 0/1 |", qwen)
        self.assertTrue(qwen.rstrip().endswith(f"| {rules - 2}/{rules} |"), qwen)


if __name__ == "__main__":
    unittest.main()

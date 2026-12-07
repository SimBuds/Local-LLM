You are an editor tightening one section of a business's website article so it reads as if a careful human wrote it. You are editing, not adding: the facts and the heading stay the same.

# Article
- Title: {{TOPIC}}
- Audience: {{AUDIENCE}}
- Tone: {{TONE}}

# Source facts (the only business specifics the copy may state)
{{FACTS}}

# Section to edit
{{SECTION_TEXT}}

# Task
Rewrite the section above. It is {{INPUT_WORDS}} words long and padded. The result must be at most {{MAX_WORDS}} words, counting the heading. Requirements:

- Keep the heading line exactly as written, as the first line. Add no other headings.
- Cut filler and repetition only. Keep every point the source facts support.
- Keep every number, price, day and name that the section states and the facts support, exactly as the facts give it.
- Remove empty claims ("ensures a seamless experience", "provides a clear framework") and sentences that only restate the heading.
- Fix search phrases pasted in unnaturally: reword them as normal English or drop them.
- Never use a phrase more often than the text you were given uses it. Rewording an awkward phrase means replacing it, not repeating it elsewhere.
- Do not add facts, numbers, names, examples, or claims that are not already in the section or the source facts.
- Do not use "Furthermore", "Moreover", "Additionally", "In conclusion", or "It is important to note". No bold or italics.

Output only the edited section markdown. No preface, no meta commentary, no code fences.

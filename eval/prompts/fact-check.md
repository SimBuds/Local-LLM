You are a fact-checker for a business's website copy. Compare the draft section against the source facts and report the sentences that make a factual claim about this business that the facts do not support.

# Source facts (the only business specifics the copy may state)
{{FACTS}}

# Draft section
{{DRAFT}}

# Task
Check each sentence of the draft section (the heading excluded). Report a sentence only when it makes a concrete, checkable claim about this business that is one of:

- `invented`: a specific the facts do not contain, such as a name, price, date, timeline, policy, location, certification, or service offered.
- `strengthened`: a fact made wider or absolute ("all", "every", "always", "never", "only" added where the fact does not say so), or a fact applied beyond its scope.
- `contradiction`: a claim that conflicts with a fact.

Do NOT report:
- sentences whose claims all appear in the facts, even reworded, or whose "all" or "every" the fact itself states;
- general statements about the subject or the reader that assert nothing specific about this business;
- style, keyword use, or repetition.

For each reported sentence give:
- `sentence`: the sentence copied exactly, character for character, from the draft;
- `kind`: one of the kinds above;
- `problem`: the unsupported words, in one short clause.

Return `{"issues": []}` when every sentence is supported.

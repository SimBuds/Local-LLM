Write the body of a short cover letter for {{CANDIDATE}}, in the first person, for one specific job.

# Verified facts (the only things the letter may claim about the candidate)
{{FACTS}}

# Job posting
- Company: {{COMPANY}}
- Role: {{ROLE}}

{{POSTING}}

# Task
Write {{PARAGRAPHS}} paragraphs, {{WORDS}} words in total. Requirements:

- Name the company in the first paragraph, and open with something concrete from the posting. Do not open with "I am writing to", "I am applying for", or "I am excited".
- The letter must state: {{REQUIRED}}.
- Use only the verified facts. No invented projects, employers, tools, figures, dates or people. Every number in the letter must appear in the verified facts or the posting.
- If the posting asks for a technology the verified facts do not contain, leave it out entirely. Do not name it, and do not say the candidate is familiar with it or could learn it.
- Never use these phrases: "aligns with", "hit the ground running", "passionate", "perfect fit", "thrilled", "proven track record", "translates directly".
- Close with a brief, plain offer to talk about one project named earlier in the letter.

Output only the paragraphs, separated by blank lines. No salutation, no sign-off, no heading, no bullet points, no code fences.

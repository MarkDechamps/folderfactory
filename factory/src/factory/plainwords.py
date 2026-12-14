"""One set of writing rules for every text that people read outside the factory: a ticket on Jira or GitHub, a comment on a ticket or a
pull request, and the "wait, what?" explanation in the Inbox. One text, so the rules never drift apart.

An agent step whose output is posted for people says so with ``"writesForPeople": true`` on its implementation; the agent then gets these
rules with its task (see ``ContainerAgent``)."""

RULES = ("Write in plain words, for someone who is not a programmer. Start with what is going on and why it matters. "
         "Group the details by what they mean, and name them by their acceptance criterion (AC-1, AC-2...) with what each checks in a few words. "
         "Never put class names, test method names or stack traces in the part that people read. "
         "Use short paragraphs or bullets with bold lead-ins. Keep that part under 250 words.")

FOR_AGENTS = ("Writing for people: what you write here is posted on a ticket or a pull request, where people read it. " + RULES +
              " Technical details that an engineer or an AI agent needs (file paths, class and method names, commands) go only in a last "
              "section headed `## For the engineer`, never above it.")

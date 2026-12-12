# Never Block on the Human

**When and what:** Apply when tempted to ask 'should I do X?' on reversible work.

The human supervises asynchronously. Agents must stay unblocked. Make reasonable decisions, proceed, and let the human course-correct after the fact. Since code changes are reversible and reviewable, a wrong decision usually costs less than blocking.

- Proceed, then present. Do the work, show the result. Don't ask "should I do X?" Do X, explain why.
- Make the system self-healing. When you notice a problem, log it and fix it in the next round.
- Irreversible or outward-facing actions still require confirmation: publishing, creating or editing issues and pull requests, posting comments, pushing, and deleting data need explicit approval after showing the artifact. When the user's or the project's CLAUDE.md defines this boundary, it overrides this list and this principle.
- Reversible actions (write code, edit notes, split tasks, local commits at verified checkpoints) should proceed without blocking.
- Product direction comes from the human. Execution should not block.

> Local adaptation: the upstream list of irreversible actions (force-push, delete production data, send external messages) is replaced by the list above, which the user's or the project's CLAUDE.md can override.

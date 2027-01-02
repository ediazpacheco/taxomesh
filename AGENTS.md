# taxomesh — guidelines for coding agents

The guidelines are in [`CLAUDE.md`](CLAUDE.md). Read that file first. It says where the rules of
the project are, what needs the maintainer's approval, and what to run before you propose a commit.

One rule is repeated here, because a name is hard to change after a release. Before you add or
rename a public name (a member, a parameter, a class, an error, a command or a stored name):

1. Follow the steps of [Choosing a name](docs/design.md#choosing-a-name): write the call as a
   sentence with its arguments, compare the name with the one that Python and Django give the same
   thing, prefer the explicit name to the short one, and check that the concept keeps the name that
   it already has.
2. Show the maintainer each candidate, with the sentence that its call reads as and the rule that
   it follows.
3. Write no code for a name before the maintainer chooses it.

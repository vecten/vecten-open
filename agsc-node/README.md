# agsc-node: the docs as a knowledge node (optional)

This folder turns the Markdown files in `../docs/` into a static site plus machine-readable files
(`llms.txt`, `llms-full.txt`, a typed graph, and a passage file with a SHA-256 digest per passage),
using AgenticSystemCore (`agsc`, Apache-2.0). Nothing else in the repository uses it.

Build (Node.js 22.13 or later; the output goes to `www/`, which git ignores):

    ./build.sh

The build first makes the items in `content/` from `../docs/` (`make-items.sh`), so it always
carries the current docs. `content/` is not committed.

Delete it: remove this folder. Nothing outside it refers to it.

The items are copies of the docs pages under the repository's Apache-2.0 licence. The text is the
same; only these changes were made: links between pages and to files outside `docs/` were
rewritten (`GLOSSARY.md` to `glossary.md`, `../x` to the file on GitHub at the commit being built;
set `REPO_REF` to use another branch, tag or commit), the anchors of three
`GLOSSARY.md#...` links were dropped because the glossary has no such headings, and three example
addresses are written differently because the tool refuses e-mail addresses in a page: the
invitation command reads `--email "$INVITEE_EMAIL"` (set the variable to the invitee's address),
and `ana@example.com` and `sample@example.test`, which appear inside data examples, are written
`ana[at]example.com` and `sample[at]example.test`. Two pages are left out, and
links to them go to the file on GitHub: `extensions-private-git.md`, whose install commands
(`git+https://...git@v1.2.0`) match that same check and must stay as they are; and `releasing.md`,
whose page is larger than the tool's limit of 100 KB for one HTML page.
`README.md` of `docs/` is the home page.

`site.base` in `agsc.config.json` is the placeholder `http://localhost/`; set the real address there
before publishing. The build gives the home page the same address.
`.well-known/security.txt` points to the repository's private vulnerability reporting.
The tool is young and has very few users; please judge the result for yourselves.

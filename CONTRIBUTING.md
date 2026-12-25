# Contributing to bellek

Thank you for improving bellek. Improvements shared back here help everyone who uses it.

## License of contributions

bellek is licensed under the GNU Affero General Public License v3.0 or later, with the additional
attribution terms in [NOTICE](NOTICE). By contributing, you agree that your contribution is
licensed under the same terms ("inbound = outbound"). No separate contributor agreement is needed.

## Developer Certificate of Origin (DCO)

Every commit must carry a `Signed-off-by` line, which certifies the
[Developer Certificate of Origin 1.1](https://developercertificate.org/): you wrote the change, or
otherwise have the right to submit it under the project's license.

```bash
git commit -s -m "your message"
```

## Where to make changes

| Change | Files |
| --- | --- |
| CLI routing and exit codes | `bellek/cli.py` |
| Command options, help and dispatch | `bellek/commands/parser.py` |
| Command implementation | The matching module in `bellek/commands/`, such as `records.py` or `sync.py` |
| Shared CLI environment, approval and output helpers | `bellek/commands/context.py` |
| Vault layout, file references and provenance | `bellek/core/` |
| Search results, scoring and term expansion | `bellek/retrieval/` |
| Shell parsing and secret access checks | `bellek/security/` |
| Nightly proposal handling | `bellek/automation/` |
| Git transport and destination checks | `bellek/integrations/` |
| Agent adapters and hook installation | `bellek/hosts/` |

Keep existing public imports working. For example, callers can still use `bellek.recall.Hit`.
Import shared command helpers from `commands.context` to keep handlers independent of the CLI entry point.
In tests, patch a dependency where the implementation looks it up.

## Before opening a pull request

- Run the tests: `python3 -m unittest discover -t . -s tests -q` (standard library only).
  Faster: `python3 -B scripts/test_paralel.py` runs the same tests in parallel processes (`-j N` sets how many) and fails if any
  test is missing or a process crashes.
- Design decisions are in [docs/DECISIONS.md](docs/DECISIONS.md).
- Personal data (account names, e-mail addresses, absolute paths, keys) never goes into a commit,
  a document or test data.

## Built something on bellek?

If you made a fork or a service based on bellek, the license asks you to keep the attribution
(see [NOTICE](NOTICE)). We would also be glad to hear about it: open an issue or a pull request so
your improvements can reach the main project.

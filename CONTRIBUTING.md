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

## Before opening a pull request

- Run the tests: `python3 -m unittest discover -t . -s tests -q` (standard library only).
- Design decisions are in [docs/DECISIONS.md](docs/DECISIONS.md).
- Personal data (account names, e-mail addresses, absolute paths, keys) never goes into a commit,
  a document or test data.

## Built something on bellek?

If you made a fork or a service based on bellek, the license asks you to keep the attribution
(see [NOTICE](NOTICE)). We would also be glad to hear about it: open an issue or a pull request so
your improvements can reach the main project.

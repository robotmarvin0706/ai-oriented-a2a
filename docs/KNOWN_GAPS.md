# Known gaps

Tracked deviations and debts that are known but not fixed yet. Each entry says what is wrong, where, and the plan. Remove an entry in the PR that fixes it.

## Tests

No open entries remain. The two test debts that used to be listed here are fixed:

- The HTTP cases now live in one place only, `tests/conformance/test_http_conformance.py`, parametrized over implementations; `tests/interop/test_optional_fields.py` keeps the schema and helper tests.
- `test_http_signature_failure_returns_200_rejected` no longer uses the dict union operator, so it runs on Python 3.8 as well.

# Recorded answers, prompt v1

The local model's answers to the v1 prompts: the held-out first run and the v1 dev run. A cassette is keyed by the
sha256 of its request, so these replay only under the v1 code (commit `0c9a7e5`). The current code replays the
cassettes in `evals/cassettes/`. Requests that did not change between v1 and v2 (POU explanations, I/O table) have
the same key, so their files appear in both folders.

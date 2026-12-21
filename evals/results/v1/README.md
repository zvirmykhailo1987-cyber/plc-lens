# Model results, prompt v1 (frozen)

The local model's results before the dev-set changes of rules/prompt v2: `dev-model.json` and
`holdout-model-after.json` (the held-out first run re-scored after the BOOL fix of the faithfulness checker).
Their recorded answers are in `evals/cassettes/v1/` and replay only under the v1 prompt, so the current code
cannot reproduce them. To reproduce: `git checkout 0c9a7e5`, move `evals/cassettes/v1/*.json` to `evals/cassettes/`,
then run the commands in that commit's CI. CI here checks that these files are unchanged (`RESULTS.sha256`).

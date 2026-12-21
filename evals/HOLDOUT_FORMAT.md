# Held-out set: how it is written and scored

The held-out set is written by someone who has not seen the code: only `docs/RULES.md`, `docs/FORMAT.md`, this page
and one sample file for the XML syntax. It is run once, on frozen code; that first result is stored with its
checksum (`evals/holdout/first_run/`) and never rewritten. Later runs on fixed code are reported separately as
*after*, not blind.

## Layout

```
evals/holdout/
  projects/<project>/v1.xml, v2.xml, ...      PLCopen XML, original, synthetic
  pairs.json                                  the labelled pairs
```

`pairs.json`:

```json
{
  "pairs": [
    {
      "id": "compressor-v1-v2",
      "project": "compressor",
      "old": "v1",
      "new": "v2",
      "note": "what the engineer did, in one sentence",
      "expected": [
        {"kind": "setpoint_changed", "path": "var:DischargePressHiSP", "severity": "critical"}
      ]
    }
  ]
}
```

`expected` lists **every** change that `docs/RULES.md` says must be reported for the pair, with the exact kind, path
and severity the rules give. Nothing else: no change the rules say is not reported separately.

## Scoring

A detected change matches an expected one when kind and path are equal (exact strings). Reported per set:

* **diff recall**: matched expected / all expected; **precision**: matched detected / all detected;
* **severity accuracy**: matched with the same severity / matched;
* **critical recall**: expected critical changes found *and* scored critical / all expected critical;
* with a model: **citation validity** (claims whose every citation is a real path of the project, before the gate),
  **claims kept** by the gate, **faithfulness** (explanations that pass the deterministic check of `src/plclens/faithful.py`).

95% Wilson intervals are in the result files.

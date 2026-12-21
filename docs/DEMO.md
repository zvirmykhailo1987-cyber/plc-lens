# Five-minute walkthrough

Start the console: `pip install -e .` then `plc-lens web`, and open http://127.0.0.1:8077. Or run it in a container:
`docker build -t plclens . && docker run --rm -p 8077:8077 --read-only --tmpfs /tmp plclens`.

## 1. Pick two versions

A sample project and two of its versions, or two PLCopen XML files of your own. *Explanations by* chooses the
template (sentences built from the facts, no model) or the local model's recorded answers.

![Choosing a pair](img/1-pick.jpg)

## 2. Read the changes, most severe first

Pump station v1 → v5: 49 lines of XML differ, and these come down to 8 changes, 2 of them critical. Each change
shows:

* its path in the program, e.g. `pou:PumpCtrl/out:Pump1_Run/term:EStop_OK`;
* before and after;
* **why this severity**: the rule that decided it. No model is involved in this step.
* the explanation, with the paths it cites. It passed the citation gate. Claims the gate dropped sit under a fold,
  each with its reason.
* the test to run on site.

On the right, the engineer marks the change *confirmed* or *wrong*, with a name and a note. Here the inverted
`EStop_OK` contact is marked wrong ("NC contact on site; inversion not intended") and the removed overload interlock
confirmed. The counter shows 2/8 reviewed.

![Reviewing the changes](img/2-review.jpg)

### Another pair, explained by the local model

*Explanations by* `ollama/qwen2.5:3b-instruct` replays the model's recorded answers. Conveyor v3 → v4: both notes
passed the citation gate and the faithfulness rubric. **Read the first one critically.** `MinSpeed_Hz` is the
slip-detection threshold (`T_Slip.IN := Motor_Run AND SpeedPulse_Hz < MinSpeed_Hz`). Lowering it from 8 to 5 Hz
means a slipping belt is detected *later*, at a lower speed, not "prematurely". The severity rule
gets this right ("the change makes the protection act later"). The model's sentence about consequences does not.
This is why the severity never comes from the model, and why a person confirms each change.

![Explanations by the local model](img/2b-model.jpg)

## 3. The commissioning checklist

*Commissioning checklist* turns the same changes into a list to print and tick on site, carrying the reviewers'
verdicts. It is also available as Markdown (`plc-lens checklist old.xml new.xml`).

![Checklist](img/3-checklist.jpg)

## 4. Documentation of one version

The I/O list, alarm list, and interlock and trip list, generated from the XML. Each row cites its path.

![Generated documentation](img/4-docs.jpg)

## 5. The same from the command line

```
$ plc-lens diff samples/pump_station/v1.xml samples/pump_station/v5.xml
critical contact_inverted   pou:PumpCtrl/out:Pump1_Run/term:EStop_OK
         EStop_OK  ->  NOT EStop_OK
         EStop_OK is a protection signal; its sense is now the opposite
critical interlock_removed  pou:PumpCtrl/out:Pump1_Run/term:Pump1_Overload
...
```

`plc-lens diff --json` gives the same list for other tools; `GET /api/compare?project=…&old=…&new=…` gives it
from the console, with the explanations and reviews.

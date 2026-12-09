# Candidate and certified results

For Robert. The short version: **the site can report a result, but only you certify one.**

| | Candidate | Certified |
| --- | --- | --- |
| Where | `seasons/<ID>/event_status.json` | `seasons/<ID>/results.json` |
| Who writes it | an automated read of a third-party source | a person, after you decide |
| On the site | Schedule tab: “Reported, awaiting Robert’s certification” | “Official result” |
| Points and standings | none | scored |

A candidate is never copied into `results.json` automatically.

## When a result is due

1. Open the official source (the “official result” address in the [event calendar](data-sources.md#event-calendar); for the coin flip, the broadcast). The season requires sports results to be confirmed with a second source.
2. Check the candidate, if there is one, against it: winner, runner-up, score, date and spelling. Read any “manual review” note first. Where there is no candidate, work from the official source alone.
3. Resolve anything open before recording: [open rule interpretations](open-rule-interpretations.md) (a Ryder Cup tie, a cancelled or moved event, an overseas opener, a conditional Supreme Court announcement). Everyone tied for 2nd at the Masters counts.
4. Record it as in earlier seasons, naming the source **you** checked, not the third party:

   ```json
   "cfp": {"status": "final", "winner": "…", "runner_up": "…", "date": "2027-01-25", "score": "31-24", "source": "…"}
   ```

5. Build, run the release checks and merge, as in [settle and score](operations-runbook.md#settle-and-score). The Schedule tab then shows the official result and the job stops reading that event.

## Before the first event

- Confirm the Champions League date: UEFA lists the final on 5 June 2027; the season file says 29 May. The season file has not been changed.
- The NBA Finals and World Series dates are not announced; the Stanley Cup date shown is the latest possible day.
- No source has been read live yet. Treat the first candidate with particular care.

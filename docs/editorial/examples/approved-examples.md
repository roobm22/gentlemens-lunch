# Approved examples

Excerpts of Robert’s writing that he has explicitly approved for use as editorial references. They take precedence over the [style guide](../STYLE_GUIDE.md) and the [commissioner’s voice](commissioner-voice.md) notes.

**There are no approved examples yet.** Until there are, writers follow the style guide and treat the commissioner’s voice notes as provisional.

Every branch of this repository is public. Historical documents in [`archive/`](../../../archive/README.md) are not approved examples just because they are public, and private emails are never examples.

## Adding an example

1. Robert approves the specific excerpt, in its sanitized form, for this use. Approval of one excerpt does not cover others from the same message.
2. Sanitize it. Remove:
   - email addresses, phone numbers, links to edit or submit, and payment details;
   - surnames and anyone outside the contestant list in [`players.json`](../../../players.json);
   - health, work, money and family matters;
   - picks for any season that had not been revealed when this file is updated.
3. Keep it short. A paragraph or two shows a voice better than a whole letter.
4. Add an entry below in a pull request, with nothing from the private original beyond the approved excerpt. Record the approval as a fact (who and when), not with the private evidence.
5. If the example changes how articles should sound, update the [commissioner’s voice](commissioner-voice.md) notes in the same pull request.

To withdraw an example, delete its entry in a pull request and note the withdrawal in the commit message. Git history keeps earlier versions, so approve with that in mind.

## Entry format

```markdown
### AE-001: <short label>

- **Type:** launch | monthly update | final standings | ruling | other
- **Season:** GLxx
- **Approved by:** Robert, YYYY-MM-DD
- **Sanitized:** what was removed or changed, in general terms

> The approved excerpt.

**What to take from it:** one or two sentences on what this shows about the voice.
```

## Examples

None yet.

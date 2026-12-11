# Agenda notes

One file per meeting, named `<date>-<kind>.json` like the transcript folders in
`data/meetings/` (for example `2026-12-10-committee.json`). The agenda page for that
meeting shows the notes under "What happened at the meeting".

A file shows only once it has `"approved"` set, which is added on Paul's yes. Drafts can
sit here without going live.

Written after every administrative session and committee meeting, from the transcript,
item by item against the agenda. Every point is attributed to who said it. Points not
yet checked against a Commission record keep "[to confirm]".

```json
{
  "meeting": "2026-12-10-committee",
  "approved": "Paul, Dec 11, 2026",
  "items": [
    {"item": "E-1", "dockets": ["57171"], "title": "Short title",
     "outcome": "What the committee did, as said in the meeting.", "outcome_t": 1234,
     "points": [{"t": 1300, "text": "Commissioner X said ..."}]}
  ],
  "other": [{"t": 4000, "text": "Remarks outside any agenda item."}]
}
```

`t` and `outcome_t` are seconds into the Commission's video.

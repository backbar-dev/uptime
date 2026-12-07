# uptime

This repository checks three public pages of Backbar's demonstration from
outside the server, every 15 minutes, and keeps the results here.

| Name | Page |
|---|---|
| `club-site` | https://southbay.backbar.run/ |
| `observatory` | https://monitor.backbar.run/monitor/ |
| `backbar` | https://backbar.run/ |

A scheduled GitHub Actions workflow (`.github/workflows/check.yml`) runs
`check.py`, which sends one `GET` to each page without following redirects.
It records the time, the HTTP status and the time from opening the connection
to the response's headers,
and commits the results to `history.json`. A check is answered when the
status is 200. A page that cannot be reached is recorded with no status and
no latency. Nothing about visitors is read or kept. Checks older than 30 days
are dropped, so the file always holds a rolling 30 days.

The demonstration's server reads `history.json` from this repository and
publishes it as its "Checked from outside the server" record.

## The history file

`history.json` uses the format `backbar.uptime-history/1`:

```json
{"schema": "backbar.uptime-history/1",
 "interval_seconds": 900,
 "targets": {"club-site": {"url": "https://southbay.backbar.run/",
                           "checks": [["2026-12-08T10:07:00Z", 200, 183],
                                      ["2026-12-08T10:22:00Z", null, null]]}}}
```

Each check is the time in UTC, the status (or `null`) and the latency in
milliseconds (or `null`).

## Things to know about scheduled workflows

- **Delays and skipped runs.** GitHub sometimes delays a scheduled run, or
  skips one when its runners are busy. A slot with no check counts as not
  checked, never as answered, so a skipped run lowers the record's coverage
  and never raises its availability.
- **Inactive repositories.** GitHub disables a scheduled workflow in a
  public repository after 60 days without a commit. The workflow's own
  result commits count as activity, so it keeps itself running. If it is
  ever disabled, it can be enabled again from the repository's Actions tab.
- **Commits.** The workflow commits as `Backbar <noreply@backbar.run>`, with
  only `contents: write` permission, and its actions are pinned by commit.

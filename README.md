# uptime

This repository checks three public pages of Backbar's demonstration from
outside the server, every 15 minutes, and keeps the results on its `data`
branch.

| Name | Page | Text that must appear |
|---|---|---|
| `club-site` | https://southbay.backbar.run/ | `South Bay Sailing Club` |
| `observatory` | https://monitor.backbar.run/ | `Server overview` |
| `backbar` | https://backbar.run/ | `<title>Backbar</title>` |

Read the [Backbar engineering handbook](https://github.com/backbar-dev/engineering) for the shared workflow. With [Induction](https://github.com/backbar-dev/cli) installed, run `backbar guide engineering`.

## What is checked, and from where

Every check runs on one GitHub Actions hosted runner, so monitoring comes from
a single provider. It does not show what visitors in other places or on other
networks experience, and an outage at GitHub can leave a gap in the record or
make a page look unreachable when it is not. No second provider is used. The
history file states this in its `vantage` field: "GitHub's hosted runners".

A scheduled GitHub Actions workflow (`.github/workflows/check.yml`) first runs
the tests in `test_check.py`, and stops if any fail. It then runs `check.py`,
which sends one `GET` to each page without following redirects and reads up to
the first 64 KiB of the response. For each page it records:

- the time of the check, in UTC;
- the HTTP status, or no status if the page could not be reached;
- the time from opening the connection to the response's headers, in
  milliseconds;
- whether the page's expected text (the third column above) was found in the
  part of the body that was read;
- the name of any error raised while reading the body.

A page has answered only when its status is 200, its expected text was found
and the body was read without error. Every other result is recorded as one of
four kinds of failure: unreachable, a status other than 200, a status of 200
without the expected text, or an error while reading the body. A read error
keeps the status and latency that had already been obtained. Nothing about
visitors is read or kept. Checks older than 30 days are dropped, so the file
always holds a rolling 30 days.

The demonstration's server reads `history.json` from this repository and
publishes it as its "Checked from outside the server" record.

## Where the results are kept

The workflow writes `history.json` to the `data` branch as a single commit that
it replaces on every run, using a force-push to that branch only. The `main`
branch holds only code, so the repository does not gain about 35,000 commits a
year. The latest file is at
`https://raw.githubusercontent.com/backbar-dev/uptime/data/history.json`.
Earlier versions of the file are not kept, apart from damaged files, as
described below.

## The history file

`history.json` uses the format `backbar.uptime-history/2`:

```json
{"schema": "backbar.uptime-history/2",
 "vantage": "GitHub's hosted runners",
 "interval_seconds": 900,
 "gaps": [{"at": "2026-12-08T10:07:00Z", "reason": "history.json was missing"}],
 "targets": {"club-site": {"url": "https://southbay.backbar.run/",
                           "marker": "South Bay Sailing Club",
                           "checks": [["2026-12-08T10:07:00Z", 200, 183, true, null],
                                      ["2026-12-08T10:22:00Z", null, null, null, null],
                                      ["2026-12-08T10:37:00Z", 200, 95, true, "TimeoutError"]]}}}
```

Each check is the time in UTC, the status (or `null`), the latency in
milliseconds (or `null`), `marker_found` (`true`, `false`, or `null` when no
body was read) and `read_error` (the error's name, or `null`). The schema
changed from `/1` to `/2` when `marker_found` and `read_error` were added, so
a reader of `/1` will refuse this file rather than misread it.

Before every run the file is validated. Times must be UTC RFC 3339 with a `Z`
suffix and must not be more than five minutes in the future, and for each page
they must be strictly increasing. A status must be `null` or a whole number
from 100 to 599, a latency must be from 0 to the checker's 20 second timeout,
and `interval_seconds` must be a whole number from 60 to 86,400 that matches
`targets.json`.

## When the history is damaged

If `history.json` is missing, cannot be read or fails validation, the run
never starts afresh silently. It keeps the damaged file as
`history.damaged-<UTC timestamp>.json` on the `data` branch, starts a new
file whose `gaps` list names the reason, still records that run's checks, and
exits with a failure so that the workflow run shows as failed. A page's `gaps`
entry is also added when a target is removed, or when its URL or expected text
changes and its checks start afresh. A file that is missing therefore never
looks like a healthy one.

## Things to know about scheduled workflows

- **Delays and skipped runs.** GitHub sometimes delays a scheduled run, or
  skips one when its runners are busy. A slot with no check counts as not
  checked, never as answered, so a skipped run lowers the record's coverage
  and never raises its availability.
- **Runs started from the server.** In practice GitHub ran the schedule only
  one to three times a day. The demonstration's server therefore starts the
  workflow through `workflow_dispatch` at each quarter hour, using a token
  that can do nothing but start workflows in this repository. The schedule
  stays as a fallback. A started run checks the pages in exactly the same
  way, still from GitHub's hosted runners, so the server never measures
  itself. When the server is down, only the scheduled runs remain, and the
  thinner record is counted as missed checks.
- **Runs close together.** A started run and a scheduled run can land a few
  minutes apart. The workflow's concurrency group runs them one after the
  other, and the server's reader counts checks less than half an interval
  apart as one check, a failure winning, so a page is never counted twice.
- **Inactive repositories.** GitHub disables a scheduled workflow in a
  public repository after 60 days without repository activity. The workflow's
  own results now go to the `data` branch, and we have not confirmed that
  GitHub counts those commits as activity. A commit to `main` within 60 days
  is certain to count, and the workflow can be enabled again from the
  repository's Actions tab if it is ever disabled.
- **Commits.** The workflow commits as `Backbar <noreply@backbar.run>`, with
  only `contents: write` permission, and its actions are pinned by commit.

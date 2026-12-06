# Copilot: is the review request pending, and did it land?

Read by SKILL.md section 2 when the configured reviewer is Copilot. `<pr>`, `{owner}`/`{repo}`
are as in `github-api.md`.

`gh pr view <pr> --json reviewRequests` is **not a reliable source for a pending Copilot
request** — it has been observed returning empty while the bot's request was genuinely live
(confirmed via the REST endpoint below and the PR timeline). Use the REST endpoint instead
everywhere this skill needs to know whether Copilot's review request is still outstanding:

```bash
if RESULT=$(gh api repos/{owner}/{repo}/pulls/<pr>/requested_reviewers --jq '.users[].login'); then
  echo "$RESULT" | grep -qx 'copilot-pull-request-reviewer\[bot\]' && echo PENDING || echo NOT_PENDING
else
  echo "READ_FAILED"   # gh itself errored — retry the read, per SKILL.md's rule that a
                        # failed read is never evidence; do not treat this as "not pending"
fi
```

**Capture `gh api`'s own exit status before piping into `grep`, and never fall through past a
failed read.** A pending list that is legitimately empty (nobody outstanding) makes `gh api --jq`
print zero bytes and exit `0` — the *same* zero-byte output a failed call can also produce.
Piping the raw command straight into `grep -q <login>` loses the distinction: `grep` finds no
match either way, so its own exit code (`1`) can't tell "the call failed" from "the call
succeeded and nobody is pending." Nesting the membership test **inside** the `if`'s success
branch, as above, is what actually enforces the separation — an `||` handler that only prints
`READ_FAILED` without an `exit`/`return`/`continue` still falls through to the membership test
on the next line, emitting both `READ_FAILED` and `NOT_PENDING` with an overall zero exit status,
which is exactly the ambiguity this check exists to remove. With the `if`/`else` form, a non-zero
`gh api` exit can never reach the membership test at all — it always means retry, never a
verdict; a zero exit with `NOT_PENDING` is a legitimate, definite absence, distinct from an
unread state, and safe to treat as "check for a submitted review".

Bot login present (`PENDING`) → the request is live. `NOT_PENDING` → either it was never made,
or Copilot already submitted and was auto-removed — absence alone is ambiguous: also check for
a submitted review.

**On some repos this endpoint never lists Copilot at all**, so `NOT_PENDING` is its permanent
answer for a request that is genuinely live — and the reviewer-request POST's own 2xx response
body carries `"requested_reviewers": []` in the same case, with no error anywhere. A definite
`NOT_PENDING` is therefore **not** evidence the request failed, and never on its own grounds for
`not-configured`. The issues timeline is the surface that confirms it landed:

**Filter by the Copilot login and compare against a pre-trigger snapshot — presence alone is not
evidence.** A PR carries every `review_requested` event it has ever had, including a human
reviewer request (not a Copilot event at all) and any earlier Copilot round. A query that prints
any login from any time reports "the request landed" on a PR that has merely been reviewed
before, so a genuinely failed post skips its retry and polls with nothing live behind it.

```bash
# BEFORE the reviewer-request post — ids of Copilot review-request events that already exist
TL_SEEN=$(gh api --paginate --slurp "repos/{owner}/{repo}/issues/<pr>/timeline" \
  | jq -c '[.[][] | select(.event == "review_requested")
            | select(.requested_reviewer.login == "Copilot") | .id]')

# AFTER a post whose outcome is unknown — is there one that was not there before?
gh api --paginate --slurp "repos/{owner}/{repo}/issues/<pr>/timeline" \
  | jq "[.[][] | select(.event == \"review_requested\")
         | select(.requested_reviewer.login == \"Copilot\")
         | select(.id as \$i | $TL_SEEN | index(\$i) | not)] | length"
```

The login to match is `Copilot`, **not** `copilot-pull-request-reviewer[bot]` — matching only the
bot form finds nothing on a PR whose request is live. Non-zero → this attempt landed; poll, do
not re-request. Zero from a **definite** read → nothing landed; retry the post. Consult this
whenever the pending check and the submitted-review check both come back empty. Where no
usable event id is exposed, compare `created_at` against the pre-call UTC timestamp saved before
the trigger (SKILL.md section 2) — never bare presence.

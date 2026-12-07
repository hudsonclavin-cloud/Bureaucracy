#!/usr/bin/env bash
# What a firing of the update cycle does about this month's branch, and how it
# says so when a pull request cannot be opened. Called by
# .github/workflows/update_cycle.yml; tests/test_update_cycle.py runs every
# branch of it against a local bare repository acting as `origin` and a `gh`
# stub on PATH, so the decision table is executed and not only read.
#
#   update_cycle_guard.sh decide        Writes action=run|skip|notify, branch=... and
#                                       reason=... to $GITHUB_OUTPUT.
#       A firing that is not the schedule's (workflow_dispatch) always says run, on a branch of its
#       own name: a person's dispatch takes no part in the month's decision (the workflow's concurrency
#       group still makes it wait for a cycle that is running, and a running dispatch holds a scheduled
#       firing up), and it is how a person asks for a re-run of a month that has already been dealt with,
#       though a dispatch's record is not a scheduled cycle and does not count toward the three.
#       For a firing of the schedule the month's branch is update/scheduled-YYYY-MM, and, in this order:
#
#         pull request   branch on the   open issue    action
#         (any state)    remote          naming it
#         -------------  --------------  ------------  ------
#         yes            either          -             skip
#         no             yes             yes           skip
#         no             yes             no            notify
#         no             no              -             run
#
#       skip    somebody has been told and decided. A pull request of THIS repository (a fork's with the
#               same branch name does not count) whose head is the month's branch, in ANY state, settles
#               it, whether or not the branch is still on the remote: a person who closed that pull
#               request, or merged it, and deleted the branch has decided, and the cycle must not be run
#               again behind their back (announce would find the old pull request, say nothing and leave
#               a green run and an orphan branch). Or the branch is on the remote and an open issue
#               labelled update-cycle carries its marker.
#       notify  the branch is on the remote and neither a pull request nor an open issue names it: the
#               first firing pushed it and never announced it. The cycle is NOT run again; announce is.
#       run     no pull request of the month's branch and no branch on the remote: no cycle of the month
#               has pushed a result. Run the cycle.
#   update_cycle_guard.sh announce      $BRANCH is on the remote. Open the pull request; where
#                                       the repository forbids that, keep ONE issue open for
#                                       the branch (create it, or edit it and add a comment),
#                                       say so in the job summary and fail only when neither
#                                       worked. $BODY_FILE is the pull request's body, if any.
#   update_cycle_guard.sh check-exit N  Fails unless the cycle's exit code N is 0 (clean) or 3 (held).
#
# Environment: GH_TOKEN, GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_EVENT_NAME, GITHUB_RUN_ID,
# GITHUB_OUTPUT, GITHUB_STEP_SUMMARY, GITHUB_REPOSITORY_OWNER (the runner sets all of them);
# UPDATE_CYCLE_MONTH (YYYY-MM, tests only: overrides today's UTC month).
#
# A failed lookup stops the step with an error rather than guessing: an unreadable remote or an API
# that will not answer must never read as "nobody has been told" (a duplicate) or "somebody has"
# (a silence), and a red run is mail to whoever created the workflow or last edited its schedule, if their settings send it (by our
# reading of GitHub's notification pages, not observed here).

set -u

LABEL="update-cycle"
BASE="main"

say() { printf '%s\n' "$*"; }

summary() {
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
    printf '%s\n' "$@" >> "$GITHUB_STEP_SUMMARY"
  fi
  return 0
}

set_output() {
  if [ -n "${GITHUB_OUTPUT:-}" ]; then
    printf '%s=%s\n' "$1" "$2" >> "$GITHUB_OUTPUT"
  fi
  return 0
}

# A branch name goes into a jq program below, so it is restricted to what this job's own names use.
valid_branch() {
  case "$1" in
    "" | *[!A-Za-z0-9/_.-]*)
      say "::error::refusing the branch name '$1': only letters, digits and / _ . - are expected"
      return 1
      ;;
  esac
  return 0
}

scheduled_branch() { printf 'update/scheduled-%s' "${UPDATE_CYCLE_MONTH:-$(date -u +%Y-%m)}"; }

# The line that ties an issue to ONE branch. It is invisible when the issue is rendered.
marker_of() { printf '<!-- update-cycle-branch: %s -->' "$1"; }

compare_url() {
  printf '%s/%s/compare/%s...%s?expand=1' "${GITHUB_SERVER_URL:-https://github.com}" "${GITHUB_REPOSITORY:-OWNER/REPO}" "$BASE" "$1"
}

# The number of a pull request from THIS repository whose head is the branch, in any state: a closed
# one is a person's decision and is not undone. A pull request from a fork that happens to use the
# same branch name does not count.
pull_request_of() {
  gh pr list --head "$1" --state all --limit 100 --json number,isCrossRepository \
    --jq '[.[] | select(.isCrossRepository | not)] | .[0].number // empty'
}

# The number of the open issue, labelled update-cycle, whose body carries the branch's marker.
open_issue_of() {
  gh issue list --label "$LABEL" --state open --limit 100 --json number,body \
    --jq "[.[] | select(.body | contains(\"$(marker_of "$1")\"))] | .[0].number // empty"
}

decided() { # action branch reason
  say "update cycle guard: $1: $3"
  set_output action "$1"
  set_output branch "$2"
  set_output reason "$3"
  case "$1" in
    skip) summary "### Update cycle: nothing to do" "" "$3" ;;
    notify) summary "### Update cycle: not run again, announced instead" "" "$3" ;;
  esac
  return 0
}

cmd_decide() {
  local branch rc pr issue
  if [ "${GITHUB_EVENT_NAME:-}" != "schedule" ]; then
    branch="update/$(date -u +%Y-%m-%d)-${GITHUB_RUN_ID:-manual}"
    decided run "$branch" "started by ${GITHUB_EVENT_NAME:-hand}, not by the schedule: the month guard does not apply"
    return 0
  fi
  branch="$(scheduled_branch)"
  valid_branch "$branch" || return 1
  # Pull requests first: one of this repository's, in any state, settles the month whether or not its branch
  # is still on the remote (see the table above).
  pr="$(pull_request_of "$branch")" || {
    say "::error::could not list the pull requests of $branch (gh exited $?); not guessing whether one exists"
    return 1
  }
  if [ -n "$pr" ]; then
    decided skip "$branch" "pull request #$pr names $branch (any state, and whether or not the branch is still on the remote: a closed or merged one means a person was told and decided; a re-run needs a manual dispatch)"
    return 0
  fi
  # The full ref, so that a branch of another name ending the same way is never taken for this month's.
  git ls-remote --exit-code --heads origin "refs/heads/$branch" > /dev/null 2>&1
  rc=$?
  case "$rc" in
    0) ;;
    2)
      decided run "$branch" "this month's branch $branch is not on the remote and no pull request names it, so no cycle of the month has pushed a result"
      return 0
      ;;
    *)
      say "::error::could not ask the remote whether $branch exists (git ls-remote exited $rc)"
      return 1
      ;;
  esac
  issue="$(open_issue_of "$branch")" || {
    say "::error::could not list the open issues of $branch (gh exited $?); not guessing whether one exists"
    return 1
  }
  if [ -n "$issue" ]; then
    decided skip "$branch" "this month's cycle already pushed $branch, no pull request exists, and open issue #$issue has told a person so"
    return 0
  fi
  decided notify "$branch" "this month's cycle pushed $branch and neither a pull request nor an open issue names it: the first firing never announced it. The cycle is not run again; the pull request is retried, and an issue opened if that is refused"
  return 0
}

pr_body_of_a_retry() { # branch verdict month
  printf 'The update cycle of %s ran and pushed `%s`, and nothing opened a pull request for it. This one was opened by a later firing of the schedule; the cycle was not run again.\n\n' "$3" "$1"
  printf 'The verdict is the one in the branch'"'"'s last commit: %s.\n\n' "$2"
  printf 'The cycle'"'"'s report is `output/update_cycle_report.json` on the branch, the change history `docs/CHANGE_HISTORY.md` and the review queue `data/audit/review_queue.json`. '
  printf 'Merging this pull request is the publish step (GitHub Pages serves main). Hold mode: a person decides.\n'
}

issue_text() { # branch verdict month compare reason
  local scheduled=0
  case "$1" in update/scheduled-*) scheduled=1 ;; esac
  marker_of "$1"
  printf '\n'
  printf 'The update cycle of %s ran and pushed the branch `%s` (verdict: %s). No pull request could be opened for it, so nothing is waiting for review.\n\n' "$3" "$1" "$2"
  printf 'The refusal: `%s`\n\n' "$5"
  printf '**Open the pull request yourself:** %s\n\n' "$4"
  printf 'Merging it is the publish step; nothing here pushes to main.\n\n'
  printf 'To let the job open it next time: Settings > Actions > General > Workflow permissions > tick *Allow GitHub Actions to create and approve pull requests*. That is a repository setting; the job cannot change it.\n\n'
  if [ "$scheduled" = 1 ]; then
    printf 'While this issue is open, or once a pull request names the branch, a later scheduled firing of the month (the schedule fires on the 16th, 17th and 18th) does not run the cycle again. If you close this issue with no pull request open, the next firing opens it again.\n'
  fi
  if [ -n "${GITHUB_REPOSITORY_OWNER:-}" ]; then
    printf '\ncc @%s\n' "$GITHUB_REPOSITORY_OWNER"
  fi
}

# One open issue per branch: create it, or edit it and add a comment (by our reading of GitHub's notification pages,
# not observed here, an edit alone notifies nobody, and a comment does).
keep_one_issue_open() { # branch month verdict compare reason
  local title body n url
  title="Update cycle $2: $3 (no pull request could be opened)"
  body="$(mktemp)" || return 1
  issue_text "$1" "$3" "$2" "$4" "$5" > "$body"
  n="$(open_issue_of "$1")" || {
    say "::error::could not list the open issues of $1 (gh exited $?)"
    return 1
  }
  if [ -n "$n" ]; then
    gh issue edit "$n" --title "$title" --body-file "$body" || return 1
    gh issue comment "$n" --body "Refreshed $(date -u +%Y-%m-%d): the pull request for \`$1\` still could not be opened. Open it from $4" || return 1
    KEPT="issue #$n"
  else
    url="$(gh issue create --title "$title" --label "$LABEL" --body-file "$body")" \
      || url="$(gh issue create --title "$title" --body-file "$body")" \
      || return 1
    KEPT="$url"
  fi
  say "kept $KEPT open for $1"
  return 0
}

cmd_announce() {
  local branch="${BRANCH:-}" subject title verdict month compare body err url reason existing
  valid_branch "$branch" || return 1
  git fetch --quiet origin "+refs/heads/${branch}:refs/remotes/origin/${branch}" || {
    say "::error::cannot fetch $branch from the remote"
    return 1
  }
  subject="$(git log -1 --format=%s "refs/remotes/origin/${branch}")" || return 1
  month="$(printf '%s' "$branch" | grep -o '[0-9]\{4\}-[0-9][0-9]' | head -n 1)"
  # The branch's own commit subject is "Update cycle <date>: <verdict>"; it is the pull request's title too.
  verdict="${subject#*: }"
  [ -n "$verdict" ] || verdict="verdict not recorded"
  title="$subject"
  [ -n "$title" ] || title="Update cycle ${month}"
  compare="$(compare_url "$branch")"

  gh label create "$LABEL" --color 5319e7 --description "Opened by the scheduled update cycle" > /dev/null 2>&1 || true

  existing="$(pull_request_of "$branch")" || {
    say "::error::could not list the pull requests of $branch (gh exited $?)"
    return 1
  }
  if [ -n "$existing" ]; then
    say "pull request #$existing already names $branch; nothing to open"
    summary "### Pull request" "" "The branch \`$branch\` already has pull request #$existing."
    return 0
  fi

  body="${BODY_FILE:-}"
  if [ -z "$body" ] || [ ! -s "$body" ]; then
    body="$(mktemp)" || return 1
    pr_body_of_a_retry "$branch" "$verdict" "$month" > "$body"
  fi
  err="$(mktemp)" || return 1
  if url="$(gh pr create --title "$title" --body-file "$body" --base "$BASE" --head "$branch" --label "$LABEL" 2> "$err")" \
    || url="$(gh pr create --title "$title" --body-file "$body" --base "$BASE" --head "$branch" 2> "$err")"; then
    say "opened $url"
    summary "### Pull request opened" "" "$url"
    return 0
  fi

  cat "$err" >&2
  # The last line the refusal printed (backticks would end the code span it is quoted in).
  reason="$(grep -v '^[[:space:]]*$' "$err" | tail -n 1 | tr '`' "'")"
  [ -n "$reason" ] || reason="gh pr create failed without saying why"
  KEPT=""
  if keep_one_issue_open "$branch" "$month" "$verdict" "$compare" "$reason"; then
    say "::warning::Could not open the pull request for $branch ($reason). $KEPT says so. Open it from $compare"
    summary "### Pull request not opened" "" \
      "The branch \`$branch\` is pushed and \`gh pr create\` was refused: \`$reason\`" "" \
      "Open the pull request: $compare" "" \
      "A person has been told through $KEPT." "" \
      "To let the job do this itself, enable *Allow GitHub Actions to create and approve pull requests* under Settings > Actions > General > Workflow permissions."
    return 0
  fi
  say "::error::Could not open the pull request for $branch ($reason) and could not keep an issue open for it either. The branch is pushed; open the pull request from $compare"
  summary "### Pull request not opened, and nobody could be told" "" \
    "The branch \`$branch\` is pushed. \`gh pr create\` was refused (\`$reason\`) and no issue could be created or refreshed (does the job have \`issues: write\`?)." "" \
    "Open the pull request: $compare"
  return 1
}

cmd_check_exit() { # the cycle's exit code
  case "${1:-}" in
    0 | 3) return 0 ;;
  esac
  say "::error::the update cycle did not finish: its exit code was '${1:-none}' (0 is clean, 3 is held; anything else is a crash). Nothing is committed or pushed, so a later scheduled firing of the month finds no branch and runs the cycle again."
  summary "### Update cycle crashed" "" "The cycle's exit code was \`${1:-none}\` (0 is clean, 3 is held). Nothing was committed or pushed; the log is in the uploaded artifact."
  return 1
}

case "${1:-}" in
  decide) cmd_decide ;;
  announce) cmd_announce ;;
  check-exit) cmd_check_exit "${2:-}" ;;
  *)
    printf 'usage: %s decide | announce | check-exit CODE\n' "$0" >&2
    exit 2
    ;;
esac
exit $?

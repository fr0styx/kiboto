#!/bin/sh
# Waits until a job of this CI run has shared an artifact:
#
#   sh scripts/ci_wait_artifact.sh frontend-static "Frontend build & size budget"
#
# Lets a job do its own setup while another one still builds what it needs, instead of starting only
# after it. Fails as soon as that job ends without the artifact (failed, cancelled or skipped), and
# after KB_WAIT_MINUTES (default 10). Needs gh, GH_TOKEN with actions: read, GITHUB_REPOSITORY and
# GITHUB_RUN_ID (set in Actions). It asks every KB_WAIT_STEP seconds (default 4): a repository's
# workflows share 1,000 API calls an hour.
set -eu
NAME=${1:?artifact name}
JOB=${2:?job name}
API=repos/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID
T0=$(date +%s)
END=$((T0 + ${KB_WAIT_MINUTES:-10} * 60))

shared() { [ "$(gh api "$API/artifacts?name=$NAME" --jq '.total_count' 2>/dev/null || echo 0)" -gt 0 ] 2>/dev/null; }

n=0
while ! shared; do
  n=$((n + 1))
  if [ $((n % 3)) = 0 ]; then
    state=$(gh api "$API/jobs?per_page=100" --paginate --jq '.jobs[] | [.name, .status, (.conclusion // "")] | @tsv' 2>/dev/null |
      awk -F '\t' -v job="$JOB" '$1 == job { print $2, $3; exit }') || state=""
    case "$state" in
      completed*)
        # it may have shared it between the two questions
        shared && break
        echo "::error title=$JOB::ended ($state) without sharing $NAME"
        exit 1
        ;;
    esac
  fi
  if [ "$(date +%s)" -ge "$END" ]; then
    echo "::error title=$JOB::did not share $NAME in ${KB_WAIT_MINUTES:-10} minutes"
    exit 1
  fi
  sleep "${KB_WAIT_STEP:-4}"
done
echo "$NAME was ready after waiting $(($(date +%s) - T0)) s"

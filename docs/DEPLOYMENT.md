# Releasing the matchup app

The daily job updates match history. Thursday training chooses the version
called `best` in W&B. A release changes the web app itself. The release
job only reads Hopsworks and W&B. It never trains or changes the selection.

## Release from GitHub

1. Let **Checks** pass on the latest push to `main`. The repository owner
   opens **Actions → Deploy matchup app → Run workflow** and selects `main`.
2. Leave the box clear to test a preview and remove its URL. Select it
   to test a new preview and send traffic to that exact revision if it passes.
   Each run builds its own image. A preview has a temporary public URL
   and receives no share of normal traffic.
3. Read the run summary for the old and new Cloud Run revisions, image
   digest, match count and W&B version. Check any data age warning against
   the daily job and the latest completed tournaments.

The [workflow](../.github/workflows/deploy.yml) runs one release at a time.
Tests and preview checks are automatic. The manual start lets the owner
review the change first and avoids a release for every documentation edit.

## What must pass

- [Deployment](../scripts/deploy.py) records the revision receiving 100%
  of traffic. It stops on a split, existing preview tags or a stale commit.
  Docker pushes the Linux AMD64 inference image. Cloud Run uses its digest,
  so a later change to the image tag cannot substitute another build.
- [Verification](../scripts/check_serving.py) reads the feature view and
  W&B independently. It checks the homepage, Leader list, history, model
  version and a real prediction against the same calculation on the runner.
  Both the trees and Pair can be selected. A failed refresh stops the release.
  An older match date alone can mean no new tournament has finished.
- Each prediction creates a private record. The [service](../src/optcg/inference/service.py)
  waits for Cloud Storage to confirm the write before replying. The deploy
  account cannot read the bucket. An operator with read access can compare
  the forecast ID, probability, version and 12 inputs with the saved JSON.
- Before switching traffic, the job rechecks the commit and preview.
  After switching it repeats verification on the public URL. The two checks
  must agree on the history, date cutoff and model. Avoid releasing across
  midnight UTC or while a data or model update is in progress.

## Recovery

If a preview fails, the job removes its tag and leaves the old revision
serving. If the public check fails while the new revision serves traffic,
the job routes back to the previous serving revision. It refuses to overwrite
a different release. [Offline tests](../tests/test_deploy.py) cover these cases.

A cancelled runner or an outage can interrupt recovery. In Cloud Run, check
**Revisions** and the actual traffic split before retrying. If the failed
release still serves, use **Manage traffic** to restore the previous
revision from the run summary to 100%. Remove only the failed run's preview
tag. Verify the public page and use **Matchup training → check-serving**.

A model problem needs a separate fix. Restore a verified compatible
version as W&B `best`, then check a forecast after refresh. An app rollback
alone will still load the current W&B selection.

## Access for the existing service

- The [GitHub identity provider](https://cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines)
  checks the numeric owner, repository and actor IDs, the manual trigger,
  the workflow path and the main branch. The job requests a 20-minute
  Google access token. No Google key file is stored in GitHub.
- The deploy account can push to the app's Artifact Registry repository,
  read and update the existing Cloud Run service and act as its runtime
  account. It cannot change the service's access policy. Keep deployment
  access restricted because a deployed image runs with the app's permissions.
- The [Cloud Run service](https://cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration)
  already exists with its own runtime account, secret versions, startup
  check and storage settings. The workflow updates the image in place.
  These project-specific resources must exist before a first release.
  The verification step uses the existing training read credentials from
  GitHub Secrets. The daily upload key stays in the feature job.

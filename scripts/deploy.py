"""Release one tested image to the existing Cloud Run service from GitHub Actions."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from check_service import URL


SERVICE = "optcg-leader-matchup"
REGION = "europe-west6"
PUBLIC = URL.removesuffix("/health")


def report(message):
    print(message, flush=True)
    if path := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as summary:
            print(message + "\n", file=summary)


def cloud(operation, *args):
    command = ["gcloud", "run", "services", operation, SERVICE, "--region", REGION,
               "--project", "optcg-mlops-hs26", "--quiet", *args]
    return subprocess.check_output(command, text=True, timeout=300)


def state():
    # Only read the fields used below. Never print the service configuration.
    return json.loads(cloud("describe", "--format=json(metadata.generation,status.observedGeneration,"
                            "status.traffic,status.latestReadyRevisionName,status.latestCreatedRevisionName,"
                            "spec.template.spec.containers[0].image)"))


def serving(service):
    status = service["status"]
    if status["observedGeneration"] != service["metadata"]["generation"]:
        raise RuntimeError("A service change is still in progress")
    live = [row for row in status["traffic"] if row.get("percent", 0)]
    if len(live) != 1 or live[0]["percent"] != 100:
        raise RuntimeError("Unexpected traffic split. Check Cloud Run before deploying.")
    return live[0]["revisionName"]


def require_main():
    repo = os.environ["GITHUB_REPOSITORY"]
    head = subprocess.check_output(["gh", "api", f"repos/{repo}/commits/main", "--jq", ".sha"], text=True)
    if head.strip() != os.environ["GITHUB_SHA"]:
        raise RuntimeError("main has changed. Release the latest checked commit instead.")


def check(url):
    # Run the same check twice, against the preview and the actual public URL.
    with TemporaryDirectory() as folder:
        record = Path(folder) / "forecast.json"
        subprocess.run([sys.executable, "scripts/check_serving.py", "--url", url, "--predict",
                        "--record", record], check=True, timeout=240)
        forecast = json.loads(record.read_text())["response"]
        report(f"Verified {forecast['history_size']:,} matches, {forecast['model_kind']} "
               f"and version {forecast['model_version']}.")
        return forecast["revision"]  # Fingerprint of match history, cutoff and model.


def route(*args):
    cloud("update-traffic", *args, "--format=none")


def release(image, tag, promote):
    require_main()
    initial = state()
    previous = serving(initial)
    if len(initial["status"]["traffic"]) != 1:
        raise RuntimeError("Check existing traffic tags before starting another preview")
    report(f"Previous revision {previous}. Image {image}.")
    candidate = None
    try:
        cloud("update", "--image=" + image, "--no-traffic", "--tag=" + tag, "--format=none")
        preview = state()
        status = preview["status"]
        tagged, = (row for row in status["traffic"] if row.get("tag") == tag)
        revision = tagged["revisionName"]
        if (serving(preview) != previous or revision == previous or len(status["traffic"]) != 2
                or revision != status["latestReadyRevisionName"] or revision != status["latestCreatedRevisionName"]
                or preview["spec"]["template"]["spec"]["containers"][0]["image"] != image
                or not tagged["url"].startswith(f"https://{tag}---{SERVICE}-")):
            raise RuntimeError("The preview does not match the requested release")
        report(f"Testing {revision} with no share of normal traffic.")
        fingerprint = check(tagged["url"])
        require_main()
        if state() != preview:
            raise RuntimeError("Cloud Run changed during the check. Inspect before promoting.")
        if not promote:
            route("--remove-tags=" + tag)
            report(f"Preview passed. Traffic stays on {previous}.")
            return
        candidate = revision
        route("--to-revisions=" + revision + "=100", "--remove-tags=" + tag)
        if serving(state()) != revision or check(PUBLIC) != fingerprint:
            raise RuntimeError("Public traffic, match history or selected model changed")
        report(f"Released {revision}. Both forecasts used the same data and model.")
    except (Exception, KeyboardInterrupt):
        # A traffic command can succeed on the server and fail on the runner.
        current = state()
        active = serving(current)
        if candidate and active == candidate:
            route("--to-revisions=" + previous + "=100")
            if serving(state()) != previous:
                raise RuntimeError("Rollback needs manual attention in Cloud Run")
            report(f"Public check failed. Restored {previous}.")
        elif active == previous and any(t.get("tag") == tag for t in current["status"]["traffic"]):
            route("--remove-tags=" + tag)
            report(f"Removed failed preview. Traffic stays on {previous}.")
        else:
            report(f"Check Cloud Run. Current revision {active}. No traffic change attempted in recovery.")
        raise


if __name__ == "__main__":
    digest = os.environ["DIGEST"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("Expected the immutable digest from Docker push")
    release(os.environ["IMAGE"] + "@" + digest,
            f"check-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}",
            os.environ["PROMOTE"] == "true")

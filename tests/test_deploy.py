"""Exercise release decisions offline. No command can reach GitHub or Cloud Run."""

from pathlib import Path
from unittest.mock import Mock, call

import pytest


IMAGE = "registry/app@sha256:" + "a" * 64
TAG = "check-42-1"
URL = f"https://{TAG}---optcg-leader-matchup-123.europe-west6.run.app"
REMOVE = "--remove-tags=" + TAG
PROMOTE = call("--to-revisions=new=100", REMOVE)
RESTORE = call("--to-revisions=live=100")


def service(active="live", *, preview=False):
    # A previous failed release can be newer than the revision serving traffic.
    latest = "new" if preview else "unused"
    rows = [{"revisionName": active, "percent": 100}]
    if preview:
        rows.append({"tag": TAG, "revisionName": latest, "url": URL})
    return {
        "metadata": {"generation": 7},
        "status": {"observedGeneration": 7, "traffic": rows,
                   "latestCreatedRevisionName": latest, "latestReadyRevisionName": latest},
        "spec": {"template": {"spec": {"containers": [{"image": IMAGE}]}}},
    }


@pytest.fixture
def deploy(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import deploy

    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    for name in ("cloud", "state", "route", "require_main", "check"):
        monkeypatch.setattr(deploy, name, Mock())
    return deploy


@pytest.mark.parametrize("promote", [False, True])
def test_preview_gets_no_traffic_until_explicit_promotion(deploy, promote):
    preview = service(preview=True)
    deploy.state.side_effect = [service(), preview, preview, service("new")]
    deploy.check.return_value = "same history and model"
    deploy.release(IMAGE, TAG, promote)
    deploy.cloud.assert_called_once_with("update", "--image=" + IMAGE, "--no-traffic",
                                         "--tag=" + TAG, "--format=none")
    assert deploy.check.call_args_list == ([call(URL), call(deploy.PUBLIC)] if promote else [call(URL)])
    assert deploy.route.call_args_list == ([PROMOTE] if promote else [call(REMOVE)])


def test_split_traffic_stops_before_any_update(deploy):
    state = service()
    state["status"]["traffic"] = [{"revisionName": rev, "percent": 50} for rev in ("a", "b")]
    deploy.state.return_value = state
    with pytest.raises(RuntimeError, match="split"):
        deploy.release(IMAGE, TAG, True)
    deploy.cloud.assert_not_called()
    deploy.route.assert_not_called()


@pytest.mark.parametrize("failure", ["preview", "main moved", "service changed", "wrong image"])
def test_preview_failure_only_removes_its_tag(deploy, failure):
    preview, later = service(preview=True), service(preview=True)
    if failure == "preview":
        deploy.check.side_effect = RuntimeError("forecast failed")
    elif failure == "main moved":
        deploy.require_main.side_effect = [None, RuntimeError("main moved")]
    elif failure == "service changed":
        later["metadata"]["generation"] = later["status"]["observedGeneration"] = 8
    else:
        preview["spec"]["template"]["spec"]["containers"][0]["image"] = "different"
    deploy.state.side_effect = [service(), preview, later, later]
    with pytest.raises(RuntimeError):
        deploy.release(IMAGE, TAG, True)
    deploy.route.assert_called_once_with(REMOVE)
    if failure == "wrong image":
        deploy.check.assert_not_called()


@pytest.mark.parametrize("failure", ["public check", "different snapshot", "lost traffic response"])
def test_rollback_uses_original_traffic_even_if_switch_command_raised(deploy, failure):
    preview = service(preview=True)
    after = [service("new"), service("new"), service()]
    if failure == "lost traffic response":
        deploy.route.side_effect = [RuntimeError("connection lost after switch"), None]
        after = [service("new"), service()]
    else:
        deploy.check.side_effect = ["before", RuntimeError("failed") if failure == "public check" else "after"]
    deploy.state.side_effect = [service(), preview, preview, *after]
    with pytest.raises(RuntimeError) as error:
        deploy.release(IMAGE, TAG, True)
    assert "manual attention" not in str(error.value)
    assert deploy.route.call_args_list == [PROMOTE, RESTORE]


def test_recovery_does_not_override_an_unrelated_release(deploy):
    preview = service(preview=True)
    deploy.state.side_effect = [service(), preview, preview, service("new"), service("someone-else")]
    deploy.check.side_effect = ["before", RuntimeError("failed")]
    with pytest.raises(RuntimeError, match="failed"):
        deploy.release(IMAGE, TAG, True)
    assert deploy.route.call_args_list == [PROMOTE]

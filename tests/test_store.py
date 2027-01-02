import pandas as pd
import pytest

from optcg.features.store import connect, verify_saved


def test_non_interactive_run_fails_clearly_without_a_key(monkeypatch):
    monkeypatch.delenv("HOPSWORKS_API_KEY", raising=False)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(ValueError, match="HOPSWORKS_API_KEY"):
        connect()


def test_storage_check_accepts_reordered_rows_and_rejects_changed_values():
    expected = pd.DataFrame({
        "tournament_id": ["event", "event"], "phase": [1, 1],
        "round": [1, 1], "table": [1, 2], "label": [1, 0],
        "leader_1_win_rate": [0.6, 0.4],
        "feature_date": pd.to_datetime(["2025-08-25", "2025-08-25"], utc=True),
    })
    verify_saved(expected, expected.iloc[::-1].copy())
    changed = expected.copy()
    changed.loc[0, "leader_1_win_rate"] = 0.9
    with pytest.raises(AssertionError):
        verify_saved(expected, changed)
    with pytest.raises(ValueError, match="duplicate"):
        verify_saved(expected, pd.concat([expected, expected.iloc[:1]]))


def test_storage_check_compares_instants_across_timestamp_units():
    expected = pd.DataFrame({
        "tournament_id": ["event"], "phase": [1], "round": [1], "table": [1],
        "feature_date": pd.to_datetime(["2026-01-01"], utc=True).astype("datetime64[us, UTC]"),
    })
    saved = expected.copy()
    saved["feature_date"] = saved["feature_date"].astype("datetime64[ns, UTC]")
    verify_saved(expected, saved)
    saved["feature_date"] += pd.Timedelta(nanoseconds=1)
    with pytest.raises(AssertionError):
        verify_saved(expected, saved)


@pytest.mark.parametrize("problem", ["empty", "missing", "duplicate"])
def test_invalid_match_keys_stop_before_contacting_store(problem):
    from unittest.mock import Mock
    from optcg.features.store import publish_frame

    project = Mock()
    frame = pd.DataFrame({"tournament_id": ["event"], "phase": [1], "round": [1], "table": [1]})
    if problem == "empty":
        frame = frame.iloc[:0]
    elif problem == "missing":
        frame.loc[0, "table"] = None
    else:
        frame = pd.concat([frame, frame], ignore_index=True)
    with pytest.raises(ValueError, match="complete key"):
        publish_frame(project, frame)
    project.get_feature_store.assert_not_called()


@pytest.mark.parametrize("wrapped, status, code, message", [
    (True, 401, 320014, "expired"),
    (False, 401, "320014", "expired"),
    (True, 401, 123, "denied access"),
    (False, 403, 456, "denied access"),
])
@pytest.mark.parametrize("workflow, secret", [("Daily features", "HOPSWORKS_DAILY_API_KEY"),
                                              ("Matchup training", "HOPSWORKS_API_KEY")])
def test_login_diagnoses_access_errors_without_exposing_server_body(monkeypatch, wrapped, status, code,
                                                                    message, workflow, secret):
    import traceback
    import hopsworks
    from hopsworks.client.exceptions import ProjectException, RestAPIError
    from unittest.mock import Mock

    response = Mock(status_code=status, content=b"sensitive response")
    response.json.return_value = {"errorCode": code}
    error = RestAPIError("https://example.invalid", response)

    def login(**kwargs):
        if wrapped:
            raise ProjectException("Could not find project") from error
        raise error

    monkeypatch.setenv("HOPSWORKS_API_KEY", "dummy-private-value")
    monkeypatch.setenv("GITHUB_WORKFLOW", workflow)
    monkeypatch.setattr(hopsworks, "login", login)
    with pytest.raises(RuntimeError, match=message) as caught:
        connect()
    rendered = "".join(traceback.format_exception(caught.value))
    assert secret in rendered
    assert "sensitive response" not in rendered
    assert "dummy-private-value" not in rendered
    assert "Could not find project" not in rendered
    assert ("expired" in str(caught.value)) == (str(code) == "320014")


def test_other_login_failures_are_not_reported_as_expiry(monkeypatch):
    import hopsworks
    from hopsworks.client.exceptions import ProjectException
    from unittest.mock import Mock

    monkeypatch.setenv("HOPSWORKS_API_KEY", "dummy")
    for error in [ProjectException("missing project"), TimeoutError("network timeout")]:
        monkeypatch.setattr(hopsworks, "login", Mock(side_effect=error))
        with pytest.raises(type(error)) as caught:
            connect()
        assert caught.value is error

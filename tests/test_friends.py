"""Tests for the friend endpoints (reading another account via the friends feature)."""

import json
from unittest.mock import patch

import pytest

from renpho.cli import main
from renpho.client import RenphoAPIError, RenphoClient
from renpho.constants import ENDPOINTS, FRIEND_TREND_PARAMS
from renpho.crypto import aes_decrypt, encrypt_request


def _encrypted(data):
    return {"code": 101, "msg": "success", "data": encrypt_request(data)["encryptData"]}


def _client():
    client = RenphoClient("a@b.com", "p")
    client.token = "tok"
    client.user_id = 42
    return client


def _payload(call):
    """Decrypt the body passed to a mocked ``_post`` call."""
    return json.loads(aes_decrypt(call.args[1]["encryptData"]))


class TestGetFriends:
    def test_returns_list_and_sends_own_user_id(self):
        client = _client()
        friends = [{"userId": "7", "accountName": "Main"}]
        with patch.object(client, "_post", return_value=_encrypted({"list": friends})) as post:
            assert client.get_friends() == friends
        assert post.call_args.args[0] == ENDPOINTS["friends"]
        assert _payload(post.call_args) == {"userId": "42", "pageNum": 1, "pageSize": 50}

    def test_no_friends(self):
        client = _client()
        with patch.object(client, "_post", return_value=_encrypted({"list": []})):
            assert client.get_friends() == []

    def test_empty_data(self):
        client = _client()
        with patch.object(client, "_post", return_value={"code": 101, "msg": "success", "data": None}):
            assert client.get_friends() == []

    def test_logs_in_when_needed(self):
        client = RenphoClient("a@b.com", "p")

        def fake_login():
            client.token, client.user_id = "tok", 42

        with patch.object(client, "login", side_effect=fake_login) as login, \
             patch.object(client, "_post", return_value=_encrypted({"list": []})):
            client.get_friends()
        login.assert_called_once()

    def test_api_error_raises(self):
        client = _client()
        with patch.object(client, "_post", return_value={"code": 500, "msg": "nope"}):
            with pytest.raises(RenphoAPIError):
                client.get_friends()


class TestTimeZoneHeader:
    """measure/has and trendV2 return HTTP 400 without a signed timeZone header."""

    @pytest.mark.parametrize("tz, header", [(0, "+0"), (2, "+2"), (-5, "-5")])
    def test_trend_sends_signed_header_and_int_payload(self, tz, header):
        client = _client()
        with patch.object(client, "_post", return_value=_encrypted({"list": []})) as post:
            client.get_friend_trend("7", "weight", time_zone=tz)
        assert post.call_args.kwargs["extra_headers"] == {"timeZone": header}
        assert _payload(post.call_args)["timeZone"] == tz

    def test_measure_days_sends_header(self):
        client = _client()
        with patch.object(client, "_post", return_value=_encrypted([])) as post:
            client.get_friend_measure_days("7", time_zone=1)
        assert post.call_args.args[0] == ENDPOINTS["friend_measure_days"]
        assert post.call_args.kwargs["extra_headers"] == {"timeZone": "+1"}
        assert _payload(post.call_args) == {"rhFriendIds": "7", "timeZone": 1}

    def test_defaults_to_local_offset(self):
        client = _client()
        with patch.object(RenphoClient, "local_utc_offset_hours", return_value=3), \
             patch.object(client, "_post", return_value=_encrypted({"list": []})) as post:
            client.get_friend_trend("7")
        assert post.call_args.kwargs["extra_headers"] == {"timeZone": "+3"}


class TestGetFriendTrend:
    def test_payload(self):
        client = _client()
        with patch.object(client, "_post", return_value=_encrypted({"list": []})) as post:
            client.get_friend_trend("7", "bodyfat", time_type="WEEK", end_time=1700000000, time_zone=0)
        assert post.call_args.args[0] == ENDPOINTS["friend_trend"]
        assert _payload(post.call_args) == {
            "rhFriendId": "7", "timeZone": 0, "param": "bodyfat",
            "sourceDataType": "", "timeType": "WEEK", "endTime": 1700000000,
        }

    def test_returns_points(self):
        client = _client()
        points = [{"groupDay": "2026-11-01", "timeStamp": 1, "value": 80.0}]
        with patch.object(client, "_post", return_value=_encrypted({"list": points})):
            assert client.get_friend_trend("7", time_zone=0) == points


class TestGetFriendSummary:
    def test_payload(self):
        client = _client()
        with patch.object(client, "_post", return_value=_encrypted({"avg": 80})) as post:
            assert client.get_friend_summary("7", "water") == {"avg": 80}
        assert post.call_args.args[0] == ENDPOINTS["friend_summary"]
        assert _payload(post.call_args) == {"rhFriendId": "7", "param": "water"}


class TestGetFriendMeasurements:
    def test_merges_params_by_day_newest_first(self):
        client = _client()
        trends = {
            "weight": [
                {"groupDay": "2026-11-01", "timeStamp": 100, "value": 80.0},
                {"groupDay": "2026-11-02", "timeStamp": 200, "value": 79.5},
            ],
            "bodyfat": [{"groupDay": "2026-11-02", "timeStamp": 200, "value": 20.1}],
        }
        with patch.object(client, "get_friend_trend", side_effect=lambda fid, p, **kw: trends.get(p, [])):
            records = client.get_friend_measurements("7", params=("weight", "bodyfat"), time_zone=0)
        assert records == [
            {"day": "2026-11-02", "timeStamp": 200, "weight": 79.5, "bodyfat": 20.1},
            {"day": "2026-11-01", "timeStamp": 100, "weight": 80.0},
        ]

    def test_drops_zero_and_missing_values(self):
        client = _client()
        points = [
            {"groupDay": "2026-11-01", "timeStamp": 100, "value": 0},
            {"groupDay": "2026-11-02", "timeStamp": 200, "value": None},
            {"groupDay": None, "timeStamp": 300, "value": 80.0},
        ]
        with patch.object(client, "get_friend_trend", return_value=points):
            assert client.get_friend_measurements("7", params=("weight",), time_zone=0) == []

    def test_one_call_per_param_by_default(self):
        client = _client()
        with patch.object(client, "get_friend_trend", return_value=[]) as trend:
            client.get_friend_measurements("7", time_zone=0)
        assert [c.args[1] for c in trend.call_args_list] == list(FRIEND_TREND_PARAMS)


DAY = 86400
NOW = 1_800_000_000


def _history(days, every=1, value=80.0, unit=1):
    """Daily points for the last *days* days, one every *every* days."""
    return [
        {"groupDay": f"d{n:03d}", "timeStamp": (NOW - n * DAY) * unit, "value": value}
        for n in range(0, days, every)
    ]


class FakeTrend:
    """trendV2 as reported in #14: the *cap* newest points up to endTime.

    The cap applies per call whatever the span, so a parameter measured every
    day reaches back less far than one measured on some days only.
    """

    def __init__(self, history, cap=5, unit=1):
        self.history = history
        self.cap = cap
        self.unit = unit
        self.calls = []

    def __call__(self, friend_id, param, *, time_type, end_time, time_zone):
        self.calls.append((param, end_time))
        limit = end_time * self.unit if end_time else float("inf")
        points = [p for p in self.history.get(param, []) if p["timeStamp"] <= limit]
        return sorted(points, key=lambda p: p["timeStamp"], reverse=True)[: self.cap]


class TestFriendMeasurementsPaging:
    """trendV2 windows differ per parameter (#14), so short ones get paged."""

    def _run(self, fake, **kwargs):
        client = _client()
        with patch.object(client, "get_friend_trend", side_effect=fake):
            return client.get_friend_measurements(
                "7", params=tuple(fake.history), time_zone=0, **kwargs
            )

    def test_pages_weight_back_to_the_oldest_body_composition_day(self):
        # weight daily, bodyfat every 4th day: one call each reaches day 4
        # and day 16 respectively.
        fake = FakeTrend({"weight": _history(60), "bodyfat": _history(60, every=4, value=20.0)})
        records = self._run(fake)
        assert [r["day"] for r in records] == [f"d{n:03d}" for n in range(17)]
        assert all("weight" in r for r in records)
        assert [r["day"] for r in records if "bodyfat" in r] == [
            f"d{n:03d}" for n in range(0, 17, 4)
        ]
        # weight: first call plus pages ending before d004, d009, d014.
        assert [c for c in fake.calls if c[0] == "weight"] == [
            ("weight", 0),
            ("weight", NOW - 4 * DAY - 1),
            ("weight", NOW - 9 * DAY - 1),
            ("weight", NOW - 14 * DAY - 1),
        ]
        assert [c for c in fake.calls if c[0] == "bodyfat"] == [("bodyfat", 0)]

    def test_since_pages_every_param_back_that_far(self):
        fake = FakeTrend({"weight": _history(60), "bodyfat": _history(60, every=4, value=20.0)})
        records = self._run(fake, since=NOW - 30 * DAY)
        assert [r["day"] for r in records] == [f"d{n:03d}" for n in range(31)]
        assert [r["day"] for r in records if "bodyfat" in r] == [
            f"d{n:03d}" for n in range(0, 31, 4)
        ]

    def test_max_pages_trims_to_the_days_every_param_covers(self):
        fake = FakeTrend({"weight": _history(60), "bodyfat": _history(60, every=4, value=20.0)})
        records = self._run(fake, max_pages=2)
        # weight reached d009 in two calls; older bodyfat days are dropped.
        assert [r["day"] for r in records] == [f"d{n:03d}" for n in range(10)]
        assert all("weight" in r for r in records)

    def test_keeps_older_days_when_a_param_has_no_older_data(self):
        # weight only exists for 3 days; bodyfat goes back further.
        fake = FakeTrend({"weight": _history(3), "bodyfat": _history(60, every=4, value=20.0)})
        records = self._run(fake)
        assert [r["day"] for r in records] == ["d000", "d001", "d002", "d004", "d008", "d012", "d016"]
        assert [r["day"] for r in records if "weight" in r] == ["d000", "d001", "d002"]

    def test_stops_when_the_server_ignores_end_time(self):
        trends = {"weight": _history(5), "bodyfat": _history(20, every=4, value=20.0)}
        client = _client()
        with patch.object(
            client, "get_friend_trend", side_effect=lambda fid, p, **kw: trends[p]
        ) as trend:
            records = client.get_friend_measurements("7", params=tuple(trends), time_zone=0)
        assert trend.call_count == 3  # one extra weight call, then it gives up
        # Same as before paging existed: weight d000-d004 plus older bodyfat.
        assert [r["day"] for r in records] == [
            "d000", "d001", "d002", "d003", "d004", "d008", "d012", "d016",
        ]

    def test_boundary_day_repeated_by_the_server_does_not_loop(self):
        fake = FakeTrend({"weight": _history(60), "bodyfat": _history(60, every=4, value=20.0)})

        def rounding(friend_id, param, *, time_type, end_time, time_zone):
            # Round endTime up to the next whole day, as a server might.
            end = end_time + DAY if end_time else 0
            return fake(friend_id, param, time_type=time_type, end_time=end, time_zone=time_zone)

        client = _client()
        with patch.object(client, "get_friend_trend", side_effect=rounding):
            records = client.get_friend_measurements(
                "7", params=("weight", "bodyfat"), time_zone=0
            )
        assert [r["day"] for r in records] == [f"d{n:03d}" for n in range(17)]
        assert all("weight" in r for r in records)

    def test_millisecond_timestamps_are_paged_in_seconds(self):
        history = {
            "weight": _history(60, unit=1000),
            "bodyfat": _history(60, every=4, value=20.0, unit=1000),
        }
        fake = FakeTrend(history, unit=1000)
        records = self._run(fake)
        assert len(records) == 17
        assert ("weight", NOW - 4 * DAY - 1) in fake.calls


class TestCliFriendMode:
    def test_writes_friend_daily_files_and_skips_device_discovery(self, tmp_path, monkeypatch):
        monkeypatch.setenv("RENPHO_EMAIL", "a@b.com")
        monkeypatch.setenv("RENPHO_PASSWORD", "p")
        monkeypatch.setenv("RENPHO_FRIEND_ID", "7")
        monkeypatch.setenv("RENPHO_OUTPUT_DIR", str(tmp_path))
        records = [{"day": "2026-11-02", "timeStamp": 200, "weight": 79.5}]
        with patch.object(RenphoClient, "login"), \
             patch.object(RenphoClient, "get_data_counts") as device_info, \
             patch.object(RenphoClient, "get_friend_measurements", return_value=records):
            main()
        device_info.assert_not_called()
        assert json.loads((tmp_path / "friend_daily.json").read_text()) == records
        assert (tmp_path / "friend_daily.csv").read_text().startswith("day,timeStamp,weight")

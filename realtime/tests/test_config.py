"""Relations between config constants that must hold whatever their values are, and the
settings that are parsed from the environment."""

import pytest

from app import config

# Phones send a point every 2-3 s.
FASTEST_PHONE_INTERVAL_S = 2
SLOWEST_PHONE_INTERVAL_S = 3


def test_jump_filter_recovers_before_the_reaper_takes_the_driver_offline():
    assert config.LOCATION_JUMP_RESET_S < config.DRIVER_SILENCE_S


def test_clock_model_resets_before_the_reaper_takes_the_driver_offline():
    # The reset happens on the point after LOCATION_CLOCK_RESET_AFTER rejections.
    points_until_reset = config.LOCATION_CLOCK_RESET_AFTER + 1

    assert points_until_reset * SLOWEST_PHONE_INTERVAL_S < config.DRIVER_SILENCE_S


def test_throttle_lets_every_phone_point_through():
    assert config.LOCATION_MIN_INTERVAL_S < FASTEST_PHONE_INTERVAL_S


def test_service_area_is_not_empty():
    area = config.SERVICE_AREA

    assert area.min_lat < area.max_lat
    assert area.min_lon < area.max_lon


def test_map_pages_get_snapshots_well_within_the_idle_timeout():
    # The page pings on its own, but a snapshot interval this long would look dead.
    assert config.DISPATCHER_SNAPSHOT_INTERVAL_S < config.WS_IDLE_TIMEOUT_S


def test_snapshot_loop_may_finish_a_tick_waiting_on_redis_before_it_is_cancelled():
    assert config.DISPATCHER_STOP_TIMEOUT_S > config.REDIS_SOCKET_TIMEOUT_S


def test_a_page_may_miss_one_snapshot_before_it_is_closed_as_too_slow():
    assert config.WS_SEND_TIMEOUT_S >= 2 * config.DISPATCHER_SNAPSHOT_INTERVAL_S


def test_client_that_sends_too_many_messages_is_told_so_before_it_is_cut_off():
    messages_until_1008 = config.WS_MSG_BURST + config.WS_RATE_LIMIT_CLOSE_AFTER

    assert config.WS_FRAME_BURST > messages_until_1008
    assert config.WS_FRAME_RATE_PER_S > config.WS_MSG_RATE_PER_S


class TestJwtPublicKeyPaths:
    @pytest.mark.parametrize(
        ("value", "paths"),
        [
            ("/keys/a.pem", ("/keys/a.pem",)),
            ("/keys/a.pem,/keys/b.pem", ("/keys/a.pem", "/keys/b.pem")),
            (" /keys/a.pem , /keys/b.pem ", ("/keys/a.pem", "/keys/b.pem")),
            ("/keys/a.pem,", ("/keys/a.pem",)),
            ("", ()),
            (" , ", ()),
        ],
        ids=["one", "two", "spaces", "trailing comma", "empty", "only separators"],
    )
    def test_is_a_comma_separated_list(self, monkeypatch, reload_config, value, paths):
        monkeypatch.setenv("JWT_PUBLIC_KEY_PATHS", value)

        assert reload_config().JWT_PUBLIC_KEY_PATHS == paths

    def test_config_loads_without_it(self, monkeypatch, reload_config):
        # The dispatcher process shares the config but gets no keys.
        monkeypatch.delenv("JWT_PUBLIC_KEY_PATHS", raising=False)

        assert reload_config().JWT_PUBLIC_KEY_PATHS == ()

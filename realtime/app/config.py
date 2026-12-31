import os
from typing import NamedTuple

REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

# Connections per process. Redis runs commands one at a time, so more connections do
# not add throughput; they only let a burst queue up in Redis instead of in the pool.
# A command waits up to REDIS_POOL_TIMEOUT_S for a free connection, then fails like
# any Redis error (in the gateway the WebSocket closes with 1011): a Redis that busy
# is not healthy.
REDIS_MAX_CONNECTIONS = 100
REDIS_POOL_TIMEOUT_S = 2.0

# Connecting and each command; without it a hung (not down) Redis blocks forever.
REDIS_SOCKET_TIMEOUT_S = 2.0

# --- Authentication ---
# Dev tokens ("dev:driver:42") carry no signature, so anyone could be any user.
# They are accepted only with DEV_AUTH=1, which only the dev docker-compose sets.
# Exactly "1": any other value, a typo included, leaves them off.
DEV_AUTH = os.environ.get("DEV_AUTH") == "1"

# PEM files with the public keys of Django's access tokens, separated by commas: one,
# or two while keys are being rotated. Only the paths: the files are read by the gateway
# at startup (app/keys.py), as the dispatcher process shares this config but has no keys.
JWT_PUBLIC_KEY_PATHS = tuple(
    path.strip() for path in os.environ.get("JWT_PUBLIC_KEY_PATHS", "").split(",") if path.strip()
)

# Who issues the tokens and for whom. Keep in sync with SIMPLE_JWT in
# core/config/settings/base.py: with another value every token is refused.
JWT_ISSUER = "rideflow-core"
JWT_AUDIENCE = "rideflow"

# How far apart the clocks of the two services may drift: a token is accepted this much
# before its iat and after its exp.
JWT_LEEWAY_S = 10

# --- OSRM (routes along Chernivtsi streets) ---
OSRM_URL = os.environ.get("OSRM_URL", "http://osrm:5000")

# Budget for one whole request (connect + response), not per network phase.
OSRM_TIMEOUT_S = 2

# OSRM knows speed limits but not traffic; real city trips take ~30% longer.
OSRM_DURATION_FACTOR = 1.3

# A point is snapped to the nearest road within this radius; farther away it is
# treated as "not near a road" instead of being dragged to some distant street.
OSRM_SNAP_RADIUS_M = 200

# osrm-routed's default --max-table-size: sources + destinations per /table request.
OSRM_TABLE_MAX_POINTS = 100

# Circuit breaker: after this many "unavailable" errors in a row, stop calling OSRM
# for OSRM_BREAKER_RESET_S seconds and fail fast, then let one probe request through.
OSRM_BREAKER_FAILURES = 5
OSRM_BREAKER_RESET_S = 30


# --- WebSocket ---
# The client must send {"type": "auth"} within this time after connecting (spec 12.1).
WS_AUTH_TIMEOUT_S = 5

# A connection with no message for this long is closed (4000). Clients ping every
# ~20 s; dead TCP connections are also dropped by uvicorn's protocol-level pings.
WS_IDLE_TIMEOUT_S = 45

# The largest message is auth: its JWT carries the user's name, up to 300 characters,
# and a non-ASCII one is written as \uXXXX (an emoji as two of them), then in base64.
# Measured: 744 bytes with an ordinary Latin name, 3137 with 300 Cyrillic letters, 5545
# with 300 emoji. A limit below that would lock such users out: clients do not
# reconnect after 1009. Everything else is well under 1 KB. Keep in sync with
# --ws-max-size in docker-compose.yml, docker-compose.loadtest.yml and the Dockerfile.
#
# The limit is per message, after decompression, and uvicorn queues every message of a
# read before the app sees the first one. With permessage-deflate 32 bytes become 8192,
# so clients that never authenticated could take gigabytes (measured: 200 connections
# sending up to 256 KB each killed a 2 GB container). Hence --ws-per-message-deflate
# false in the same three places. The price: a map snapshot of 1000 drivers goes out as
# ~112 KB, not ~16 KB.
WS_MAX_MESSAGE_BYTES = 8192

# A client that does not take a message within this time is closed as too slow (1013)
# and reconnects with backoff. The largest message is a snapshot for a map page: on a
# link too slow for ~100 KB in 5 s the page would only fall further behind. At least two
# snapshot intervals, so one slow moment is forgiven.
WS_SEND_TIMEOUT_S = 5

# Closing such a connection gets this long: a socket that takes no data will not take
# the close frame either (the client then sees a drop, not 1013), and the session must
# end anyway.
WS_CLOSE_TIMEOUT_S = 1

# Token bucket per connection, for every message: a phone needs ~0.5/s (a point every
# 2-3 s plus pings), so 2/s with bursts of 10 never touches a sane client.
WS_MSG_RATE_PER_S = 2
WS_MSG_BURST = 10

# This many messages refused in a row is a broken or hostile client: close with 1008.
WS_RATE_LIMIT_CLOSE_AFTER = 20

# At most one rate_limited error per this interval: the answer to a flood must not
# become a flood itself.
WS_RATE_LIMIT_ERROR_INTERVAL_S = 1.0

# A second bucket below the app, for frames of every type (app/ws/protocol.py): pings and
# continuation frames never reach the bucket above. A sane client sends about one frame
# per second. The burst leaves room for WS_MSG_BURST + WS_RATE_LIMIT_CLOSE_AFTER quick
# messages, so a merely broken client is still told why (1008); one that sends more frames
# than this is cut off without a close frame.
WS_FRAME_RATE_PER_S = 10
WS_FRAME_BURST = 64

# Bytes parsed at a time, i.e. what a flood can cost before it is noticed: at most 85
# frames, as the smallest frame of a client is 6 bytes.
WS_PARSE_SLICE_BYTES = 512

# At most one log line about dropped connections per this interval: an attacker
# reconnects faster than anyone reads. ws_frame_floods_total counts them all.
WS_FRAME_FLOOD_LOG_INTERVAL_S = 10


# --- Driver locations ---
class BoundingBox(NamedTuple):
    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float


# Chernivtsi with its outskirts, edges included. A point outside is still accepted (the
# driver is alive), but the driver is not offered orders until they are back inside.
SERVICE_AREA = BoundingBox(min_lat=48.22, min_lon=25.80, max_lat=48.36, max_lon=26.08)

# Phones send a point every 2-3 s. More than one per second adds no information, only
# Redis writes, so extra points are dropped before any other check.
LOCATION_MIN_INTERVAL_S = 1.0

# A point that took this much longer to arrive than the connection's fastest point was
# recorded earlier (e.g. buffered in a tunnel) and no longer shows where the car is.
LOCATION_MAX_AGE_S = 10

# Faster than any car in the city: such a move between two points is GPS noise.
LOCATION_MAX_SPEED_KMH = 150

# After this long without an accepted point the previous one says nothing about the
# next, so the speed check is skipped. Must stay below DRIVER_SILENCE_S: a driver whose
# GPS really jumped has to recover before the reaper takes them offline.
LOCATION_JUMP_RESET_S = 15

# After this many points in a row rejected as stale or out of order, the connection's
# clock model is assumed wrong (the phone's clock was set back) and starts over.
LOCATION_CLOCK_RESET_AFTER = 5

# --- Drivers ---
# Car classes; each has its own GEO set of drivers who can be offered an order.
TARIFFS = ("economy", "comfort")

# A driver online without an accepted point for this long is taken offline by the reaper.
DRIVER_SILENCE_S = 30

# The state of an offline driver is kept this long for a quick return (last position),
# then expires so drivers who left for good do not pile up in Redis.
OFFLINE_STATE_TTL_S = 24 * 60 * 60

# --- Dispatcher process ---
# The reaper looks for silent drivers this often, so a driver is taken offline
# DRIVER_SILENCE_S to DRIVER_SILENCE_S + REAPER_INTERVAL_S after their last point.
REAPER_INTERVAL_S = 10

# Silent drivers fetched per Redis query; a pass repeats it until none are left, so a
# mass disconnect (e.g. a gateway restart) is cleared in one pass without one huge reply.
REAPER_BATCH = 500

# Prometheus metrics of the dispatcher. Not published outside the Docker network.
DISPATCHER_METRICS_PORT = 8002

# --- Dispatcher map ---
# (The map page of dispatchers and admins, served by the gateway; not the dispatcher
# process above.)
# Driver states read per pipeline round trip for a snapshot. Each reply is parsed in
# one go on the event loop the drivers' points also need, so batches are small: 1000
# drivers take 10 round trips of ~0.1 ms of Redis each, and no stretch of parsing
# holds the loop for long (about 1 ms, measured with hiredis). The HMGET replies stay
# small however big the city; the id listing before them is one reply of all ids
# (~1000 short members, negligible; page it with ZRANGE ... LIMIT if that grows).
SNAPSHOT_READ_BATCH = 100

# A full snapshot of the city goes to every map page this often (spec 12.7): smooth
# enough for cars that move a few metres a second, and the page interpolates between.
DISPATCHER_SNAPSHOT_INTERVAL_S = 2

# On shutdown, the snapshot loop gets this long to finish its tick, then it is
# cancelled: enough for a Redis read that hits REDIS_SOCKET_TIMEOUT_S once; a tick
# stuck longer (several slow batches) is cut short, which is what the cancel is for.
#
# It starts after uvicorn has waited for the connections to close: 3 s at most
# (--timeout-graceful-shutdown in docker-compose.yml, docker-compose.loadtest.yml and
# the Dockerfile). Healthy clients are gone at once, but one that stopped reading would
# hold the server for as long as its TCP connection lives. The two together must stay
# under the 10 s after which Docker kills the container (stop_grace_period in
# docker-compose.yml: set there, because Docker's own default is not 10 s everywhere).
DISPATCHER_STOP_TIMEOUT_S = 5

# Map pages (WebSocket connections of dispatchers and admins together) per gateway
# process. A handful of people with a few tabs each fit easily; more is a leak or abuse,
# and every page costs a ~100 KB send per snapshot. Above it a new page is closed with
# 1013.
DISPATCHER_MAX_CONNECTIONS = 50

# While snapshots keep failing (e.g. Redis is down), a WARNING at most this often:
# one failure per tick would flood the log. Recovery is logged once at INFO.
DISPATCHER_FAILURE_LOG_INTERVAL_S = 30

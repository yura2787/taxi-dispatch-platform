"""A record of the commands a test's Redis client sends, plain or in pipelines.

Server-side statistics (INFO commandstats) would be the obvious tool, but they count
every client of the Redis server, and in dev the dispatcher process keeps reaping on
DB 0 while the tests run. The record is taken on the client instead.

Covered: plain commands (Lua scripts come as EVALSHA) and executed pipelines. Not
covered, as nothing in realtime uses them: WATCH on a pipeline and pub/sub.
"""

import pytest
from redis.asyncio import Redis


class RedisSpy:
    def __init__(self) -> None:
        # Every command sent, in order: "ZRANGE", "HMGET", "EVALSHA", ...
        self.commands: list[str] = []
        # The commands of each pipeline that was executed, one list per pipeline.
        self.pipelines: list[list[str]] = []


def spy_on(redis: Redis, monkeypatch: pytest.MonkeyPatch) -> RedisSpy:
    """Start recording the commands `redis` sends (Lua scripts come as EVALSHA)."""
    spy = RedisSpy()
    execute_command = redis.execute_command
    pipeline = redis.pipeline

    async def recorded_command(*args, **options):
        spy.commands.append(_name(args[0]))
        return await execute_command(*args, **options)

    def recorded_pipeline(*args, **kwargs):
        pipe = pipeline(*args, **kwargs)
        execute = pipe.execute

        async def recorded_execute(*execute_args, **execute_kwargs):
            names = [_name(command[0]) for command, _ in pipe.command_stack]
            spy.pipelines.append(names)
            spy.commands.extend(names)
            return await execute(*execute_args, **execute_kwargs)

        pipe.execute = recorded_execute
        return pipe

    monkeypatch.setattr(redis, "execute_command", recorded_command)
    monkeypatch.setattr(redis, "pipeline", recorded_pipeline)
    return spy


def _name(command: str | bytes) -> str:
    return (command.decode() if isinstance(command, bytes) else command).upper()


# What reading for the dispatcher map may send: no write, no TTL change, no PUBLISH.
READ_COMMANDS = frozenset({"ZRANGE", "ZCARD", "HMGET"})

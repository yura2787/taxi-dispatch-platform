"""Waiting for what other tasks do, and finding the tasks a test left behind."""

import asyncio
from collections.abc import Callable


async def until(condition: Callable[[], bool]) -> None:
    """Yield to the event loop until the condition holds (or fail after 1 s)."""
    async with asyncio.timeout(1):
        while not condition():
            await asyncio.sleep(0)


def tasks_left_since(tasks: set[asyncio.Task]) -> list[asyncio.Task]:
    """Tasks started since `tasks` that are still running (e.g. a session's receive)."""
    current = asyncio.current_task()
    return [task for task in asyncio.all_tasks() - tasks if task is not current]

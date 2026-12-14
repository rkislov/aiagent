import asyncio


class RunCancelled(PermissionError):
    def __init__(self):
        super().__init__('Запуск остановлен')


async def until_stopped(operation, stopped):
    """Cancel the I/O in this worker and wait for its connection to close."""
    if stopped():
        raise RunCancelled()

    async def watch():
        while not stopped():
            await asyncio.sleep(.2)

    work = asyncio.create_task(operation())
    cancellation = asyncio.create_task(watch())
    try:
        await asyncio.wait((work, cancellation), return_when=asyncio.FIRST_COMPLETED)
        if cancellation.done() or stopped():
            raise RunCancelled()
        return work.result()
    finally:
        for task in (work, cancellation):
            task.cancel()
        await asyncio.gather(work, cancellation, return_exceptions=True)

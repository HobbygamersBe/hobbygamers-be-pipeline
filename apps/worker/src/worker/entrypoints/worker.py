"""Worker-startpunt: registreert alle workflows en start de worker.

Het platform (managed deployment) injecteert SERVER_URL, DEPLOYMENT_NAME en de
service-account-token; de SDK leest die automatisch.
"""

import asyncio

import mistralai.workflows as workflows

from worker.workflows.pogo_events import PogoEventPipeline


async def main() -> None:
    await workflows.run_worker([PogoEventPipeline])


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
import argparse
import uuid
import os

from application import RuntimeApplication
from global_context import init_global_context


async def main():
    """
    python main.py \
    --worker-name worker-001 \
    --groups shenyang hohhot \
    --env local
    :return:
    """
    parser = argparse.ArgumentParser(description="CloudConvection-Runtime")
    parser.add_argument("--env", choices=["local", "dev", "tst", "prod"], default=None, help="Runtime environment")
    parser.add_argument("--worker-name", type=str, required=True, help="Unique worker name")
    parser.add_argument("--groups", type=str, nargs="+", required=True, help="Worker groups to subscribe to")
    args = parser.parse_args()

    env = args.env or os.getenv("CONVEC_ENV", "local")
    worker_name = args.worker_name
    consumer_name = f"{worker_name}-{uuid.uuid4().hex[:8]}"
    groups = args.groups or []

    g_ctx = init_global_context(
        env=env,
        worker_name=worker_name,
        consumer_name=consumer_name,
        groups=groups
    )
    app = RuntimeApplication(g_ctx=g_ctx)

    try:
        from orm.models.task import Worker
        from orm.dbtools import new_session
        with new_session(Worker) as session:
            worker = session.query(Worker).filter(
                Worker.name == worker_name,
                Worker.deleted_at.is_(None),
            ).first()
        if worker is None:
            raise RuntimeError(f"No worker {worker_name} found in registry")
        # if not set(groups).issubset(worker.groups or ()):
        #     raise RuntimeError(f"Input groups {groups} are not within registered groups {worker.groups}")

        await app.start()

    finally:
        try:
            await app.stop()
        finally:
            g_ctx.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Runtime shutdown completed.")

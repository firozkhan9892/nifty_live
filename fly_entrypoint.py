import asyncio, os, logging, sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("entrypoint")

PORT = int(os.environ.get("PORT", 8080))

async def run():
    from aiohttp import web
    app_web = web.Application()
    async def ok(request):
        return web.Response(text="ok")
    app_web.router.add_get("/", ok)
    runner = web.AppRunner(app_web)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"Server on {PORT}")

    from main import main as bot_main
    bot_task = asyncio.create_task(bot_main())
    await bot_task

if __name__ == "__main__":
    asyncio.run(run())

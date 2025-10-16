from workers.outbox_pusher import main as pusher_main
import asyncio
asyncio.run(pusher_main())
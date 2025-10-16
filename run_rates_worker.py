from workers.rates_worker import loop as rates_main
import asyncio
asyncio.run(rates_main())
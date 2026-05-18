from __future__ import annotations

import asyncio

from reviewer_bot.bot import ReviewerBot, build_services
from reviewer_bot.config import apply_proxy_environment, get_settings
from reviewer_bot.logging import configure_logging


async def async_main() -> None:
    settings = get_settings()
    apply_proxy_environment(settings)
    configure_logging(
        settings.log_level,
        log_dir=settings.log_dir,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
    )
    services = build_services(settings)
    bot = ReviewerBot(services=services)
    try:
        await bot.start(settings.discord_token)
    finally:
        if not bot.is_closed():
            await bot.close()


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()

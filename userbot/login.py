import asyncio

from pyrogram import Client

from userbot.config import UserbotSettings


async def main() -> None:
    settings = UserbotSettings()
    async with Client(
        "login",
        api_id=settings.api_id,
        api_hash=settings.api_hash.get_secret_value(),
        phone_number=settings.phone or None,
        in_memory=True,
    ) as client:
        me = await client.get_me()
        session = await client.export_session_string()
    print(f"Logged in as {me.first_name} (@{me.username}, id={me.id})")
    print("Put this into .env as USERBOT_SESSION (keep it secret):")
    print(session)


if __name__ == "__main__":
    asyncio.run(main())

import asyncio
import logging
from datetime import datetime

import discord
from discord import AllowedMentions
from discord.ext import commands
from discord.ext.commands import Bot, Context
from humanize import precisedelta
from pytz import timezone
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload
from sqlalchemy_utils import ScalarListException

import utils.utils
from config import CONFIG
from models import SessionLocal, db_session
from models.reminder import Reminder
from utils import get_database_user, get_name_string, parse_time, user_is_irc_bot

LONG_HELP_TEXT = """
Add reminders for yourself or remove the last one you added.
"""
SHORT_HELP_TEXT = """Add or remove reminders."""


async def reminder_check(bot: Bot):
    await bot.wait_until_ready()
    while not bot.is_closed():
        try:
            await deliver_due_reminders(bot)
        except SQLAlchemyError:
            logging.exception("Reminder db operation failed, retrying next poll")
        await asyncio.sleep(CONFIG.REMINDER_SEARCH_INTERVAL)


async def deliver_due_reminders(bot: Bot):
    with SessionLocal() as session:
        reminders = (
            session.query(Reminder)
            .options(joinedload(Reminder.user))
            .filter(Reminder.trigger_at <= datetime.now(), Reminder.triggered.is_(False))
            .all()
        )

    for r in reminders:
        if r.irc_name:
            display_name = r.irc_name
        else:
            display_name = f"<@{r.user.user_uid}>"
        channel = bot.get_channel(r.playback_channel_id)
        message = f"Reminding {display_name}: " + r.reminder_content
        if not channel:
            continue
        try:
            await channel.send(message)
        except discord.DiscordException:
            pass

        # persist reminders independently
        with SessionLocal.begin() as session:
            reminder = session.get(Reminder, r.id)
            if reminder is not None:
                reminder.triggered = True


class Reminders(commands.Cog):
    def __init__(self, bot: Bot):
        self.bot = bot
        self._reminder_task = self.bot.loop.create_task(reminder_check(self.bot))

    def cog_unload(self):
        self._reminder_task.cancel()

    @commands.hybrid_group(help=LONG_HELP_TEXT, brief=SHORT_HELP_TEXT)
    async def reminder(self, ctx: Context):
        if not ctx.invoked_subcommand:
            await ctx.send("Subcommand not found.")

    @reminder.command(
        help="Add a reminder, when can be absolute or relative, but place in quotes if multiple words."
    )
    async def add(self, ctx: Context, when: str, *, reminder_content: str):
        trigger_time = parse_time(when)
        display_name = get_name_string(ctx.message)
        if user_is_irc_bot(ctx):
            author_id, irc_n = 1, display_name
        else:
            author_id, irc_n = get_database_user(ctx.author).id, None

        new_reminder = Reminder(
            user_id=author_id,
            reminder_content=reminder_content,
            trigger_at=trigger_time,
            triggered=False,
            playback_channel_id=ctx.message.channel.id,
            irc_name=irc_n,
        )

        result = self.add_base(new_reminder)
        await ctx.send(**result)

    def add_base(self, reminder):
        now = datetime.now(timezone("Europe/London"))
        if not reminder.trigger_at:
            return {
                "content": "I just flat out did not understand what you meant with that time"
            }
            # thanks carl bot for this lovely error message :)
        elif reminder.trigger_at < now:
            return {"content": "That time is in the past."}

        db_session.add(reminder)
        try:
            db_session.commit()
            gran = precisedelta(CONFIG.REMINDER_SEARCH_INTERVAL, minimum_unit="seconds")
            return {
                "content": f"Reminder {reminder.id} prepared for <t:{int(reminder.trigger_at.timestamp())}:R> (granularity is {gran})."
            }
        except (ScalarListException, SQLAlchemyError) as e:
            db_session.rollback()
            logging.exception(e)
            return {"content": "Something went wrong with the database"}

    @reminder.command()
    async def edit(
        self,
        ctx: Context,
        reminder_id: int,
        *,
        new_time: str = None,
        new_content: str = None,
    ):
        """
        Edits a reminder specified via id.
        The id is found through !reminder list
        """
        result = db_session.query(Reminder).where(Reminder.id == reminder_id).first()
        author_id = utils.get_database_user(ctx.author).id

        if result and result.user_id == author_id:
            if new_time:
                new_time = parse_time(new_time)
                if not new_time:
                    return await ctx.send(
                        "I just flat out did not understand what you meant with that time"
                    )
                if new_time < datetime.now(timezone("Europe/London")):
                    return await ctx.send("That time is in the past.")
                result.trigger_at = new_time
            if new_content:
                result.reminder_content = new_content
            db_session.commit()
            await ctx.send("Reminder edited!")
        else:
            await ctx.send("I couldn't edit the reminder you asked for")

    @reminder.command()
    async def list(self, ctx: Context):
        """
        Lists all your reminders upcoming
        """
        author = utils.get_database_user(ctx.author)
        reminders = (
            db_session.query(Reminder)
            .filter(
                Reminder.trigger_at >= datetime.now(),
                Reminder.triggered.is_(False),
                Reminder.user_id == author.id,
            )
            .all()
        )

        msg_text = ["**Your Upcoming Reminders**"]
        for r in reminders:
            id = r.id
            if r.irc_name:
                author_name = r.irc_name
            else:
                author_name = self.bot.get_user(r.user.user_uid).mention
            time = r.trigger_at
            loc = r.playback_channel_id
            preview = r.reminder_content.split("\n")[0]

            msg_text.append(
                f"**{id}: in <#{loc}> <t:{int(time.timestamp())}:R> by {author_name}**\n\t{preview}\n"
            )
        for text in utils.utils.split_into_messages(msg_text):
            await ctx.send(text, allowed_mentions=AllowedMentions.none())

    @reminder.command()
    async def remove(self, ctx: Context, reminder_id: int):
        """
        Removes a reminder specified via id.
        The id is found through !reminder list
        """

        result = db_session.query(Reminder).where(Reminder.id == reminder_id).first()
        author_id = utils.get_database_user(ctx.author).id

        if result and result.user_id == author_id:
            db_session.delete(result)
            db_session.commit()
            await ctx.send("Reminder deleted!")
        else:
            await ctx.send("I couldn't delete the reminder you asked for")

    @reminder.command()
    async def clear(self, ctx: Context):
        """
        Removes all your reminders.
        """
        author = utils.get_database_user(ctx.author)
        reminders = (
            db_session.query(Reminder)
            .filter(Reminder.user_id == author.id)
            .delete(synchronize_session=False)
        )
        db_session.commit()
        await ctx.send(f"Deleted {reminders} reminders.")


async def setup(bot: Bot):
    await bot.add_cog(Reminders(bot))

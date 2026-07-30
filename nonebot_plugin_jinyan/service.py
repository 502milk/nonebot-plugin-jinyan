import asyncio
import math
import re
import time
from typing import Iterable

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot
from nonebot.adapters.onebot.v11.exception import ActionFailed

from .config import Config
from .store import JsonStore, MuteRecord

LOG_LEVEL_ORDER = {
    "TRACE": 0,
    "DEBUG": 1,
    "INFO": 2,
    "SUCCESS": 3,
    "WARNING": 4,
    "ERROR": 5,
    "CRITICAL": 6,
}

MAX_MUTE_SECONDS = 30 * 24 * 60 * 60

UNIT_SECONDS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "秒": 1,
    "秒钟": 1,
    "m": 60,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "分": 60,
    "分钟": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "时": 3600,
    "小时": 3600,
    "d": 86400,
    "day": 86400,
    "days": 86400,
    "天": 86400,
    "日": 86400,
    "w": 604800,
    "wk": 604800,
    "wks": 604800,
    "week": 604800,
    "weeks": 604800,
    "周": 604800,
    "星期": 604800,
    "礼拜": 604800,
}

SEGMENT_RE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z\u4e00-\u9fa5]+)?")


def parse_duration(duration_text: str) -> int:
    text = duration_text.strip()
    if not text:
        raise ValueError("缺少禁言时长")
    total_seconds = 0
    cursor = 0
    while cursor < len(text):
        match = SEGMENT_RE.match(text, cursor)
        if not match:
            raise ValueError(f"无法识别的时长片段: {text[cursor:]}")
        value = float(match.group(1))
        unit = (match.group(2) or "秒").lower()
        multiplier = UNIT_SECONDS.get(unit)
        if multiplier is None:
            raise ValueError(f"不支持的时间单位: {match.group(2)}")
        total_seconds += int(value * multiplier)
        cursor = match.end()
    if total_seconds <= 0:
        raise ValueError("禁言时长必须大于 0")
    return total_seconds


class MuteService:
    def __init__(self, config: Config):
        self.config = config
        self.store = JsonStore(config.data_path)
        self._watch_task: asyncio.Task | None = None

    def _log(self, level: str, message: str, *args: object) -> None:
        current = LOG_LEVEL_ORDER.get(self.config.log_level, LOG_LEVEL_ORDER["INFO"])
        target = LOG_LEVEL_ORDER.get(level.upper(), LOG_LEVEL_ORDER["INFO"])
        if target >= current:
            logger.log(level.upper(), message, *args)

    async def startup(self) -> None:
        await self.store.load()
        if self._watch_task is None or self._watch_task.done():
            self._watch_task = asyncio.create_task(self._watch_loop())

    async def shutdown(self) -> None:
        if self._watch_task is None:
            return
        self._watch_task.cancel()
        try:
            await self._watch_task
        except asyncio.CancelledError:
            pass
        self._watch_task = None

    async def mute_member(self, bot: Bot, group_id: int, user_id: int, duration_seconds: int) -> MuteRecord:
        now = time.time()
        chunk_seconds = min(MAX_MUTE_SECONDS, max(duration_seconds, 1))
        record = MuteRecord(
            group_id=group_id,
            user_id=user_id,
            expire_at=now + duration_seconds,
            chunk_end_at=now + chunk_seconds,
            requested_seconds=duration_seconds,
            last_chunk_seconds=chunk_seconds,
            created_at=now,
            updated_at=now,
        )
        await self._set_group_ban(bot, record, chunk_seconds)
        await self.store.upsert(record)
        return record

    async def unmute_member(self, bot: Bot, group_id: int, user_id: int) -> None:
        await bot.call_api(
            "set_group_ban",
            group_id=group_id,
            user_id=user_id,
            duration=0,
        )
        await self.store.delete(group_id, user_id)

    async def sync_user(self, bot: Bot, group_id: int, user_id: int) -> None:
        record = await self.store.get(group_id, user_id)
        if record is None:
            return
        await self._ensure_record_state(bot, record)

    async def sync_group(self, bot: Bot, group_id: int) -> None:
        records = await self.store.list_group_records(group_id)
        for record in records:
            await self._ensure_record_state(bot, record)

    async def sync_all(self) -> None:
        records = await self.store.list_records()
        if not records:
            return
        bots = [bot for bot in get_bots().values() if isinstance(bot, Bot)]
        if not bots:
            return
        for record in records:
            await self._sync_with_any_bot(record, bots)

    async def _sync_with_any_bot(self, record: MuteRecord, bots: Iterable[Bot]) -> None:
        for bot in bots:
            try:
                await self._renew_if_due(bot, record)
                return
            except ActionFailed:
                continue
            except Exception as exc:
                self._log("WARNING", "同步失败 group={} user={} error={}", record.group_id, record.user_id, exc)
                return

    async def _watch_loop(self) -> None:
        await asyncio.sleep(3)
        while True:
            try:
                await self.sync_all()
            except Exception as exc:
                self._log("WARNING", "观测循环异常 error={}", exc)
            await asyncio.sleep(max(self.config.jinyan_check_interval, 10))

    async def _renew_if_due(self, bot: Bot, record: MuteRecord) -> None:
        now = time.time()
        remaining_total = max(int(math.ceil(record.expire_at - now)), 0)
        if remaining_total <= 0:
            await self.store.delete(record.group_id, record.user_id)
            return

        if record.expected_chunk_remaining(now) > self.config.jinyan_mute_tolerance:
            return

        next_chunk = min(MAX_MUTE_SECONDS, remaining_total)
        await self._set_group_ban(bot, record, next_chunk)
        await self.store.upsert(record)

    async def _ensure_record_state(self, bot: Bot, record: MuteRecord) -> None:
        now = time.time()
        remaining_total = max(int(math.ceil(record.expire_at - now)), 0)
        if remaining_total <= 0:
            await self.store.delete(record.group_id, record.user_id)
            return

        member_info = await bot.call_api(
            "get_group_member_info",
            group_id=record.group_id,
            user_id=record.user_id,
            no_cache=True,
        )
        actual_remaining = max(int(member_info.get("shut_up_timestamp", 0) - now), 0)
        expected_current_remaining = min(record.expected_chunk_remaining(now), remaining_total)

        if actual_remaining + self.config.jinyan_mute_tolerance < expected_current_remaining:
            next_chunk = min(MAX_MUTE_SECONDS, remaining_total)
            await self._set_group_ban(bot, record, next_chunk)
            await self.store.upsert(record)
            return

        if actual_remaining > expected_current_remaining + self.config.jinyan_mute_tolerance:
            record.chunk_end_at = now + min(actual_remaining, remaining_total, MAX_MUTE_SECONDS)
            record.last_chunk_seconds = min(actual_remaining, MAX_MUTE_SECONDS)
            record.updated_at = now
            await self.store.upsert(record)

    async def _set_group_ban(self, bot: Bot, record: MuteRecord, duration_seconds: int) -> None:
        duration_seconds = max(min(int(duration_seconds), MAX_MUTE_SECONDS), 1)
        await bot.call_api(
            "set_group_ban",
            group_id=record.group_id,
            user_id=record.user_id,
            duration=duration_seconds,
        )
        now = time.time()
        record.chunk_end_at = now + duration_seconds
        record.last_chunk_seconds = duration_seconds
        record.updated_at = now
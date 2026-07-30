import re
from typing import Literal

from nonebot import get_driver, logger, on_message, on_notice
from nonebot.adapters.onebot.v11 import Bot, Event, GroupMessageEvent, Message, NoticeEvent
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.matcher import Matcher
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

from .config import Config, load_config
from .service import MuteService, parse_duration

__plugin_meta__ = PluginMetadata(
    name="群禁言观测插件",
    description="支持 @用户禁言、@用户解禁、全体禁言/解禁、超 30 天观测续期与 JSON 持久化",
    usage="@用户 禁言 1天2小时 | @用户 解禁 | 全体禁言 | 全体解禁",
    type="application",
    supported_adapters={"~onebot.v11"},
    config=Config,
)

config = load_config()
service = MuteService(config)

BAN_TEXT_RE = re.compile(r"^禁言\s+(.+)$", re.IGNORECASE)
UNBAN_TEXT_RE = re.compile(r"^(?:解禁|解除禁言|取消禁言)$", re.IGNORECASE)
WHOLE_BAN_COMMANDS = {"全体禁言", "全员禁言"}
WHOLE_UNBAN_COMMANDS = {"全体解禁", "全员解禁", "解除全体禁言"}
NOTICE_TYPES = {"group_increase", "group_ban", "group_decrease", "group_admin"}
NOTICE_SUB_TYPES = {"approve", "invite"}


def _log(level: str, message: str, *args: object) -> None:
    if logger.level(config.log_level).no <= logger.level(level).no:
        logger.log(level, message, *args)


def _is_superuser(bot: Bot, user_id: int) -> bool:
    superusers = getattr(bot.config, "superusers", set())
    return str(user_id) in {str(item) for item in superusers}


def _can_manage(bot: Bot, event: GroupMessageEvent) -> bool:
    if config.jinyan_allow_superuser and _is_superuser(bot, event.user_id):
        return True
    role = getattr(event.sender, "role", None)
    if config.jinyan_allow_group_owner and role == "owner":
        return True
    if config.jinyan_allow_group_admin and role == "admin":
        return True
    return False


def _extract_target_user(message: Message) -> int | None:
    for segment in message:
        if segment.type != "at":
            continue
        qq = segment.data.get("qq")
        if not qq or qq == "all":
            continue
        try:
            return int(qq)
        except ValueError:
            return None
    return None


def _parse_group_command(message: Message) -> tuple[Literal["ban", "unban", "whole_ban", "whole_unban"], int | None, int | None] | None:
    plain_text = message.extract_plain_text().strip()
    if plain_text in WHOLE_BAN_COMMANDS:
        return "whole_ban", None, None
    if plain_text in WHOLE_UNBAN_COMMANDS:
        return "whole_unban", None, None

    target_user_id = _extract_target_user(message)
    if target_user_id is None:
        return None

    if UNBAN_TEXT_RE.match(plain_text):
        return "unban", target_user_id, None

    match = BAN_TEXT_RE.match(plain_text)
    if not match:
        return None
    duration_seconds = parse_duration(match.group(1))
    return "ban", target_user_id, duration_seconds


async def _is_group_command(event: Event) -> bool:
    if not isinstance(event, GroupMessageEvent):
        return False
    try:
        return _parse_group_command(event.message) is not None
    except ValueError:
        return True


async def _is_relevant_group_notice(event: Event) -> bool:
    if not isinstance(event, NoticeEvent):
        return False
    if getattr(event, "group_id", None) is None:
        return False
    notice_type = getattr(event, "notice_type", "")
    sub_type = getattr(event, "sub_type", "")
    return notice_type in NOTICE_TYPES or sub_type in NOTICE_SUB_TYPES


group_command = on_message(Rule(_is_group_command), priority=20, block=False)
group_notice = on_notice(Rule(_is_relevant_group_notice), priority=20, block=False)


@group_command.handle()
async def handle_group_command(bot: Bot, event: Event, matcher: Matcher) -> None:
    if not isinstance(event, GroupMessageEvent):
        return

    try:
        parsed = _parse_group_command(event.message)
    except ValueError:
        await matcher.finish()

    if parsed is None:
        return

    if not _can_manage(bot, event):
        await matcher.finish()

    action, target_user_id, duration_seconds = parsed
    try:
        if action == "whole_ban":
            await bot.call_api("set_group_whole_ban", group_id=event.group_id, enable=True)
            await matcher.finish()

        if action == "whole_unban":
            await bot.call_api("set_group_whole_ban", group_id=event.group_id, enable=False)
            await matcher.finish()

        assert target_user_id is not None
        if action == "unban":
            await service.unmute_member(bot, event.group_id, target_user_id)
            await matcher.finish()

        assert duration_seconds is not None
        await service.mute_member(bot, event.group_id, target_user_id, duration_seconds)
        await matcher.finish()
    except ActionFailed as exc:
        _log(
            "WARNING",
            "群禁言命令失败 group={} user={} action={} error={}",
            event.group_id,
            target_user_id,
            action,
            exc,
        )
        await matcher.finish()


@group_notice.handle()
async def handle_group_notice(bot: Bot, event: Event) -> None:
    if not isinstance(event, NoticeEvent):
        return
    group_id = getattr(event, "group_id", None)
    if group_id is None:
        return

    notice_type = getattr(event, "notice_type", "")
    sub_type = getattr(event, "sub_type", "")
    user_id = getattr(event, "user_id", None)

    if notice_type == "group_increase" and user_id is not None:
        await service.sync_user(bot, group_id, user_id)
        return

    if notice_type == "group_ban" and sub_type == "lift_ban" and user_id is not None:
        await service.sync_user(bot, group_id, user_id)
        return

    if notice_type == "group_decrease":
        await service.sync_group(bot, group_id)
        return

    if sub_type in {"approve", "invite"}:
        await service.sync_group(bot, group_id)


driver = get_driver()


@driver.on_startup
async def startup_plugin() -> None:
    await service.startup()
    _log("INFO", "nonebot_plugin_jinyan started data={}", config.data_path)


@driver.on_shutdown
async def shutdown_plugin() -> None:
    await service.shutdown()
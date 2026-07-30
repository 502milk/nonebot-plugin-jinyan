from pathlib import Path

from nonebot import get_driver
from pydantic import BaseModel


class Config(BaseModel):
    jinyan_data_file: str = "data/nonebot_plugin_jinyan/mutes.json"
    jinyan_allow_superuser: bool = True
    jinyan_allow_group_admin: bool = True
    jinyan_allow_group_owner: bool = True
    jinyan_check_interval: int = 60
    jinyan_mute_tolerance: int = 90
    jinyan_log_level: str = "INFO"

    @property
    def log_level(self) -> str:
        level = self.jinyan_log_level.upper()
        return level if level in {"TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"} else "INFO"

    @property
    def data_path(self) -> Path:
        path = Path(self.jinyan_data_file).expanduser()
        if path.is_absolute():
            return path
        return Path.cwd() / path


def load_config() -> Config:
    driver = get_driver()
    raw_config = (
        driver.config.model_dump()
        if hasattr(driver.config, "model_dump")
        else driver.config.dict()
    )
    if hasattr(Config, "model_validate"):
        return Config.model_validate(raw_config)
    return Config.parse_obj(raw_config)
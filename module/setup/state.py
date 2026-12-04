"""首次启动资源检查、免责声明确认和首次配置向导状态。"""
import hashlib

from module.settings_registry import SETTINGS, Scope


def disclaimer_accepted(config):
    accepted = config.get_value("disclaimer_accepted")
    if isinstance(accepted, bool):
        return accepted
    # 旧版先保存 auto_update 作为确认状态，系统级标记写入失败时仍可运行。
    return config.get_value("auto_update") is True


def sponsor_resource_valid(install):
    sponsor = install / "assets" / "app" / "images" / "sponsor.jpg"
    try:
        with sponsor.open("rb") as image:
            digest = hashlib.file_digest(image, lambda: hashlib.md5(usedforsecurity=False))
    except OSError:
        return False
    return digest.hexdigest() == "34681acdeb55ebe4c8b3b247aa7384f3"


def untouched(config):
    defaults = config._account_defaults
    return all(config.config.get(key) == defaults.get(key)
               for item in SETTINGS for key in item.keys
               if key not in ("game_path", "launcher_path") and item.key_scope(key) != Scope.STATE)


def pending(config):
    return bool(config.get_value("setup_wizard_pending", False))


def save_confirmation(config):
    if untouched(config):
        config.set_values({"disclaimer_accepted": True, "setup_wizard_pending": True})
    else:
        config.set_value("disclaimer_accepted", True)


def clear_pending(config):
    if pending(config):
        config.set_value("setup_wizard_pending", False)

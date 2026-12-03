import config


def is_manager(user_id: int) -> bool:
    return user_id in config.MANAGER_IDS


def is_staff(user_id: int) -> bool:
    return user_id in config.EMPLOYEE_IDS or user_id in config.MANAGER_IDS


def work_chat(chat_id: int, chat_type: str, user_id: int) -> bool:
    if chat_type == "private" and is_manager(user_id):
        return True
    if config.WORK_CHAT_ID is None:
        return True
    return chat_id == config.WORK_CHAT_ID

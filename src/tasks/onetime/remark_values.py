def remark_values(value):
    return tuple(part.strip() for part in value.replace("，", ",").split(","))


def skip_remark(current, *settings):
    return bool(current) and any(
        current.casefold() == part.casefold() for setting in settings for part in remark_values(setting) if part
    )

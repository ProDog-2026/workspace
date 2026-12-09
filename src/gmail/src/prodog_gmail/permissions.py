"""Server-owned roles and the operational endpoints reserved for administrators."""


def trusted_local_demo(settings):
    return settings.app_mode == "demo" and not settings.public_https_enabled


def is_admin_account(settings, current):
    if not current or not current.get("account_id") or current.get("status") != "active":
        return False
    if current.get("mode") != settings.app_mode:
        return False
    if trusted_local_demo(settings):
        return True
    return bool(
        current.get("mode") == "google"
        and current.get("user_id")
        and (current.get("email") or "").casefold() in settings.admin_email_set
    )


def admin_operation(path, method):
    if path == "/api/scan/file":
        return True
    if path == "/api/dynamic/settings":
        return method not in {"GET", "HEAD", "OPTIONS"}
    return any(path == prefix or path.startswith(prefix + "/") for prefix in (
        "/api/dynamic/deployment", "/api/dynamic/models", "/api/dynamic/check",
        "/api/dynamic/prompts", "/api/dynamic/experiments", "/api/dynamic/import",
        "/api/dynamic/manual-mail",
    ))

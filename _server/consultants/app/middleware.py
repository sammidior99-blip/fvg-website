import threading

_local = threading.local()
SCRIPT = b'<script src="/consultant.js" defer></script>'


def current_request():
    return getattr(_local, "request", None)


class ConsultantMiddleware:
    """Remembers the request (so a new enquiry can be linked to the consultant cookie) and adds the
    consultant script to Django-rendered pages such as the contact page."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.request = request
        admin_page = request.path.startswith("/admin")
        if admin_page:  # 后台 always in Simplified Chinese (zhs.py)
            from django.utils import translation
            from .zhs import ADMIN_LANGUAGE
            before = translation.get_language()
            translation.activate(ADMIN_LANGUAGE)
            request.LANGUAGE_CODE = ADMIN_LANGUAGE
        try:
            response = None
            if admin_page:
                try:
                    from .menu import home_redirect
                    response = home_redirect(request)  # no 后台 home page: straight to 客户 (menu.py)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("home redirect")
            response = response or self.get_response(request)
            if admin_page:
                try:
                    from .menu import add_header_bell, add_sidebar_style, add_trash_button
                    add_sidebar_style(request, response)  # simpler left menu (menu.py)
                    add_trash_button(request, response)  # 🗑️ next to 增加 (menu.py)
                    add_header_bell(request, response)  # 🔔 明天 / 后天 in the header (menu.py)
                except Exception:  # never break a 后台 page for a button
                    import logging
                    logging.getLogger(__name__).exception("trash button")
        finally:
            _local.request = None
            if admin_page:
                if before: translation.activate(before)
                else: translation.deactivate()
        if (not request.path.startswith("/admin") and response.status_code == 200 and not response.streaming
                and response.get("Content-Type", "").startswith("text/html")
                and b"</body>" in response.content and SCRIPT not in response.content):
            response.content = response.content.replace(b"</body>", SCRIPT + b"</body>", 1)
            if response.has_header("Content-Length"):
                response["Content-Length"] = str(len(response.content))
        return response


class TwoFactorMiddleware:
    """For admin users who turned on (or must turn on) authenticator codes: after the password, ask for the code
    before any other /admin page opens."""
    OPEN = ("/admin/2fa/", "/admin/login/", "/admin/logout/", "/admin/jsi18n/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (request.path.startswith("/admin/") and not request.path.startswith(self.OPEN)
                and user is not None and user.is_authenticated and user.is_staff):
            from urllib.parse import quote
            from django.http import HttpResponseRedirect
            from .security import SESSION_KEY, two_factor_of
            tf = two_factor_of(user)
            if tf and tf.enabled and request.session.get(SESSION_KEY) != user.pk:
                return HttpResponseRedirect("/admin/2fa/verify/?next=" + quote(request.get_full_path()))
            if tf and tf.required and not tf.enabled:
                return HttpResponseRedirect("/admin/2fa/")
            # a consultant opened through 推荐新顾问: first set their own password
            from .applications import must_change, password_changed
            if request.path.startswith("/admin/password_change/done/"):
                password_changed(user)
            elif must_change(user) and not request.path.startswith("/admin/password_change/"):
                from django.contrib import messages
                messages.warning(request, "首次登录，请先修改密码（“旧密码”填写收到的初始密码）。")
                return HttpResponseRedirect("/admin/password_change/")
        return self.get_response(request)

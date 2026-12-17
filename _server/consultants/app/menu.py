"""Simpler 后台 menu for the website's own pages (咨询查询, 团队成员, 常见问题 ...), at the owner's request:
- 文章 and every 回收筒 page are left out of the menu (nothing is deleted; the pages still open by their address).
- Each list page that has a 回收筒 gets a 🗑️ button at the top right, next to 增加 ...

The website app is not in this repository, so the pages are found by their names: a model called
"回收筒：X" is the 回收筒 of the model called "X" in the same app."""
import re

HIDDEN = {"文章"}
TRASH = ("回收筒", "回收桶", "回收站")
_pairs = None  # changelist path -> (trash model admin, trash changelist path)


def is_trash(name): return str(name).startswith(TRASH)


def hide(app_list):
    for app in app_list:
        if app.get("app_label") == "consultants": continue
        app["models"] = [m for m in app.get("models", []) if str(m.get("name")) not in HIDDEN and not is_trash(m.get("name"))]
    return [a for a in app_list if a.get("models")]


def pairs():
    global _pairs
    if _pairs is None:
        from django.contrib import admin
        from django.urls import NoReverseMatch, reverse
        reg = [(m, ma) for m, ma in admin.site._registry.items() if m._meta.app_label != "consultants"]
        out = {}
        for m, ma in reg:
            name = str(m._meta.verbose_name_plural)
            if not is_trash(name): continue
            target = re.split("[：:]", name, 1)[-1].strip()
            if target in HIDDEN: continue
            for t, _ in reg:
                if t._meta.app_label == m._meta.app_label and t is not m and target in (str(t._meta.verbose_name_plural), str(t._meta.verbose_name)):
                    try:
                        out[reverse(f"admin:{t._meta.app_label}_{t._meta.model_name}_changelist")] = (
                            ma, reverse(f"admin:{m._meta.app_label}_{m._meta.model_name}_changelist"))
                    except NoReverseMatch:
                        pass
                    break
        _pairs = out
    return _pairs


def add_trash_button(request, response):
    """Put a 🗑️ link next to the 增加 button on a list page that has a 回收筒."""
    if request.method != "GET" or response.status_code != 200 or getattr(response, "streaming", False): return
    if not response.get("Content-Type", "").startswith("text/html"): return
    p = pairs().get(request.path)
    if not p or not p[0].has_view_permission(request): return
    from django.utils.html import format_html
    li = format_html('<li><a href="{}" title="回收筒" aria-label="回收筒" class="fv-trash" style="font-size:15px;padding:3px 12px">🗑️</a></li>', p[1]).encode()
    html = response.content
    start = html.find(b'<ul class="object-tools">')
    if start >= 0:
        end = html.find(b"</ul>", start)
        if end < 0: return
        html = html[:end] + li + html[end:]
    else:  # no 增加 button (no add permission): a list of its own
        i = html.find(b'id="changelist"')
        if i < 0: return
        i = html.rfind(b"<", 0, i)
        html = html[:i] + b'<ul class="object-tools">' + li + b"</ul>" + html[i:]
    response.content = html
    if response.has_header("Content-Length"): response["Content-Length"] = str(len(html))

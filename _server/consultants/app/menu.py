"""Simpler 后台 menu for the website's own pages (咨询查询, 团队成员, 常见问题 ...), at the owner's request:
- 文章 and every 回收筒 page are left out of the menu (nothing is deleted; the pages still open by their address).
- Each list page that has a 回收筒 gets a 🗑️ button at the top right, next to 增加 ...
- Inside a 回收筒, a row of tabs switches between the 回收筒 categories (咨询查询 / 团队成员 / 常见问题).

The website app is not in this repository, so the pages are found by their names: a model called
"回收筒：X" is the 回收筒 of the model called "X" in the same app."""
import re

HIDDEN = {"文章"}
TRASH = ("回收筒", "回收桶", "回收站")
_pairs = None  # changelist path -> (trash model admin, trash changelist path, category name)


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
                            ma, reverse(f"admin:{m._meta.app_label}_{m._meta.model_name}_changelist"), target)
                    except NoReverseMatch:
                        pass
                    break
        _pairs = out
    return _pairs


def _insert_before_changelist(html, block):
    i = html.find(b'id="changelist"')
    if i < 0: return None
    i = html.rfind(b"<", 0, i)
    return html[:i] + block + html[i:]


def add_trash_tabs(request, response):
    """Inside a 回收筒: tabs to the other 回收筒 categories."""
    cats = [(name, url) for ma, url, name in pairs().values() if ma.has_view_permission(request)]
    if len(cats) < 2 or request.path not in [u for _, u in cats]: return
    from django.utils.html import format_html, format_html_join
    tabs = format_html_join("", '<a href="{}" style="{}">{}</a>', (
        (url, "padding:6px 14px;border-radius:999px;text-decoration:none;font-weight:600;" + (
            "background:var(--primary);color:var(--header-link-color)" if url == request.path else
            "border:1px solid var(--hairline-color);color:var(--link-fg)"), name) for name, url in cats))
    block = format_html('<div class="fv-trash-tabs" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 14px">'
                        '<span style="font-size:18px">🗑️</span>{}</div>', tabs).encode()
    html = _insert_before_changelist(response.content, block)
    if html is None: return
    response.content = html
    if response.has_header("Content-Length"): response["Content-Length"] = str(len(html))


def add_trash_button(request, response):
    """Put a 🗑️ link next to the 增加 button on a list page that has a 回收筒; tabs inside a 回收筒."""
    if request.method != "GET" or response.status_code != 200 or getattr(response, "streaming", False): return
    if not response.get("Content-Type", "").startswith("text/html"): return
    add_trash_tabs(request, response)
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
        html = _insert_before_changelist(html, b'<ul class="object-tools">' + li + b"</ul>")
        if html is None: return
    response.content = html
    if response.has_header("Content-Length"): response["Content-Length"] = str(len(html))


ICONS = {"Referral": "👥", "Enquiry": "📩", "咨询查询": "📩", "Message": "💬", "Survey": "📝", "LeadReport": "📊",
         "团队成员": "🧑‍💼", "常见问题": "❓", "TeamTree": "🌳", "Consultant": "🪪", "ReferralLog": "🕘", "Application": "🤝",
         "Reward": "📄", "TwoFactor": "🔐", "LoginAttempt": "🚪", "User": "👤", "Group": "👪"}
COMMON = ("Referral", "Enquiry", "Message", "Survey", "TeamTree", "LeadReport")  # 常用, in this order; the rest under 其他
NAMES = {  # clearer menu names (the pages themselves keep their titles)
    "Referral": "客户", "Enquiry": "网站咨询", "咨询查询": "网站咨询", "Message": "请示公司", "LeadReport": "业绩",
    "Consultant": "顾问名单", "TwoFactor": "登录安全（验证码）",
    "ReferralLog": "客户修改记录", "Reward": "升学时间表（PDF）", "User": "后台帐号", "Group": "权限组",
}


def group(app_list):
    """Menu in two groups: 常用 (the pages used every day) on top, every other page under 其他."""
    common, rest = [], []
    for app in app_list:
        for m in app.get("models", []):
            (common if m.get("object_name") in COMMON else rest).append(m)
    if not common: return app_list
    for m in common + rest:
        if m.get("object_name") == "Consultant" and str(m.get("name")) != "销售顾问": continue  # a consultant's own 顾问账户设置
        new = NAMES.get(m.get("object_name")) or NAMES.get(str(m.get("name")))
        if new: m["name"] = new
    common.sort(key=lambda m: COMMON.index(m["object_name"]))
    for m in common + rest:  # an icon in front of each page name
        ic = ICONS.get(m.get("object_name")) or ICONS.get(str(m.get("name")))
        if ic and not str(m.get("name", "")).startswith(ic): m["name"] = f"{ic} {m['name']}"
    out = [{"name": "常用", "app_label": "fv_common", "app_url": common[0].get("admin_url") or "", "has_module_perms": True, "models": common}]
    if rest: out.append({"name": "其他", "app_label": "fv_other", "app_url": rest[0].get("admin_url") or "", "has_module_perms": True, "models": rest})
    return out


def add_header_bell(request, response):
    """🔔 in the 后台 header on every page: clients to follow up or meet tomorrow / the day after (opens that list)."""
    if request.method != "GET" or response.status_code != 200 or getattr(response, "streaming", False): return
    if not response.get("Content-Type", "").startswith("text/html"): return
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated and user.is_staff): return
    html = response.content
    i = html.find(b'<div id="user-tools">')
    if i < 0: return
    from datetime import timedelta
    from django.contrib import admin
    from django.urls import reverse
    from django.utils import timezone
    from django.utils.html import format_html
    from .models import Referral
    ma = admin.site._registry.get(Referral)
    if ma is None or not ma.has_view_permission(request): return
    t = timezone.localdate()
    n = ma.get_queryset(request).exclude(status__in=["signed", "closed", "released"]).filter(
        next_date__gt=t, next_date__lte=t + timedelta(days=2)).count()
    style = ("margin-right:10px;padding:2px 10px;border-radius:999px;text-decoration:none;"
             + ("background:#d4a017;color:#111;font-weight:700" if n else "border:1px solid rgba(255,255,255,.35);color:inherit"))
    bell = format_html('<a href="{}?due=soon" title="明天 / 后天要跟进或会面：{} 位" style="{}">🔔 {}</a>',
                       reverse("admin:consultants_referral_changelist"), n, style, n).encode()
    j = i + len(b'<div id="user-tools">')
    response.content = html[:j] + bell + html[j:]
    if response.has_header("Content-Length"): response["Content-Length"] = str(len(response.content))


SIDEBAR = b"""<style>
#nav-sidebar #nav-filter{display:none}
#nav-sidebar .addlink{display:none}
#nav-sidebar .module caption{padding:10px 14px}
#nav-sidebar .module th{padding:0}
#nav-sidebar .module th a{display:block;padding:11px 16px;font-size:14px}
#nav-sidebar .module td{padding:0}
#nav-sidebar .current-model th a{font-weight:700}
#nav-sidebar .app-fv_other caption a{cursor:pointer}
#nav-sidebar .app-fv_other caption a:after{content:" \\25B8";float:right}
#nav-sidebar .app-fv_other.fv-open caption a:after{content:" \\25BE"}
#nav-sidebar .app-fv_other:not(.fv-open) tbody{display:none}
</style>
<script>document.addEventListener('DOMContentLoaded',function(){
var m=document.querySelector('#nav-sidebar .app-fv_other');if(!m)return;
if(m.querySelector('.current-model'))m.classList.add('fv-open');
var a=m.querySelector('caption a');if(a)a.addEventListener('click',function(e){e.preventDefault();m.classList.toggle('fv-open');});
});</script>"""


def add_sidebar_style(request, response):
    """Left menu, simpler: no filter box, no 增加 links, roomier rows, 其他 folded until clicked."""
    if response.status_code != 200 or getattr(response, "streaming", False): return
    if not response.get("Content-Type", "").startswith("text/html"): return
    html = response.content
    if b'id="nav-sidebar"' not in html or b"</head>" not in html: return
    response.content = html.replace(b"</head>", SIDEBAR + b"</head>", 1)
    if response.has_header("Content-Length"): response["Content-Length"] = str(len(response.content))


def home_redirect(request):
    """The 后台 home page (/admin/) is not used: open the 客户 list instead (at the owner's request)."""
    if request.method != "GET": return None
    from django.urls import reverse
    if request.path != reverse("admin:index"): return None
    user = getattr(request, "user", None)
    if not (user and user.is_authenticated and user.is_staff): return None
    from django.contrib import admin
    from django.http import HttpResponseRedirect
    from .models import Referral
    ma = admin.site._registry.get(Referral)
    if ma is None or not ma.has_view_permission(request): return None
    return HttpResponseRedirect(reverse("admin:consultants_referral_changelist"))

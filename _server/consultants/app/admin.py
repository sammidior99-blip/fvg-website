from django import forms
from django.apps import apps
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.password_validation import validate_password
from django.db import models
from django.db.models import Count
from django.utils.html import format_html, format_html_join

from .models import PROTECT_DAYS, Consultant, Deal, DealType, FollowUp, LeadReport, LoginAttempt, Referral, ReferralLog, TwoFactor, money_text

SITE = "https://summitbrilliance.com"
GROUP = "銷售顧問"
GROUP_PERMS = ["view_referral", "change_referral", "add_referral", "view_consultant", "change_consultant", "view_leadreport",
               "view_deal", "add_deal", "change_deal", "view_followup", "add_followup"]


def own(request):
    """The consultant record of the logged-in user (None for the company admins)."""
    if request.user.is_superuser: return None
    return Consultant.objects.filter(user=request.user).first()


def enquiry_model():
    try:
        return apps.get_model("pages", "Enquiry")
    except LookupError:
        return None


def sync_group():
    """The 銷售顧問 group with exactly the permissions consultants need (also run after every migrate)."""
    g, _ = Group.objects.get_or_create(name=GROUP)
    g.permissions.set(Permission.objects.filter(content_type__app_label="consultants", codename__in=GROUP_PERMS))
    return g


# ================================================================ consultants
class ConsultantForm(forms.ModelForm):
    """Company admins: everything except the code, which is given out automatically (fv01, fv02, ...)."""
    login = forms.CharField(label="後台登入名稱", required=False, max_length=150,
        help_text="填咗就會開一個後台帳號俾呢位顧問（例如 fv01 或者佢嘅英文名）。佢登入 /admin 只會見到自己嘅客戶同自己嘅資料。")
    password = forms.CharField(label="設定 / 重設密碼", required=False, widget=forms.PasswordInput(render_value=False),
        help_text="新帳號必須填；之後留空 = 密碼不變。至少 8 個字元，唔好用太簡單嘅密碼。")
    require_2fa = forms.BooleanField(label="必須開啟雙重驗證", required=False,
        help_text="剔咗之後，顧問下次登入要先用手機驗證 App 設定好，先可以繼續使用後台。")
    reset_2fa = forms.BooleanField(label="重設雙重驗證", required=False,
        help_text="顧問換咗手機又冇晒備用碼時用：清除佢嘅驗證設定，佢下次登入時重新掃 QR 碼。")

    class Meta:
        model = Consultant
        exclude = ("code", "user")

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        if self.instance.pk and self.instance.user_id:
            self.fields["login"].initial = self.instance.user.get_username()
            tf = TwoFactor.objects.filter(user_id=self.instance.user_id).first()
            self.fields["require_2fa"].initial = bool(tf and tf.required)
            self.fields["reset_2fa"].help_text += "（現時：" + ("已開啟" if tf and tf.enabled else "未開啟") + "）"

    def clean(self):
        d = super().clean()
        login, pw = (d.get("login") or "").strip(), d.get("password") or ""
        if login:
            U = get_user_model()
            if U.objects.filter(username=login).exclude(pk=self.instance.user_id or 0).exists():
                self.add_error("login", "呢個登入名稱已經有人用緊，請換一個。")
            if not self.instance.user_id and not pw:
                self.add_error("password", "新帳號要設定密碼。")
            if pw and len(pw) < 8:
                self.add_error("password", "密碼最少要 8 個字元。")
            elif pw:
                try:
                    validate_password(pw)
                except forms.ValidationError as e:
                    self.add_error("password", e)
        return d


class OwnConsultantForm(forms.ModelForm):
    """A consultant editing their own details."""
    class Meta:
        model = Consultant
        fields = ("name_zh", "name_en", "title_zh", "title_en", "photo", "phone", "whatsapp", "wechat_id", "wechat_qr", "email")


@admin.register(Consultant)
class ConsultantAdmin(admin.ModelAdmin):
    list_display = ("name_zh", "name_en", "code", "link", "qr_small", "has_login", "active", "leads")
    list_filter = ("active",)
    search_fields = ("name_zh", "name_en", "code", "phone", "email")

    def get_queryset(self, request):
        qs = super().get_queryset(request).annotate(n=Count("referrals")).select_related("user")
        return qs if request.user.is_superuser else qs.filter(user=request.user)

    def get_form(self, request, obj=None, **kw):
        kw["form"] = ConsultantForm if request.user.is_superuser else OwnConsultantForm
        return super().get_form(request, obj, **kw)

    def get_fieldsets(self, request, obj=None):
        info = ("顯示喺網站上嘅資料", {"fields": ("name_zh", "name_en", "title_zh", "title_en", "photo", "phone", "whatsapp", "wechat_id", "wechat_qr", "email")})
        if not request.user.is_superuser:
            return (("我的專屬連結及二維碼", {"fields": ("code_info", "link", "qr_big")}), info)
        return (("專屬連結及二維碼", {"fields": ("code_info", "link", "qr_big", "lang")}), info,
                ("後台帳號（顧問自己登入睇客戶進度）", {"fields": ("login", "password", "require_2fa", "reset_2fa")}),
                ("狀態", {"fields": ("active", "forward_to", "created_at", "updated_at")}))

    def get_readonly_fields(self, request, obj=None):
        return ("code_info", "link", "qr_big", "created_at", "updated_at")

    def get_list_display(self, request):
        return self.list_display if request.user.is_superuser else ("name_zh", "code", "link", "qr_small")

    def has_add_permission(self, request): return request.user.is_superuser
    def has_delete_permission(self, request, obj=None): return request.user.is_superuser

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not request.user.is_superuser: return
        login, pw = (form.cleaned_data.get("login") or "").strip(), form.cleaned_data.get("password") or ""
        if not login: return
        U = get_user_model()
        u = obj.user or U(username=login)
        u.username, u.is_staff, u.is_superuser = login, True, False
        u.is_active = obj.active
        u.first_name = obj.name_en or obj.name_zh
        u.email = obj.email or u.email
        if pw: u.set_password(pw)
        u.save()
        tf, _ = TwoFactor.objects.get_or_create(user=u)
        if form.cleaned_data.get("reset_2fa"):
            tf.enabled, tf.secret, tf.backup_codes, tf.enabled_at = False, "", "", None
        tf.required = bool(form.cleaned_data.get("require_2fa"))
        tf.save()
        u.groups.add(sync_group())
        if obj.user_id != u.pk:
            obj.user = u
            obj.save(update_fields=["user"])

    @admin.display(description="連結代號")
    def code_info(self, obj):
        return obj.code if obj.pk else f"儲存後自動分配（下一個係 {Consultant.next_code()}）"

    @admin.display(description="客戶", ordering="n")
    def leads(self, obj):
        return getattr(obj, "n", 0)

    @admin.display(description="後台帳號", boolean=True)
    def has_login(self, obj):
        return bool(obj.user_id and obj.user.is_active)

    @admin.display(description="專屬連結")
    def link(self, obj):
        if not obj.pk: return "儲存後顯示"
        u = f"{SITE}/s/{obj.code}"
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', u, u)

    @admin.display(description="二維碼")
    def qr_small(self, obj):
        return format_html('<img src="/s/{}/link-qr.png" width="56" height="56" alt="">', obj.code) if obj.pk else ""

    @admin.display(description="二維碼（掃描即打開專屬連結）")
    def qr_big(self, obj):
        if not obj.pk: return "儲存後自動生成"
        return format_html('<img src="/s/{0}/link-qr.png" width="200" height="200" alt="" style="border:1px solid #ddd"><br>'
                           '<a href="/s/{0}/link-qr.png?download=1">下載二維碼 PNG</a>', obj.code)


# ================================================================ lead registration (客戶報備)
from django.contrib import messages  # noqa: E402
from django.template.response import TemplateResponse  # noqa: E402
from django.utils import timezone  # noqa: E402

from . import leads as L  # noqa: E402
from . import notify as N  # noqa: E402
from datetime import timedelta  # noqa: E402

ENQ_FIELDS = [("created_at", "提交時間"), ("language", "語言"), ("parent_name", "家長／監護人"), ("student_name", "學生"),
              ("phone", "電話"), ("email", "電郵"), ("school", "就讀學校"), ("grade", "年級"), ("service", "感興趣的服務"),
              ("channel", "偏好聯絡方式"), ("message", "留言")]
FOLLOW_FIELDS = {"status", "next_date"}


class LeadForm(forms.ModelForm):
    id_last4 = forms.CharField(label="身份證最後四位", max_length=30, required=False,
                               help_text="填最後 4 個字就得（亦可貼上完整號碼，系統只會保留最後 4 個字）；用嚟分辨同名同姓，可留空")

    class Meta:
        model = Referral
        fields = "__all__"

    def __init__(self, *a, request=None, **k):
        super().__init__(*a, **k)
        self.request = request
        if "status" in self.fields:  # 已釋放 is set by the system only
            self.fields["status"].choices = [c for c in self.fields["status"].choices if c[0] != "released"]
        if "consultant" in self.fields:
            self.fields["consultant"].queryset = Consultant.objects.filter(active=True)
            self.fields["consultant"].help_text = "留空 = 未分派"
        for f in ("student_name", "phone"):
            if f in self.fields: self.fields[f].required = True

    def clean_id_last4(self):
        v = L.norm_id(self.cleaned_data.get("id_last4"))
        if v and len(v) != 4: raise forms.ValidationError("請填身份證號碼最後 4 個字（數字或字母）。")
        return v

    def clean(self):
        d = super().clean()
        mine = Consultant.objects.filter(user=self.request.user).first() if not self.request.user.is_superuser else d.get("consultant")
        self.claims, self.releases = [], []
        for m in L.matches(d.get("student_name"), d.get("gender"), d.get("phone"), d.get("id_last4"), exclude_pk=self.instance.pk):
            if m.is_protected():
                if mine and m.consultant_id == mine.pk:
                    raise forms.ValidationError(f"你已經喺 {timezone.localtime(m.created_at):%Y-%m-%d} 報備過呢位服務對象，請喺「客戶報備」名單入面更新佢嘅進度。")
                u = m.protected_until()
                until = "（已簽約，永久保護）" if u == "permanent" else f"，保護期至 {u:%Y-%m-%d}"
                who = f"{m.consultant.name_zh}（{m.consultant.code}）" if self.request.user.is_superuser else "其他顧問"
                raise forms.ValidationError(f"報備不成功：呢位服務對象已由{who}於 {timezone.localtime(m.created_at):%Y-%m-%d} 報備{until}。以第一個報備為準。")
            (self.claims if not m.consultant_id else self.releases).append(m)
        return d


class ProtectionFilter(admin.SimpleListFilter):
    title, parameter_name = "保護狀態", "prot"

    def lookups(self, request, model_admin): return (("on", "保護中"), ("off", "已過期／未分派"))

    def queryset(self, request, qs):
        if self.value() not in ("on", "off"): return qs
        ids = [r.pk for r in qs if r.is_protected() == (self.value() == "on")]
        return qs.filter(pk__in=ids)


class DueFilter(admin.SimpleListFilter):
    title, parameter_name = "跟進提醒", "due"

    def lookups(self, request, model_admin):
        return (("overdue", "已逾期"), ("today", "今天要跟進"), ("due", "今天或之前（逾期 + 今天）"), ("week", "未來 7 天"), ("none", "未定跟進日期"))

    def queryset(self, request, qs):
        v, t = self.value(), timezone.localdate()
        if not v: return qs
        qs = qs.exclude(status__in=["signed", "closed", "released"])
        if v == "overdue": return qs.filter(next_date__lt=t)
        if v == "today": return qs.filter(next_date=t)
        if v == "due": return qs.filter(next_date__lte=t)
        if v == "week": return qs.filter(next_date__gt=t, next_date__lte=t + timedelta(days=7))
        if v == "none": return qs.filter(next_date__isnull=True)
        return qs


class FollowUpInline(admin.TabularInline):
    """跟進紀錄 inside a 客戶報備: every follow-up is a new entry with time and author; old entries can't be edited."""
    model = FollowUp
    extra = 1
    fields = ("when", "author", "text")
    readonly_fields = ("when", "author")
    verbose_name, verbose_name_plural = "跟進", "跟進紀錄（每次跟進喺最底空格寫一條，儲存後自動記低時間同記錄人）"
    formfield_overrides = {models.TextField: {"widget": forms.Textarea(attrs={"rows": 2, "cols": 80})}}

    def has_change_permission(self, request, obj=None): return False  # existing entries are read-only for everybody
    def has_delete_permission(self, request, obj=None): return request.user.is_superuser

    @admin.display(description="時間")
    def when(self, obj):
        return timezone.localtime(obj.at).strftime("%Y-%m-%d %H:%M") if obj and obj.pk else "儲存時自動填"


class DealForm(forms.ModelForm):
    class Meta:
        model = Deal
        fields = ("date", "kind", "product", "event", "amount", "currency")
        widgets = {"event": forms.TextInput(attrs={"size": 24, "placeholder": "可留空"})}

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        types = DealType.objects.filter(active=True)
        if self.instance.pk and self.instance.kind_id:  # a type no longer in use still shows on old deals
            types = DealType.objects.filter(models.Q(active=True) | models.Q(pk=self.instance.kind_id))
        self.fields["kind"].queryset = types
        if not self.instance.pk:
            self.fields["date"].initial = timezone.localdate
            first = types.first()
            if first: self.fields["kind"].initial = first.pk
        self.fields["amount"].required = True


class DealInline(admin.TabularInline):
    """成交紀錄 inside a 客戶報備: one row per deal (first contract, renewal, add-on...)."""
    model = Deal
    form = DealForm
    extra = 0
    fields = ("date", "kind", "product", "event", "amount", "currency")
    verbose_name, verbose_name_plural = "成交", "成交紀錄（每單生意一行；撳「新增其它 成交」加一筆）"

    def has_delete_permission(self, request, obj=None): return request.user.is_superuser


@admin.register(Referral)
class LeadAdmin(admin.ModelAdmin):
    form = LeadForm
    inlines = [FollowUpInline, DealInline]
    change_form_template = "admin/consultants/referral_change_form.html"
    list_display = ("reg_date", "student_name", "gender", "phone", "coop", "consultant", "status", "next_col", "deal_col", "protection")
    list_display_links = ("reg_date", "student_name")
    list_filter = ("status", DueFilter, "coop_type", "consultant", ProtectionFilter, "source")
    search_fields = ("student_name", "parent_name", "phone", "wechat", "email", "coop_name", "followups__text")
    date_hierarchy = "created_at"

    def get_form(self, request, obj=None, **kw):
        Form = super().get_form(request, obj, **kw)

        class F(Form):
            def __init__(s, *a, **k): super().__init__(*a, request=request, **k)
        return F

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("consultant").prefetch_related("deals")
        if request.user.is_superuser: return qs
        c = own(request)
        return qs.filter(consultant=c).exclude(status="released") if c else qs.none()

    def get_list_display(self, request):
        if request.user.is_superuser: return self.list_display
        return tuple(x for x in self.list_display if x != "consultant")

    def get_list_filter(self, request):
        return self.list_filter if request.user.is_superuser else ("status", DueFilter, "coop_type", ProtectionFilter)

    def get_fieldsets(self, request, obj=None):
        fs = [("服務對象（學生）", {"fields": ("student_name", "gender", "id_last4", "grade", "school")}),
              ("客戶（家長）", {"fields": ("parent_name", "phone", "wechat", "email", "interest")}),
              ("來源", {"fields": ("coop_type", "coop_name")}),
              ("跟進", {"fields": ("status", "next_date")})]
        if obj and obj.enquiry_ids.strip(","): fs.insert(0, ("官網查詢內容", {"fields": ("details",)}))
        if obj: fs.append(("成交總額", {"fields": ("deal_total",), "description": "下面「成交紀錄」所有成交加埋。"}))
        info = ["protection", "created_at", "last_activity"] + (["source", "code"] if request.user.is_superuser else [])
        if request.user.is_superuser: fs.insert(0, ("報備顧問", {"fields": ("consultant",)}))
        if obj: fs.append(("報備資料", {"fields": info}))
        if obj: fs.append(("修改紀錄", {"fields": ("history",), "description": "系統自動記錄，任何人都改唔到。"}))
        return fs

    def get_readonly_fields(self, request, obj=None):
        return ("details", "protection", "created_at", "last_activity", "source", "code", "history", "deal_total")

    def has_delete_permission(self, request, obj=None): return request.user.is_superuser

    def save_model(self, request, obj, form, change):
        if not change:
            if not request.user.is_superuser: obj.consultant = own(request)
            obj.source = "manual"
        reassigned = request.user.is_superuser and "consultant" in form.changed_data and obj.consultant_id
        if not change or FOLLOW_FIELDS & set(form.changed_data) or "consultant" in form.changed_data:
            obj.last_activity = timezone.now()
        for m in getattr(form, "claims", []):  # an unassigned website enquiry of the same student: merge it in
            for pk in m.enquiry_list(): obj.add_enquiry(pk)
        super().save_model(request, obj, form, change)
        for m in getattr(form, "claims", []):
            m.followups.update(referral=obj)  # keep the merged enquiry's notes (e.g. 客戶留言)
            m.delete()
        by = obj.consultant.name_zh if obj.consultant else "公司"
        for m in getattr(form, "releases", []): L.release(m, by)
        if not change: N.new_referral(obj, by_company=request.user.is_superuser)
        elif reassigned: N.assigned(obj)
        sib = L.siblings(obj.phone, obj.student_name, exclude_pk=obj.pk)
        if sib and not change:
            messages.info(request, "提示：同一電話已報備咗其他服務對象（例如兄弟姊妹）：" + "、".join(s.student_name or "—" for s in sib[:5]))
        E = enquiry_model()
        if E and hasattr(E, "followed_up") and obj.enquiry_list():
            E._base_manager.filter(pk__in=obj.enquiry_list()).update(followed_up=obj.status not in ("new",))

    def save_formset(self, request, form, formset, change):
        if formset.model is not FollowUp: return super().save_formset(request, form, formset, change)
        from .history import who
        _, author = who()
        for f in formset.save(commit=False):  # only new entries: old ones are read-only
            f.user, f.author, f.at = request.user, author, timezone.now()
            f.save()
        for f in formset.deleted_objects: f.delete()

    def save_related(self, request, form, formsets, change):
        """After deals / follow-ups are saved: they count as follow-up, and a client with a new deal is 已簽約."""
        # (checked before saving: once saved, a new read-only entry no longer counts as changed)
        touched = [fs for fs in formsets if fs.model in (Deal, FollowUp) and fs.has_changed()]
        super().save_related(request, form, formsets, change)
        obj = form.instance
        if not touched: return
        obj.last_activity = timezone.now()
        fields = ["last_activity"]
        if any(fs.new_objects for fs in touched if fs.model is Deal) and obj.status != "signed":
            obj.status = "signed"; fields.append("status")
            messages.info(request, "已加入新成交，進度已自動改為「已簽約」（永久保護）。")
        obj.save(update_fields=fields + ["updated_at"])

    @admin.display(description="成交總額")
    def deal_col(self, obj):
        t = obj.deal_totals()
        return money_text(t) if t else "—"

    @admin.display(description="成交總額")
    def deal_total(self, obj):
        n = len(obj.deals.all()) if obj.pk else 0
        return f"{obj.deal_total_text()}（共 {n} 筆）" if n else "未有成交"

    @admin.display(description="下次跟進日期", ordering="next_date")
    def next_col(self, obj):
        if not obj.next_date: return "—"
        late = (timezone.localdate() - obj.next_date).days
        if obj.status in ("signed", "closed", "released") or late < 0: return f"{obj.next_date:%Y-%m-%d}"
        if late == 0: return format_html('<b style="color:#b26a00">{}（今天）</b>', f"{obj.next_date:%Y-%m-%d}")
        return format_html('<b style="color:#c62828">{}（逾期 {} 天）</b>', f"{obj.next_date:%Y-%m-%d}", late)

    @admin.display(description="報備時間", ordering="created_at")
    def reg_date(self, obj): return timezone.localtime(obj.created_at).strftime("%Y-%m-%d")

    @admin.display(description="合作方式", ordering="coop_type")
    def coop(self, obj):
        return obj.get_coop_type_display() + (f"：{obj.coop_name}" if obj.coop_name else "")

    @admin.display(description="保護狀態")
    def protection(self, obj):
        if not obj.pk: return "儲存後開始計算"
        if not obj.consultant_id: return "未分派"
        u = obj.protected_until()
        if u == "permanent": return "永久（已簽約）"
        if u and u >= timezone.localdate(): return f"保護至 {u:%Y-%m-%d}"
        return "已過期"

    @admin.display(description="修改紀錄")
    def history(self, obj):
        logs = list(obj.logs.all()) if obj.pk else []
        return render_logs(logs) if logs else "—"

    @admin.display(description="官網查詢內容")
    def details(self, obj):
        E = enquiry_model()
        if not E or not obj.enquiry_list(): return "—"
        parts = []
        for e in E._base_manager.filter(pk__in=obj.enquiry_list()).order_by("pk"):
            rows = []
            for f, label in ENQ_FIELDS:
                if not hasattr(e, f): continue
                v = getattr(e, f"get_{f}_display")() if hasattr(e, f"get_{f}_display") else (getattr(e, f) or "")
                rows.append((label, timezone.localtime(v).strftime("%Y-%m-%d %H:%M") if hasattr(v, "astimezone") else v))
            parts.append(format_html('<p style="margin:8px 0 4px;font-weight:700">查詢 #{}</p><table style="border-collapse:collapse">{}</table>', e.pk,
                format_html_join("", '<tr><th style="text-align:left;padding:3px 16px 3px 0;white-space:nowrap;vertical-align:top">{}</th>'
                                     '<td style="padding:3px 0;white-space:pre-wrap">{}</td></tr>', rows)))
        return format_html_join("", "{}", ((p,) for p in parts)) if parts else "—"


# ================================================================ change history (修改紀錄)
CELL = "padding:4px 12px 4px 0;vertical-align:top;border-bottom:1px solid var(--hairline-color,#eee)"


def render_changes(changes):
    return format_html_join("", '<div><b>{}</b>：{} → {}</div>',
                            ((f, o or "（空白）", n or "（空白）") for f, o, n in (changes or []))) or "—"


def render_logs(logs):
    rows = format_html_join("", '<tr><td style="' + CELL + ';white-space:nowrap">{}</td><td style="' + CELL + ';white-space:nowrap">{}</td>'
                                '<td style="' + CELL + ';white-space:nowrap">{}</td><td style="' + CELL + ';white-space:pre-wrap">{}</td></tr>',
                            ((timezone.localtime(x.at).strftime("%Y-%m-%d %H:%M"), x.actor or "—", x.get_action_display(), render_changes(x.changes))
                             for x in logs))
    return format_html('<table style="border-collapse:collapse;width:100%"><thead><tr><th style="text-align:left">時間</th><th style="text-align:left">操作者</th>'
                       '<th style="text-align:left">動作</th><th style="text-align:left">改動</th></tr></thead><tbody>{}</tbody></table>', rows)


@admin.register(ReferralLog)
class ReferralLogAdmin(admin.ModelAdmin):
    """Company admins only: every change of every 客戶報備, including deleted ones. Read-only for everybody."""
    list_display = ("when", "label", "actor", "action", "summary", "open_referral")
    list_filter = ("action", "actor")
    search_fields = ("label", "actor", "referral_pk")
    date_hierarchy = "at"
    fields = ("when", "label", "referral_pk", "open_referral", "actor", "user", "action", "detail")
    readonly_fields = fields

    def has_module_permission(self, request): return request.user.is_superuser
    def has_view_permission(self, request, obj=None): return request.user.is_superuser
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False

    @admin.display(description="時間", ordering="at")
    def when(self, obj): return timezone.localtime(obj.at).strftime("%Y-%m-%d %H:%M:%S")

    @admin.display(description="改動")
    def summary(self, obj):
        ch = obj.changes or []
        t = "、".join(c[0] for c in ch[:4]) + ("…" if len(ch) > 4 else "")
        return t or "—"

    @admin.display(description="改動內容")
    def detail(self, obj): return render_changes(obj.changes)

    @admin.display(description="客戶報備")
    def open_referral(self, obj):
        if not obj.referral_id: return "（已刪除）" if obj.referral_pk else "—"
        from django.urls import reverse
        return format_html('<a href="{}">打開</a>', reverse("admin:consultants_referral_change", args=[obj.referral_id]))


# ================================================================ results summary (業績總覽)
PERIODS = [("month", "本月"), ("quarter", "今季"), ("year", "今年"), ("all", "全部")]


def period_start(p):
    t = timezone.localdate()
    if p == "month": return t.replace(day=1)
    if p == "quarter": return t.replace(month=(t.month - 1) // 3 * 3 + 1, day=1)
    if p == "year": return t.replace(month=1, day=1)
    return None


def summarise(rows, deals=()):
    """Counts per status for a list of leads (registered in the period), plus the deals made in the period."""
    today = timezone.localdate()
    s = {"total": len(rows), "by": {k: 0 for k, _ in Referral._meta.get_field("status").choices}, "protected": 0, "due": 0}
    for r in rows:
        s["by"][r.status] = s["by"].get(r.status, 0) + 1
        if r.is_protected(today): s["protected"] += 1
        if r.next_date and r.next_date <= today and r.status not in ("signed", "closed", "released"): s["due"] += 1
    active = s["total"] - s["by"].get("released", 0)
    s["signed"] = s["by"].get("signed", 0)
    s["rate"] = f"{s['signed'] * 100 / active:.0f}%" if active else "—"
    s.update(deal_summary(deals))
    return s


def deal_summary(deals):
    amounts = {}
    for d in deals:
        if d.amount is not None: amounts[d.currency] = amounts.get(d.currency, 0) + d.amount
    return {"deals": len(deals), "clients": len({d.referral_id for d in deals}), "amounts": amounts, "amount_text": money_text(amounts)}


@admin.register(LeadReport)
class LeadReportAdmin(admin.ModelAdmin):
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False

    def changelist_view(self, request, extra_context=None):
        p = request.GET.get("p") if request.GET.get("p") in dict(PERIODS) else "year"
        qs = Referral.objects.select_related("consultant").prefetch_related("deals", "followups")
        dq = Deal.objects.select_related("referral__consultant", "kind")
        start = period_start(p)
        if start: qs, dq = qs.filter(created_at__date__gte=start), dq.filter(date__gte=start)
        c = own(request)
        if not request.user.is_superuser:
            qs = qs.filter(consultant=c) if c else qs.none()
            dq = dq.filter(referral__consultant=c).exclude(referral__status="released") if c else dq.none()
        rows, deals = list(qs), list(dq)
        statuses = [(k, v) for k, v in Referral._meta.get_field("status").choices if k != "released"]

        def group(key, label):
            """Leads (by 報備時間) and deals (by 成交日期) of the period, grouped by key(lead)."""
            g, gd = {}, {}
            for r in rows: g.setdefault(key(r), []).append(r)
            for d in deals: gd.setdefault(key(d.referral), []).append(d)
            return sorted(((label(k), summarise(g.get(k, []), gd.get(k, []))) for k in {**g, **gd}),
                          key=lambda x: (-x[1]["total"], -x[1]["deals"]))

        def deal_group(key):
            g = {}
            for d in deals: g.setdefault(key(d), []).append(d)
            return sorted(((k, deal_summary(v)) for k, v in g.items()), key=lambda x: (-x[1]["deals"], x[0]))
        coop_label = dict(Referral._meta.get_field("coop_type").choices)
        ctx = {**self.admin_site.each_context(request), "title": "業績總覽", "opts": self.model._meta,
               "periods": PERIODS, "p": p, "statuses": statuses, "total": summarise(rows, deals),
               "by_kind": deal_group(lambda d: str(d.kind)),
               "by_event": deal_group(lambda d: d.event.strip() or "（未填活動）"),
               "by_product": deal_group(lambda d: d.get_product_display() if d.product else "（未填產品）"),
               "by_consultant": group(lambda r: r.consultant, lambda k: f"{k.name_zh}（{k.code}）" if k else "未分派"),
               "by_coop": group(lambda r: r.coop_type, lambda k: coop_label.get(k, k)),
               "by_partner": [x for x in group(lambda r: (r.coop_type, r.coop_name.strip()), lambda k: f"{coop_label.get(k[0], k[0])}：{k[1]}") if not x[0].endswith("：")][:30],
               "is_boss": request.user.is_superuser, "protect_days": PROTECT_DAYS}
        if request.GET.get("export") == "xlsx":
            from .export import report_xlsx
            return report_xlsx(request, ctx, rows, deals, dict(PERIODS)[p], c)
        return TemplateResponse(request, "admin/consultants/report.html", ctx)


@admin.register(DealType)
class DealTypeAdmin(admin.ModelAdmin):
    """Company only: the list of 成交類型 that consultants pick from."""
    list_display = ("name", "order", "active", "used")
    list_editable = ("order", "active")

    def has_module_permission(self, request): return request.user.is_superuser
    def has_view_permission(self, request, obj=None): return request.user.is_superuser
    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser and not (obj and obj.deals.exists())

    @admin.display(description="已用次數")
    def used(self, obj): return obj.deals.count()


# ================================================================ login security
@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    """Company only: every admin login try, and 解鎖 for a consultant who typed the wrong password too often."""
    list_display = ("at", "username", "kind", "ip", "agent")
    list_filter = ("kind", "at")
    search_fields = ("username", "ip")
    date_hierarchy = "at"
    actions = ["unlock"]

    def has_module_permission(self, request): return request.user.is_superuser
    def has_view_permission(self, request, obj=None): return request.user.is_superuser
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False

    def get_actions(self, request):
        return super().get_actions(request) if request.user.is_superuser else {}

    @admin.action(description="解鎖所選紀錄嘅登入名稱同 IP（可即時再試）")
    def unlock(self, request, queryset):
        from .security import clear, record
        n = 0
        for username, ip in set(queryset.values_list("username", "ip")):
            n += clear(username=username) + clear(ip=ip)
            record(request, username, "unlock")
        self.message_user(request, f"已解鎖（清除咗 {n} 個錯誤紀錄）。")


@admin.register(TwoFactor)
class TwoFactorAdmin(admin.ModelAdmin):
    """A menu entry for every admin user: opens their own two-factor page."""
    def has_module_permission(self, request): return request.user.is_active and request.user.is_staff
    def has_view_permission(self, request, obj=None): return request.user.is_active and request.user.is_staff
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False
    def has_delete_permission(self, request, obj=None): return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        return HttpResponseRedirect("/admin/2fa/")

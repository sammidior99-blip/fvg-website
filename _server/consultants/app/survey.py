"""问卷链接 /s/<code>/guide: a short questionnaire a consultant sends to a client. On submit the client gets the 升学指南 PDF
(download button straight away + an e-mail if they gave one), and is registered as the consultant's client - unless they already
belong to someone: the earliest questionnaire (or earlier registration) wins (leads.from_survey)."""
import logging
import re

from django.core import signing
from django.core.cache import cache
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from .booking import _clean, _ip
from .models import REGIONS, ROLES, STAGES, Consultant, Guide, Survey
from .views import COOKIE, DAYS, find

log = logging.getLogger(__name__)
LIMIT, WINDOW = 5, 600  # at most 5 questionnaires per visitor IP per 10 minutes
SALT, TOKEN_DAYS = "fvg-guide", 30

T = {
    "zh": {"html": "zh-HK", "brand": "中昊寰宇", "title": "免費領取《{g}》", "lead": "{n} 為您準備了一份升學指南。填寫以下簡單問卷（約 30 秒），即可下載。",
           "name": "您的稱呼", "role": "您是", "phone": "電話（WhatsApp）", "email": "電郵", "either": "電話或電郵最少填一項，指南會同時發送到電郵。",
           "grade": "學生現時年級", "grade_ph": "例如：中四／Year 10／高一", "stage": "未來大概計劃", "regions": "意向地區（可多選）",
           "consent": "我同意中昊寰宇及我的顧問使用以上資料聯絡我，提供升學資訊。", "submit": "提交並領取指南", "pick": "請選擇",
           "err_name": "請填寫稱呼。", "err_contact": "請填寫電話或電郵。", "err_phone": "電話號碼不正確。", "err_email": "電郵格式不正確。",
           "err_consent": "請勾選同意。", "err_many": "提交太頻密，請稍後再試。",
           "done": "多謝！您的升學指南已準備好", "download": "下載《{g}》PDF", "mailed": "我們亦已把指南發送到 {e}。",
           "later": "指南稍後會由顧問發送給您。", "contact": "您的顧問 {n} 會盡快與您聯絡。",
           "roles": {"parent": "家長", "student": "學生本人"},
           "stages": {"hs": "海外高中", "ug": "本科", "pg": "研究生", "camp": "研學／夏校", "unsure": "未確定"},
           "regions_l": {"us": "美國", "uk": "英國", "ca": "加拿大", "au": "澳洲／新西蘭", "hk": "香港", "sg": "新加坡", "eu": "歐洲其他", "unsure": "未確定"}},
    "cn": {"html": "zh-CN", "brand": "中昊寰宇", "title": "免费领取《{g}》", "lead": "{n} 为您准备了一份升学指南。填写以下简单问卷（约 30 秒），即可下载。",
           "name": "您的称呼", "role": "您是", "phone": "电话（微信／WhatsApp）", "email": "邮箱", "either": "电话或邮箱至少填一项，指南会同时发送到邮箱。",
           "grade": "学生目前年级", "grade_ph": "例如：初三／高一／Year 10", "stage": "未来大概计划", "regions": "意向地区（可多选）",
           "consent": "我同意中昊寰宇及我的顾问使用以上资料联系我，提供升学信息。", "submit": "提交并领取指南", "pick": "请选择",
           "err_name": "请填写称呼。", "err_contact": "请填写电话或邮箱。", "err_phone": "电话号码不正确。", "err_email": "邮箱格式不正确。",
           "err_consent": "请勾选同意。", "err_many": "提交太频繁，请稍后再试。",
           "done": "谢谢！您的升学指南已准备好", "download": "下载《{g}》PDF", "mailed": "我们也已把指南发送到 {e}。",
           "later": "指南稍后会由顾问发送给您。", "contact": "您的顾问 {n} 会尽快与您联系。",
           "roles": {"parent": "家长", "student": "学生本人"},
           "stages": {"hs": "海外高中", "ug": "本科", "pg": "研究生", "camp": "研学／夏校", "unsure": "未确定"},
           "regions_l": {"us": "美国", "uk": "英国", "ca": "加拿大", "au": "澳洲／新西兰", "hk": "香港", "sg": "新加坡", "eu": "欧洲其他", "unsure": "未确定"}},
    "en": {"html": "en", "brand": "Firmament Voyage Global", "title": "Get your free {g}", "lead": "{n} has prepared a study-abroad guide for you. Answer a few quick questions (about 30 seconds) to download it.",
           "name": "Your name", "role": "You are", "phone": "Phone (WhatsApp)", "email": "Email", "either": "Fill in at least a phone or an email. The guide is also sent to your email.",
           "grade": "Student's current grade", "grade_ph": "e.g. Year 10 / Grade 9", "stage": "Rough plan for the future", "regions": "Destinations (choose any)",
           "consent": "I agree that Firmament Voyage Global and my consultant may contact me with study-abroad information.", "submit": "Submit and get the guide", "pick": "Please choose",
           "err_name": "Please enter your name.", "err_contact": "Please enter a phone number or an email.", "err_phone": "The phone number looks wrong.", "err_email": "The email looks wrong.",
           "err_consent": "Please tick to agree.", "err_many": "Too many submissions, please try again later.",
           "done": "Thank you! Your guide is ready", "download": "Download the {g} (PDF)", "mailed": "We have also sent it to {e}.",
           "later": "Your consultant will send you the guide shortly.", "contact": "Your consultant {n} will be in touch soon.",
           "roles": {"parent": "Parent", "student": "Student"},
           "stages": {"hs": "Overseas high school", "ug": "Undergraduate", "pg": "Postgraduate", "camp": "Summer / study camp", "unsure": "Not sure yet"},
           "regions_l": {"us": "USA", "uk": "UK", "ca": "Canada", "au": "Australia / NZ", "hk": "Hong Kong", "sg": "Singapore", "eu": "Other Europe", "unsure": "Not sure yet"}},
}
GUIDE_EN = "Study Guide"


def _lang(request, c):
    l = request.GET.get("lang") or request.POST.get("lang")
    return l if l in T else (c.lang if c and c.lang in T else "zh")


def token(s): return signing.dumps({"s": s.pk}, salt=SALT, compress=True)


def download_url(request, c, s):
    return request.build_absolute_uri(f"/s/{c.code}/guide/pdf?t={token(s)}")


def _ctx(request, c, lang, **kw):
    t = T[lang]
    g = Guide.current()
    gname = g.title if g else "升学指南"
    if lang == "en" and gname == "升学指南": gname = GUIDE_EN
    if lang == "zh": gname = gname.replace("升学指南", "升學指南")
    name = (c.name_en if lang == "en" and c.name_en else c.name_zh) or c.name_en
    return {"t": t, "lang": lang, "c": c, "cname": name, "gname": gname,
            "title": t["title"].format(g=gname), "lead": t["lead"].format(n=name),
            "download_txt": t["download"].format(g=gname), "contact_txt": t["contact"].format(n=name),
            "mailed_txt": t["mailed"].format(e=kw.get("mailed") or ""),
            "roles": [(k, t["roles"][k]) for k, _ in ROLES], "stages": [(k, t["stages"][k]) for k, _ in STAGES],
            "regions": [(k, t["regions_l"][k]) for k, _ in REGIONS], **kw}


@never_cache
@csrf_protect
def survey(request, code):
    c = find(code)
    if not c:  # unknown or departed consultant with nobody to forward to: the website
        return HttpResponseRedirect("/")
    lang = _lang(request, c)
    t = T[lang]
    if request.method != "POST":
        r = render(request, "consultants/survey.html", _ctx(request, c, lang, v={"role": "parent"}, errors=[]))
        r.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
        return r

    p = request.POST
    v = {"name": _clean(p.get("name"), 100), "role": p.get("role") if p.get("role") in dict(ROLES) else "parent",
         "phone": _clean(p.get("phone"), 40), "email": _clean(p.get("email"), 120).lower(), "grade": _clean(p.get("grade"), 50),
         "stage": p.get("stage") if p.get("stage") in dict(STAGES) else "",
         "regions": [x for x in p.getlist("regions") if x in dict(REGIONS)], "consent": bool(p.get("consent"))}
    if p.get("website"):  # honeypot: a robot. Show the thank-you page and store nothing.
        return render(request, "consultants/survey.html", _ctx(request, c, lang, done=True, url="", mailed=""))
    errors = []
    if not v["name"]: errors.append(t["err_name"])
    if not v["phone"] and not v["email"]: errors.append(t["err_contact"])
    if v["phone"] and (len(re.sub(r"\D", "", v["phone"])) < 7 or not re.fullmatch(r"[\d\s+()\-]+", v["phone"])): errors.append(t["err_phone"])
    if v["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v["email"]): errors.append(t["err_email"])
    if not v["consent"]: errors.append(t["err_consent"])
    key = "fvg-survey-" + _ip(request)
    if not errors and cache.get(key, 0) >= LIMIT: errors.append(t["err_many"])
    if errors:
        return render(request, "consultants/survey.html", _ctx(request, c, lang, v=v, errors=errors), status=400)
    cache.set(key, cache.get(key, 0) + 1, WINDOW)

    s = Survey.objects.create(consultant=c, code=c.code, name=v["name"], role=v["role"], phone=v["phone"], email=v["email"][:254],
                              grade=v["grade"], stage=v["stage"], regions=",".join(v["regions"]), lang=lang, ip=_ip(request)[:45])
    from .leads import from_survey
    from . import notify
    try:
        r = from_survey(s)
        notify.new_survey(s, r)
    except Exception:  # never let this break the client's form
        log.exception("survey %s: registration failed", s.pk)
    g = Guide.current()
    url = download_url(request, c, s) if g else ""
    mailed = ""
    if g and s.email:
        notify.send_guide(s, g, url, T[lang], _ctx(request, c, lang)["gname"])
        mailed = s.email
    resp = render(request, "consultants/survey.html", _ctx(request, c, lang, done=True, url=url, mailed=mailed))
    resp.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
    return resp


@never_cache
def pdf(request, code):
    """The guide, for a client who filled in the questionnaire (signed link, valid TOKEN_DAYS days)."""
    try:
        data = signing.loads(request.GET.get("t", ""), salt=SALT, max_age=TOKEN_DAYS * 86400)
    except signing.BadSignature:
        return HttpResponseRedirect(f"/s/{code}/guide")  # expired or wrong: fill in the form again
    if not Survey.objects.filter(pk=data.get("s")).exists(): raise Http404
    g = Guide.current()
    if not g: raise Http404
    try:
        f = g.pdf.open("rb")
    except (OSError, ValueError):
        raise Http404
    return FileResponse(f, content_type="application/pdf", as_attachment=False, filename=f"{g.title}.pdf")

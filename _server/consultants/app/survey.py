"""升学问卷 /s/<code>/survey: the questionnaire a consultant (or their downline) sends after a first talk with the client.
The key point is booking a meeting with a 顾问. On submit the client gets the reward straight away: the 升学时间表 PDF
(download button + an e-mail if they gave one). The book 《升学指南》 is given in person after the meeting (ticked in the 后台).
The client belongs to the consultant whose questionnaire they filled in first (leads.from_survey)."""
import logging
import re
from datetime import date, timedelta

from django.core import signing
from django.core.cache import cache
from django.http import FileResponse, Http404, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from .booking import _clean, _ip
from .models import MODES, REGIONS, ROLES, SLOTS, STAGES, Reward, Survey
from .views import COOKIE, DAYS, find

log = logging.getLogger(__name__)
LIMIT, WINDOW = 5, 600  # at most 5 questionnaires per visitor IP per 10 minutes
SALT, TOKEN_DAYS = "fvg-reward", 30
BOOK_AHEAD = 60  # a meeting can be booked from tomorrow up to this many days ahead

T = {
    "zh": {"html": "zh-HK", "brand": "中昊寰宇", "title": "升學問卷", "reward_default": "升學時間表",
           "lead": "{n} 邀請您填寫這份簡單問卷，並預約與顧問見面。提交後即送您《{g}》：甚麼時候該做甚麼，一目了然。",
           "sec_you": "關於您", "sec_plan": "升學計劃", "sec_meet": "預約與顧問見面",
           "name": "您的稱呼", "role": "您是", "phone": "電話（WhatsApp）", "email": "電郵", "either": "電話或電郵最少填一項，時間表會同時發送到電郵。",
           "grade": "學生現時年級", "grade_ph": "例如：中四／Year 10／高一", "stage": "未來大概計劃", "regions": "意向地區（可多選）",
           "meet_date": "希望見面日期", "meet_slot": "時段", "meet_mode": "見面方式",
           "meet_hint": "顧問會按您選的時間與您確認。", "consent": "我同意中昊寰宇及我的顧問使用以上資料聯絡我，提供升學資訊。",
           "submit": "提交問卷並領取《{g}》", "pick": "請選擇",
           "err_name": "請填寫稱呼。", "err_contact": "請填寫電話或電郵。", "err_phone": "電話號碼不正確。", "err_email": "電郵格式不正確。",
           "err_date": "請選擇明天起 60 天內的見面日期。", "err_slot": "請選擇見面時段。", "err_consent": "請勾選同意。", "err_many": "提交太頻密，請稍後再試。",
           "done": "多謝！已收到您的問卷", "download": "下載《{g}》PDF", "mailed": "我們亦已把時間表發送到 {e}。",
           "later": "《{g}》稍後會由顧問發送給您。", "booked": "您預約的見面時間：{m}", "contact": "您的顧問 {n} 會盡快與您確認。",
           "book": "見面後，顧問會親手送上《升學指南》一本。",
           "roles": {"parent": "家長", "student": "學生本人"},
           "stages": {"hs": "海外高中", "ug": "本科", "pg": "研究生", "camp": "研學／夏校", "unsure": "未確定"},
           "regions_l": {"us": "美國", "uk": "英國", "ca": "加拿大", "au": "澳洲／新西蘭", "hk": "香港", "sg": "新加坡", "eu": "歐洲其他", "unsure": "未確定"},
           "slots": {"am": "上午 10:00–12:00", "pm": "下午 14:00–17:00", "eve": "晚上 19:00–21:00"},
           "modes": {"office": "到公司面談", "online": "網上視像"}},
    "cn": {"html": "zh-CN", "brand": "中昊寰宇", "title": "升学问卷", "reward_default": "升学时间表",
           "lead": "{n} 邀请您填写这份简单问卷，并预约与顾问见面。提交后即送您《{g}》：什么时候该做什么，一目了然。",
           "sec_you": "关于您", "sec_plan": "升学计划", "sec_meet": "预约与顾问见面",
           "name": "您的称呼", "role": "您是", "phone": "电话（微信／WhatsApp）", "email": "邮箱", "either": "电话或邮箱至少填一项，时间表会同时发送到邮箱。",
           "grade": "学生目前年级", "grade_ph": "例如：初三／高一／Year 10", "stage": "未来大概计划", "regions": "意向地区（可多选）",
           "meet_date": "希望见面日期", "meet_slot": "时段", "meet_mode": "见面方式",
           "meet_hint": "顾问会按您选的时间与您确认。", "consent": "我同意中昊寰宇及我的顾问使用以上资料联系我，提供升学信息。",
           "submit": "提交问卷并领取《{g}》", "pick": "请选择",
           "err_name": "请填写称呼。", "err_contact": "请填写电话或邮箱。", "err_phone": "电话号码不正确。", "err_email": "邮箱格式不正确。",
           "err_date": "请选择明天起 60 天内的见面日期。", "err_slot": "请选择见面时段。", "err_consent": "请勾选同意。", "err_many": "提交太频繁，请稍后再试。",
           "done": "谢谢！已收到您的问卷", "download": "下载《{g}》PDF", "mailed": "我们也已把时间表发送到 {e}。",
           "later": "《{g}》稍后会由顾问发送给您。", "booked": "您预约的见面时间：{m}", "contact": "您的顾问 {n} 会尽快与您确认。",
           "book": "见面后，顾问会亲手送上《升学指南》一本。",
           "roles": {"parent": "家长", "student": "学生本人"},
           "stages": {"hs": "海外高中", "ug": "本科", "pg": "研究生", "camp": "研学／夏校", "unsure": "未确定"},
           "regions_l": {"us": "美国", "uk": "英国", "ca": "加拿大", "au": "澳洲／新西兰", "hk": "香港", "sg": "新加坡", "eu": "欧洲其他", "unsure": "未确定"},
           "slots": {"am": "上午 10:00–12:00", "pm": "下午 14:00–17:00", "eve": "晚上 19:00–21:00"},
           "modes": {"office": "到公司面谈", "online": "线上视频"}},
    "en": {"html": "en", "brand": "Firmament Voyage Global", "title": "Study-abroad questionnaire", "reward_default": "Study Timeline",
           "lead": "{n} invites you to answer a few quick questions and book a meeting with our consultant. Submit it and get the {g} straight away: what to do, and when.",
           "sec_you": "About you", "sec_plan": "Your plans", "sec_meet": "Book a meeting with our consultant",
           "name": "Your name", "role": "You are", "phone": "Phone (WhatsApp)", "email": "Email", "either": "Fill in at least a phone or an email. The timeline is also sent to your email.",
           "grade": "Student's current grade", "grade_ph": "e.g. Year 10 / Grade 9", "stage": "Rough plan for the future", "regions": "Destinations (choose any)",
           "meet_date": "Preferred date", "meet_slot": "Time", "meet_mode": "Meeting type",
           "meet_hint": "Your consultant will confirm the time with you.", "consent": "I agree that Firmament Voyage Global and my consultant may contact me with study-abroad information.",
           "submit": "Submit and get the {g}", "pick": "Please choose",
           "err_name": "Please enter your name.", "err_contact": "Please enter a phone number or an email.", "err_phone": "The phone number looks wrong.", "err_email": "The email looks wrong.",
           "err_date": "Please choose a date from tomorrow up to 60 days ahead.", "err_slot": "Please choose a time.", "err_consent": "Please tick to agree.", "err_many": "Too many submissions, please try again later.",
           "done": "Thank you! We have your answers", "download": "Download the {g} (PDF)", "mailed": "We have also sent it to {e}.",
           "later": "Your consultant will send you the {g} shortly.", "booked": "Your meeting: {m}", "contact": "Your consultant {n} will confirm it with you soon.",
           "book": "After the meeting, the consultant will give you a copy of our book, the Study Guide.",
           "roles": {"parent": "Parent", "student": "Student"},
           "stages": {"hs": "Overseas high school", "ug": "Undergraduate", "pg": "Postgraduate", "camp": "Summer / study camp", "unsure": "Not sure yet"},
           "regions_l": {"us": "USA", "uk": "UK", "ca": "Canada", "au": "Australia / NZ", "hk": "Hong Kong", "sg": "Singapore", "eu": "Other Europe", "unsure": "Not sure yet"},
           "slots": {"am": "Morning 10:00–12:00", "pm": "Afternoon 14:00–17:00", "eve": "Evening 19:00–21:00"},
           "modes": {"office": "At our office", "online": "Video call"}},
}


def _lang(request, c):
    l = request.GET.get("lang") or request.POST.get("lang")
    return l if l in T else (c.lang if c and c.lang in T else "zh")


def token(s): return signing.dumps({"s": s.pk}, salt=SALT, compress=True)


def download_url(request, c, s):
    return request.build_absolute_uri(f"/s/{c.code}/survey/pdf?t={token(s)}")


def reward_name(lang):
    g = Reward.current()
    n = g.title if g else "升学时间表"
    if n == "升学时间表": return T[lang]["reward_default"]
    return n


def meeting_text(s, lang):
    t = T[lang]
    if not s.meet_date: return ""
    return " · ".join(x for x in (f"{s.meet_date:%Y-%m-%d}", t["slots"].get(s.meet_slot, ""), t["modes"].get(s.meet_mode, "")) if x)


def _ctx(request, c, lang, **kw):
    t = T[lang]
    g = reward_name(lang)
    name = (c.name_en if lang == "en" and c.name_en else c.name_zh) or c.name_en
    today = timezone.localdate()
    return {"t": t, "lang": lang, "c": c, "cname": name, "gname": g,
            "title": t["title"], "lead": t["lead"].format(n=name, g=g), "submit_txt": t["submit"].format(g=g),
            "download_txt": t["download"].format(g=g), "contact_txt": t["contact"].format(n=name),
            "later_txt": t["later"].format(g=g), "mailed_txt": t["mailed"].format(e=kw.get("mailed") or ""),
            "booked_txt": t["booked"].format(m=kw.get("meeting") or ""),
            "min_date": f"{today + timedelta(days=1):%Y-%m-%d}", "max_date": f"{today + timedelta(days=BOOK_AHEAD):%Y-%m-%d}",
            "roles": [(k, t["roles"][k]) for k, _ in ROLES], "stages": [(k, t["stages"][k]) for k, _ in STAGES],
            "regions": [(k, t["regions_l"][k]) for k, _ in REGIONS], "slots": [(k, t["slots"][k]) for k, _ in SLOTS],
            "modes": [(k, t["modes"][k]) for k, _ in MODES], **kw}


def _date(v):
    try:
        return date.fromisoformat((v or "").strip())
    except ValueError:
        return None


@never_cache
@csrf_protect
def survey(request, code):
    c = find(code)
    if not c:  # unknown or departed consultant with nobody to forward to: the website
        return HttpResponseRedirect("/")
    from .views import wjx_url
    if request.method != "POST" and wjx_url():  # the questionnaire now lives on 问卷星: old links and QR codes go there
        r = HttpResponseRedirect(wjx_url(c))
        r.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
        return r
    lang = _lang(request, c)
    t = T[lang]
    if request.method != "POST":
        r = render(request, "consultants/survey.html", _ctx(request, c, lang, v={"role": "parent", "meet_mode": "office"}, errors=[]))
        r.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
        return r

    p = request.POST
    v = {"name": _clean(p.get("name"), 100), "role": p.get("role") if p.get("role") in dict(ROLES) else "parent",
         "phone": _clean(p.get("phone"), 40), "email": _clean(p.get("email"), 120).lower(), "grade": _clean(p.get("grade"), 50),
         "stage": p.get("stage") if p.get("stage") in dict(STAGES) else "",
         "regions": [x for x in p.getlist("regions") if x in dict(REGIONS)],
         "meet_date": _clean(p.get("meet_date"), 10), "meet_slot": p.get("meet_slot") if p.get("meet_slot") in dict(SLOTS) else "",
         "meet_mode": p.get("meet_mode") if p.get("meet_mode") in dict(MODES) else "office", "consent": bool(p.get("consent"))}
    if p.get("website"):  # honeypot: a robot. Show the thank-you page and store nothing.
        return render(request, "consultants/survey.html", _ctx(request, c, lang, done=True, url="", mailed=""))
    errors = []
    if not v["name"]: errors.append(t["err_name"])
    if not v["phone"] and not v["email"]: errors.append(t["err_contact"])
    if v["phone"] and (len(re.sub(r"\D", "", v["phone"])) < 7 or not re.fullmatch(r"[\d\s+()\-]+", v["phone"])): errors.append(t["err_phone"])
    if v["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v["email"]): errors.append(t["err_email"])
    d, today = _date(v["meet_date"]), timezone.localdate()
    if not d or not (today < d <= today + timedelta(days=BOOK_AHEAD)): errors.append(t["err_date"])
    if not v["meet_slot"]: errors.append(t["err_slot"])
    if not v["consent"]: errors.append(t["err_consent"])
    key = "fvg-survey-" + _ip(request)
    if not errors and cache.get(key, 0) >= LIMIT: errors.append(t["err_many"])
    if errors:
        return render(request, "consultants/survey.html", _ctx(request, c, lang, v=v, errors=errors), status=400)
    cache.set(key, cache.get(key, 0) + 1, WINDOW)

    s = Survey.objects.create(consultant=c, code=c.code, name=v["name"], role=v["role"], phone=v["phone"], email=v["email"][:254],
                              grade=v["grade"], stage=v["stage"], regions=",".join(v["regions"]),
                              meet_date=d, meet_slot=v["meet_slot"], meet_mode=v["meet_mode"], lang=lang, ip=_ip(request)[:45])
    from .leads import from_survey
    from . import notify
    try:
        r = from_survey(s)
        notify.new_survey(s, r)
    except Exception:  # never let this break the client's form
        log.exception("survey %s: registration failed", s.pk)
    g = Reward.current()
    url = download_url(request, c, s) if g else ""
    meeting = meeting_text(s, lang)
    mailed = ""
    if g and s.email:
        notify.send_reward(s, g, url, T[lang], reward_name(lang), meeting)
        mailed = s.email
    resp = render(request, "consultants/survey.html", _ctx(request, c, lang, done=True, url=url, mailed=mailed, meeting=meeting))
    resp.set_cookie(COOKIE, c.code, max_age=DAYS * 86400, samesite="Lax", httponly=True, secure=request.is_secure())
    return resp


@never_cache
def pdf(request, code):
    """The 升学时间表, for a client who filled in the questionnaire (signed link, valid TOKEN_DAYS days)."""
    try:
        data = signing.loads(request.GET.get("t", ""), salt=SALT, max_age=TOKEN_DAYS * 86400)
    except signing.BadSignature:
        return HttpResponseRedirect(f"/s/{code}/survey")  # expired or wrong: fill in the form again
    if not Survey.objects.filter(pk=data.get("s")).exists(): raise Http404
    g = Reward.current()
    if not g: raise Http404
    try:
        f = g.pdf.open("rb")
    except (OSError, ValueError):
        raise Http404
    return FileResponse(f, content_type="application/pdf", as_attachment=False, filename=f"{g.title}.pdf")

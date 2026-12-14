"""Lead registration rules (获客报备).
The same 服务对象 (student) = same name AND (same phone OR same last 4 ID digits), unless both genders are filled in and differ.
A parent with two children = two students. The first registration wins while it is protected:
protection lasts LEAD_PROTECT_DAYS (default 90) after the last follow-up; signed students stay protected."""
import re

from django.utils import timezone

from .models import Referral


def norm_name(s): return re.sub(r"\s+", "", s or "").lower()


def norm_phone(s):
    d = re.sub(r"\D", "", s or "")
    return d[-8:] if len(d) >= 8 else d  # last 8 digits: same number with or without +852 / +86


def norm_id(s): return re.sub(r"[^0-9A-Za-z]", "", s or "").upper()[-4:]


def matches(name, gender="", phone="", id4="", exclude_pk=None):
    """Existing (not released) records of the same student."""
    n, p, i = norm_name(name), norm_phone(phone), norm_id(id4)
    if not n or not (p or i): return []
    out = []
    for r in Referral.objects.exclude(pk=exclude_pk).exclude(status="released").select_related("consultant"):
        if norm_name(r.student_name) != n: continue
        if gender and r.gender and gender != r.gender: continue
        if (p and norm_phone(r.phone) == p) or (i and norm_id(r.id_last4) == i):
            out.append(r)
    return out


def siblings(phone, name, exclude_pk=None):
    """Other students registered with the same phone (e.g. a brother or sister) - for information only."""
    p, n = norm_phone(phone), norm_name(name)
    if not p: return []
    return [r for r in Referral.objects.exclude(pk=exclude_pk).exclude(status="released")
            if norm_phone(r.phone) == p and norm_name(r.student_name) != n]


def note(obj, text):
    stamp = timezone.localtime().strftime("%Y-%m-%d")
    obj.notes = (obj.notes.rstrip() + "\n" if obj.notes.strip() else "") + f"[{stamp}] {text}"


def release(old, by):
    """An expired record that someone else has now registered."""
    old.status = "released"
    note(old, f"保护期已过，由 {by} 重新报备。")
    old.save(update_fields=["status", "notes", "updated_at"])


def from_enquiry(e, consultant=None, code=""):
    """A website booking form was submitted: register (or attach to) the student it is about."""
    f = lambda k: (getattr(e, k, "") or "")
    disp = lambda k: (getattr(e, f"get_{k}_display")() if hasattr(e, f"get_{k}_display") else f(k))
    existing = Referral.objects.filter(enquiry_ids__contains=f",{e.pk},").first()
    if existing: return existing
    found = matches(f("student_name"), "", f("phone"))
    prot = [m for m in found if m.is_protected()]
    if prot:  # first registration wins
        m = prot[0]
        m.add_enquiry(e.pk)
        note(m, f"客户再次经官网提交查询（#{e.pk}{'，经 ' + code + ' 链接' if code else ''}）。")
        m.save()
        return m
    open_ = [m for m in found if not m.consultant_id]
    if open_:  # not yet assigned: attach, and give it to the consultant whose link was used
        m = open_[0]
        m.add_enquiry(e.pk)
        if consultant:
            m.consultant, m.code, m.source, m.last_activity = consultant, code, "link", timezone.now()
        m.save()
        return m
    if found and not consultant:  # expired registration, no new consultant: keep the history together
        m = found[0]
        m.add_enquiry(e.pk)
        note(m, f"客户再次经官网提交查询（#{e.pk}），保护期已过，可由公司重新分派。")
        m.save()
        return m
    r = Referral(consultant=consultant, code=code, source="link" if consultant else "website",
                 student_name=f("student_name"), parent_name=f("parent_name"), phone=f("phone"), email=f("email"),
                 school=f("school"), grade=str(disp("grade"))[:50], interest=str(disp("service"))[:200],
                 last_activity=timezone.now() if consultant else None)
    r.add_enquiry(e.pk)
    if f("message"): r.notes = f"客户留言：{f('message')}"
    r.save()
    for m in found:  # older, expired registrations of the same student
        release(m, consultant.name_zh if consultant else "官网新查询")
    return r


def norm_email(s): return (s or "").strip().lower()


def same_client(phone="", email=""):
    """Existing (not released) records of the same client: same phone (last 8 digits) or same e-mail. Oldest first."""
    p, m = norm_phone(phone), norm_email(email)
    if len(p) < 7: p = ""
    if not p and not m: return []
    return [r for r in Referral.objects.exclude(status="released").select_related("consultant").order_by("created_at", "pk")
            if (p and norm_phone(r.phone) == p) or (m and norm_email(r.email) == m)]


def from_survey(s):
    """A questionnaire was submitted through consultant s.consultant's link. The client belongs to whoever's link they used FIRST:
    - the client is already registered to a consultant: that stays (a later questionnaire via another link changes nothing);
    - registered but nobody's yet (e.g. a website enquiry without a link): it now goes to this consultant;
    - new client: registered to this consultant.
    Sets s.referral / s.owner / s.first and returns the 客户报备."""
    from .models import Survey
    c = s.consultant
    found = same_client(s.phone, s.email)
    region_txt = s.regions_display()
    interest = " · ".join(x for x in (s.get_stage_display() if s.stage else "", region_txt) if x)[:200]
    who = f"{c.name_zh}（{c.code}）" if c else "未知链接"
    owned = [r for r in found if r.consultant_id]
    earlier = Survey.objects.filter(referral__in=found).exclude(pk=s.pk).exists() if found else False
    if owned:
        r = owned[0]
        note(r, f"客户再次填写问卷（经 {who} 的链接）。归属不变，仍属 {r.consultant.name_zh}。")
        r.save()
        s.first = False
    elif found:
        r = found[0]
        if c:
            r.consultant, r.code, r.source, r.last_activity = c, c.code, "survey", timezone.now()
        note(r, f"客户经 {who} 的问卷链接提交问卷。")
        r.save()
        s.first = not earlier
    else:
        r = Referral(consultant=c, code=c.code if c else "", source="survey",
                     student_name=s.name if s.role == "student" else "", parent_name=s.name if s.role == "parent" else "",
                     phone=s.phone, email=s.email, grade=s.grade, interest=interest,
                     last_activity=timezone.now() if c else None)
        note(r, f"客户经 {who} 的问卷链接提交问卷，已获赠升学指南。")
        r.save()
        s.first = True
    changed = []
    for f, v in (("phone", s.phone), ("email", s.email), ("grade", s.grade), ("interest", interest)):
        if v and not getattr(r, f): setattr(r, f, v); changed.append(f)
    if changed: r.save(update_fields=changed + ["updated_at"])
    s.referral, s.owner = r, r.consultant
    s.save(update_fields=["referral", "owner", "first"])
    return r

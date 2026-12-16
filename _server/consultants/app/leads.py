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
    """A 升学问卷 was submitted through consultant s.consultant's link. The client belongs to the consultant whose
    questionnaire they filled in FIRST - only questionnaires count (an earlier 客户报备 by hand does not):
    - an earlier questionnaire of the same client (same phone or e-mail) exists: its consultant keeps the client;
    - this is the client's first questionnaire: the client goes to this consultant, also if someone had registered them
      by hand before (that record is moved over, with a note) - except a client already 已签约, which is left as it is.
    Sets s.referral / s.owner / s.first and returns the 客户报备."""
    from .models import Survey
    c = s.consultant
    p, m = norm_phone(s.phone), norm_email(s.email)
    if len(p) < 7: p = ""
    earlier = [x for x in Survey.objects.exclude(pk=s.pk).select_related("consultant", "referral").order_by("created_at", "pk")
               if (p and norm_phone(x.phone) == p) or (m and norm_email(x.email) == m)]
    first = earlier[0] if earlier else None
    owner = (first.consultant.current() if first.consultant else None) if first else c
    owner = owner or c
    region_txt = s.regions_display()
    interest = " · ".join(x for x in (s.get_stage_display() if s.stage else "", region_txt) if x)[:200]
    who = f"{c.name_zh}（{c.code}）" if c else "未知链接"
    found = same_client(s.phone, s.email)
    r = first.referral if first and first.referral_id and first.referral.status != "released" else None
    if r is None:
        mine = [x for x in found if owner and x.consultant_id == owner.pk]
        r = mine[0] if mine else (found[0] if found else None)
    if r is None:
        r = Referral(consultant=owner, code=owner.code if owner else "", source="survey",
                     student_name=s.name if s.role == "student" else "", parent_name=s.name if s.role == "parent" else "",
                     phone=s.phone, email=s.email, grade=s.grade, interest=interest,
                     last_activity=timezone.now() if owner else None)
        note(r, f"客户经 {who} 的问卷链接提交问卷，已获赠升学时间表。")
    elif first:
        note(r, f"客户再次填写问卷（经 {who} 的链接）。以最早的问卷为准，归属 {owner.name_zh if owner else '—'}。")
    else:
        note(r, f"客户经 {who} 的问卷链接提交第一份问卷。")
    if owner and r.consultant_id != owner.pk:
        if r.pk and r.status == "signed":
            note(r, f"（已签约，归属保持 {r.consultant.name_zh if r.consultant else '—'}，未按问卷改为 {owner.name_zh}，请公司确认。）")
        else:
            if r.pk:
                note(r, f"按最早问卷，归属由 {r.consultant.name_zh if r.consultant else '未分派'} 改为 {owner.name_zh}。")
            r.consultant, r.code, r.source, r.last_activity = owner, owner.code, "survey", timezone.now()
    if s.meet_date and r.status != "signed":  # the meeting booked in the questionnaire
        note(r, f"客户预约与两位升学顾问见面：{s.meeting_display()}。")
        if r.status in ("new", "contacted", "closed"): r.status = "meeting"
        if not r.next_date or r.next_date < timezone.localdate() or s.meet_date < r.next_date: r.next_date = s.meet_date
    r.save()
    changed = []
    for f, v in (("phone", s.phone), ("email", s.email), ("grade", s.grade), ("interest", interest)):
        if v and not getattr(r, f): setattr(r, f, v); changed.append(f)
    if changed: r.save(update_fields=changed + ["updated_at"])
    s.referral, s.owner, s.first = r, owner, first is None
    s.save(update_fields=["referral", "owner", "first"])
    return r

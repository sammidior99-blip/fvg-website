"""E-mail alerts (新预约 / 新报备 / 分派) and the daily follow-up digest.
Sending never blocks or breaks the website: instant alerts go out in a background thread after the
database has saved, and any failure is only written to the log."""
import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone
from django.utils.html import escape

log = logging.getLogger(__name__)
OPEN = ("signed", "closed", "released")  # statuses that need no more follow-up
WARN_DAYS = (14, 7, 3, 1, 0)  # remind on these days before the protection period ends


def site(): return getattr(settings, "LEAD_SITE_URL", "https://summitbrilliance.com")
def company(): return list(getattr(settings, "LEAD_NOTIFY_EMAILS", []))
def lead_url(r): return f"{site()}/admin/consultants/referral/{r.pk}/change/"


def consultant_email(c):
    if not c or not c.active: return ""
    return c.email or (c.user.email if c.user_id and c.user and c.user.email else "")


def send(to, subject, rows, intro="", sync=False, raise_errors=False):
    """rows: list of (label, value) or a ready HTML string. sync=False: send in the background after commit."""
    to = sorted({t for t in to if t})
    if not to: return 0
    if isinstance(rows, str):
        body_html, body_txt = rows, ""
    else:
        body_html = "".join(f'<tr><td style="padding:4px 12px 4px 0;color:#667;white-space:nowrap;vertical-align:top">{escape(k)}</td>'
                            f'<td style="padding:4px 0">{v if getattr(v, "__html__", None) else escape(v)}</td></tr>'
                            for k, v in rows if v not in (None, ""))
        body_html = f"<table>{body_html}</table>"
        body_txt = "\n".join(f"{k}：{v}" for k, v in rows if v not in (None, ""))
    html = (f'<div style="font-family:system-ui,-apple-system,sans-serif;color:#0F2340;font-size:14px;line-height:1.6">'
            f'{f"<p>{escape(intro)}</p>" if intro else ""}{body_html}'
            f'<p style="color:#99a;font-size:12px;margin-top:24px">中昊寰宇 summitbrilliance.com 后台自动通知</p></div>')
    import re
    text = (intro + "\n\n" if intro else "") + (body_txt or re.sub(r"<[^>]+>", " ", body_html))

    def go():
        try:
            m = EmailMultiAlternatives(subject, text, None, to)
            m.attach_alternative(html, "text/html")
            return m.send()
        except Exception:
            if raise_errors: raise
            log.exception("mail failed: %s -> %s", subject, to)
            return 0
    if sync: return go()
    transaction.on_commit(lambda: threading.Thread(target=go, daemon=True).start())
    return len(to)


def _lead_rows(r):
    from django.utils.safestring import mark_safe
    return [("服务对象", f"{r.student_name}{'（' + r.get_gender_display() + '）' if r.gender else ''}"),
            ("年级 / 学校", " · ".join(x for x in (r.grade, r.school) if x)),
            ("家长", r.parent_name), ("电话", r.phone), ("微信", r.wechat), ("邮箱", r.email),
            ("感兴趣的服务", r.interest),
            ("合作方式", r.get_coop_type_display() + (f"：{r.coop_name}" if r.coop_name else "")),
            ("报备顾问", f"{r.consultant.name_zh}（{r.consultant.code}）" if r.consultant else "未分派"),
            ("进度", r.get_status_display()),
            ("备注", r.notes[-600:]),
            ("后台", mark_safe(f'<a href="{escape(lead_url(r))}">打开这个报备</a>'))]


def new_enquiry(e, r, consultant=None):
    """A website booking form was submitted (r = the 客户报备 it was registered under)."""
    try:
        who = r.student_name or r.parent_name or "客户"
        rows = [("查询编号", f"#{e.pk}"), ("客户留言", getattr(e, "message", "") or "")] + _lead_rows(r)
        if r.consultant and r.consultant != consultant:  # an existing, protected registration of another consultant
            intro = "这位服务对象已有报备，查询已并入原有记录。"
        elif consultant:
            intro = f"客户经 {consultant.name_zh} 的专属链接提交了预约。"
        else:
            intro = "客户没有经顾问链接提交，请到后台分派给顾问。"
        send(company(), f"【新预约】{who} · {r.consultant.name_zh if r.consultant else '未分派'}", rows, intro)
        if r.consultant:
            send([consultant_email(r.consultant)], f"【新预约】{who}", rows,
                 f"{r.consultant.name_zh} 你好，你的客户经官网提交了预约，请尽快联系。")
    except Exception:
        log.exception("new_enquiry alert failed")


def new_referral(r, by_company=False):
    """A consultant (or the company) entered a 客户报备 by hand."""
    try:
        who = r.student_name or r.parent_name or "客户"
        if not by_company:
            send(company(), f"【新报备】{who} · {r.consultant.name_zh if r.consultant else '—'}", _lead_rows(r))
        elif r.consultant:
            assigned(r)
    except Exception:
        log.exception("new_referral alert failed")


def assigned(r):
    """The company gave a lead to a consultant."""
    try:
        if not r.consultant: return
        send([consultant_email(r.consultant)], f"【公司分派】{r.student_name or r.parent_name or '客户'}", _lead_rows(r),
             f"{r.consultant.name_zh} 你好，公司把以下客户分派给你，请尽快联系。")
    except Exception:
        log.exception("assigned alert failed")


# ------------------------------------------------------------------ daily digest

def digest_data(today=None):
    """Per consultant: overdue / due today / protection ending soon, plus unassigned website leads for the company."""
    from .models import Referral
    today = today or timezone.localdate()
    out = {}
    unassigned = []
    for r in Referral.objects.exclude(status__in=OPEN).select_related("consultant", "consultant__user"):
        if not r.consultant_id:
            if timezone.localdate(r.created_at) <= today - timedelta(days=1): unassigned.append(r)
            continue
        d = out.setdefault(r.consultant, {"overdue": [], "today": [], "expiring": []})
        if r.next_date and r.next_date < today: d["overdue"].append(r)
        elif r.next_date == today: d["today"].append(r)
        u = r.protected_until()
        if u not in (None, "permanent") and (u - today).days in WARN_DAYS: d["expiring"].append(r)
    return {c: d for c, d in out.items() if any(d.values())}, unassigned


def _table(rs, today, extra):
    from django.utils.html import format_html
    head = "".join(f'<th style="text-align:left;padding:4px 10px;border-bottom:1px solid #dde">{h}</th>'
                   for h in ("服务对象", "家长 / 电话", "进度", extra))
    body = ""
    for r in rs:
        if extra == "保护期至":
            u = r.protected_until(); x = f"{u:%Y-%m-%d}（尚余 {(u - today).days} 天）"
        elif extra == "报备时间":
            x = f"{timezone.localtime(r.created_at):%Y-%m-%d}"
        else:
            x = f"{r.next_date:%Y-%m-%d}" + (f"（逾期 {(today - r.next_date).days} 天）" if r.next_date < today else "")
        body += format_html('<tr><td style="padding:4px 10px"><a href="{}">{}</a></td><td style="padding:4px 10px">{}</td>'
                            '<td style="padding:4px 10px">{}</td><td style="padding:4px 10px">{}</td></tr>',
                            lead_url(r), r.student_name or "—", " ".join(x for x in (r.parent_name, r.phone) if x) or "—",
                            r.get_status_display(), x)
    return f'<table style="border-collapse:collapse;margin-bottom:18px"><tr>{head}</tr>{body}</table>'


def _sections(d, today, with_consultant=False):
    html = ""
    for key, title, extra in (("overdue", "已逾期", "下次跟进日期"), ("today", "今天要跟进", "下次跟进日期"),
                              ("expiring", "保护期快到（到期后其他顾问可重新报备；更新跟进可延长保护）", "保护期至")):
        if d.get(key):
            html += f'<h3 style="font-size:15px;margin:16px 0 6px">{title}（{len(d[key])}）</h3>' + _table(d[key], today, extra)
    return html


def send_digest(today=None, dry_run=False, stdout=None):
    today = today or timezone.localdate()
    per, unassigned = digest_data(today)
    sent = 0
    say = (lambda s: stdout.write(s)) if stdout else (lambda s: None)
    for c, d in per.items():
        to = consultant_email(c)
        n = sum(len(v) for v in d.values())
        subj = f"【跟进提醒 {today:%m-%d}】逾期 {len(d['overdue'])} · 今天 {len(d['today'])} · 保护期快到 {len(d['expiring'])}"
        say(f"{c.code} {c.name_zh} <{to or '没有邮箱'}>: {n} items")
        if to and not dry_run:
            sent += send([to], subj, _sections(d, today), f"{c.name_zh} 你好，以下是今天需要处理的客户。", sync=True)
    # company summary
    html = ""
    for c, d in per.items():
        if d["overdue"] or d["expiring"]:
            html += f'<h2 style="font-size:16px;margin:22px 0 4px">{escape(c.name_zh)}（{escape(c.code)}）</h2>' + \
                    _sections({"overdue": d["overdue"], "expiring": d["expiring"]}, today)
    if unassigned:
        html += f'<h2 style="font-size:16px;margin:22px 0 4px">未分派的官网预约（{len(unassigned)}）</h2>' + _table(unassigned, today, "报备时间")
    total_over = sum(len(d["overdue"]) for d in per.values())
    say(f"company <{', '.join(company()) or '未设置 NOTIFY_EMAILS'}>: overdue {total_over}, unassigned {len(unassigned)}")
    if html and company() and not dry_run:
        sent += send(company(), f"【每日跟进总表 {today:%m-%d}】逾期 {total_over} · 未分派 {len(unassigned)}", html, sync=True)
    return sent


# ------------------------------------------------------------------ 请示与反馈
def msg_url(m): return f"{site()}/admin/consultants/message/{m.pk}/change/"


def _msg_rows(m):
    return [("提交人", f"{m.sender.name_zh}（{m.sender.code}）" if m.sender else "—"), ("发给", m.to_label()), ("类别", m.get_kind_display()),
            ("主题", m.subject), ("内容", m.content), ("相关客户", m.referral.student_name if m.referral else ""),
            ("回复", m.reply), ("处理状态", m.get_status_display()), ("打开", msg_url(m))]


def new_message(m):
    """A consultant sent a 请示与反馈: tell their 推荐人, or the company."""
    try:
        to = [consultant_email(m.to_consultant)] if m.to_consultant_id else company()
        send(to, f"【请示与反馈】{m.get_kind_display()}：{m.subject}", _msg_rows(m), "有一条新的请示与反馈，请登录后台查看并回复。")
    except Exception:
        log.exception("new_message alert failed")


def message_replied(m):
    """The 推荐人 or the company replied: tell the consultant who asked."""
    try:
        send([consultant_email(m.sender)], f"【已回复】{m.subject}", _msg_rows(m), f"{m.sender.name_zh if m.sender else ''} 你好，你的请示与反馈有回复。")
    except Exception:
        log.exception("message_replied alert failed")


# ------------------------------------------------------------------ 推荐新顾问
def app_url(a): return f"{site()}/admin/consultants/application/{a.pk}/change/"


def new_application(a):
    try:
        send(company(), f"【推荐新顾问】{a.applicant.name_zh if a.applicant else '—'} 推荐 {a.name_zh}",
             [("推荐人", f"{a.applicant.name_zh}（{a.applicant.code}）" if a.applicant else "—"), ("姓名", a.name_zh), ("电话", a.phone),
              ("微信号", a.wechat_id), ("邮箱", a.email), ("推荐说明", a.note), ("审批", app_url(a))],
             "有一个新的推荐新顾问申请，请登录后台审批。")
    except Exception:
        log.exception("new_application alert failed")


def application_decided(a):
    """Tell the applicant: approved (with the login details to pass on) or rejected."""
    try:
        if not a.applicant: return
        if a.status == "approved" and a.consultant:
            u = a.consultant.user
            rows = [("新顾问", a.name_zh), ("链接代号", a.consultant.code), ("专属链接", f"{site()}/s/{a.consultant.code}"),
                    ("后台网址", f"{site()}/admin/"), ("登录名称", u.get_username() if u else ""), ("初始密码", a.temp_password),
                    ("提醒", "请私下转交给新顾问；首次登录后系统会要求修改密码。")]
            send([consultant_email(a.applicant)], f"【已批准】{a.name_zh} 已开通顾问账号", rows,
                 f"{a.applicant.name_zh} 你好，你推荐的 {a.name_zh} 已获批准，账号资料如下：")
        elif a.status == "rejected":
            send([consultant_email(a.applicant)], f"【未获批准】推荐新顾问：{a.name_zh}",
                 [("姓名", a.name_zh), ("原因", a.reject_reason or "—")], f"{a.applicant.name_zh} 你好，你的推荐新顾问申请未获批准。")
    except Exception:
        log.exception("application_decided alert failed")


# ------------------------------------------------------------------ 升学问卷
def survey_url(s): return f"{site()}/admin/consultants/survey/{s.pk}/change/"


def new_survey(s, r):
    """A client filled in a consultant's 升学问卷: tell the company, and the consultant the client belongs to."""
    try:
        who = s.name or "客户"
        rows = [("预约见面", s.meeting_display() or "—"), ("称呼", f"{s.name}（{s.get_role_display()}）"), ("电话", s.phone), ("邮箱", s.email),
                ("学生年级", s.grade), ("未来大概计划", s.get_stage_display() if s.stage else ""), ("意向地区", s.regions_display()),
                ("经谁的问卷", f"{s.consultant.name_zh}（{s.consultant.code}）" if s.consultant else "—")] + _lead_rows(r)
        if r.consultant and s.consultant and r.consultant_id != s.consultant_id:
            intro = f"这位客户已属于 {r.consultant.name_zh}（较早填写其问卷），这次经 {s.consultant.name_zh} 的问卷再次填写，归属不变。"
        elif r.consultant:
            intro = f"客户填写了 {r.consultant.name_zh} 的升学问卷，已获赠升学时间表，归属 {r.consultant.name_zh}。"
        else:
            intro = "客户填写了升学问卷，但未有归属顾问，请到后台分派。"
        intro += f"预约见面：{s.meeting_display()}，请安排两位升学顾问并与客户确认；见面后赠送《升学指南》。" if s.meet_date else ""
        send(company(), f"【升学问卷】{who} · {s.meeting_display() or '未预约'} · {r.consultant.name_zh if r.consultant else '未分派'}", rows, intro)
        if r.consultant:
            send([consultant_email(r.consultant)], f"【升学问卷】{who} 预约 {s.meeting_display() or '—'}", rows,
                 f"{r.consultant.name_zh} 你好，{intro}")
    except Exception:
        log.exception("new_survey alert failed")


def send_reward(s, g, url, t, gname, meeting=""):
    """E-mail the 升学时间表 to the client: the PDF attached (if not too big), the download link and the meeting they booked."""
    if not s.email: return

    def go():
        from .models import Survey
        try:
            name = s.name
            if t["html"] == "en":
                subject = f"Your {gname}"
                body = (f"Dear {name},\n\nThank you for filling in our questionnaire. Your {gname} is attached; you can also download it here (link valid for 30 days):\n{url}\n\n"
                        + (f"Your meeting with two of our education consultants: {meeting}. Your consultant will confirm it with you, and you will receive our book, the Study Guide, at the meeting.\n\n" if meeting else "")
                        + "Firmament Voyage Global")
            elif t["html"] == "zh-CN":
                subject = f"您的《{gname}》"
                body = (f"{name} 您好：\n\n谢谢您填写升学问卷。附件是您的《{gname}》，也可以用以下链接下载（30 天内有效）：\n{url}\n\n"
                        + (f"您预约与两位升学顾问见面：{meeting}。顾问会与您确认时间，见面后会送上《升学指南》一本。\n\n" if meeting else "") + "中昊寰宇")
            else:
                subject = f"您的《{gname}》"
                body = (f"{name} 您好：\n\n多謝您填寫升學問卷。附件是您的《{gname}》，亦可用以下連結下載（30 天內有效）：\n{url}\n\n"
                        + (f"您預約與兩位升學顧問見面：{meeting}。顧問會與您確認時間，見面後會送上《升學指南》一本。\n\n" if meeting else "") + "中昊寰宇")
            from django.core.mail import EmailMessage
            m = EmailMessage(subject, body, None, [s.email])
            try:
                if g.pdf.size <= 8 * 1024 * 1024:
                    with g.pdf.open("rb") as f: m.attach(f"{gname}.pdf", f.read(), "application/pdf")
            except OSError:
                pass
            if m.send(): Survey.objects.filter(pk=s.pk).update(reward_sent=True)
        except Exception:
            log.exception("reward mail failed for survey %s", s.pk)
    transaction.on_commit(lambda: threading.Thread(target=go, daemon=True).start())

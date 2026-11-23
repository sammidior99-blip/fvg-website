"""Automatic change history (修改紀錄) for 客戶報備.
Every save or delete of a Referral, from any path (admin form, website booking form, company assignment actions,
release after the protection period, sync_leads), is compared with the values loaded from the database and written
to ReferralLog together with the logged-in user (from the current request) or 「系統」."""
import threading
from decimal import Decimal

from django.db.models.signals import post_delete, post_init, post_save, pre_delete

from .middleware import current_request
from .models import Deal, FollowUp, Referral, ReferralLog

SKIP = {"id", "created_at", "updated_at", "enquiry_ids", "last_activity"}


def tracked():
    return [f for f in Referral._meta.concrete_fields if f.name not in SKIP]


def snapshot(obj):
    return {f.attname: getattr(obj, f.attname, None) for f in tracked()}


def show(obj, f, v):
    """Human-readable value of field f for value v."""
    if v in (None, ""): return ""
    if f.is_relation:
        o = f.related_model._base_manager.filter(pk=v).first()
        return str(o) if o else f"#{v}"
    if f.choices: return str(dict(f.flatchoices).get(v, v))
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) and f.get_internal_type() == "DecimalField": return f"{Decimal(v):,.2f}"
    if hasattr(v, "isoformat"): return v.isoformat()
    return str(v)


def who():
    """(user, display name) of whoever is making the change."""
    req = current_request()
    u = getattr(req, "user", None) if req is not None else None
    if u is not None and u.is_authenticated:
        from .models import Consultant
        c = Consultant.objects.filter(user=u).first()
        name = f"{c.name_zh}（{c.code}）" if c else (u.get_full_name() or u.get_username())
        return u, name + ("" if c else "（公司）" if u.is_superuser else "")
    if req is not None and not req.path.startswith("/admin"): return None, "系統：官網表格"
    return None, "系統"


def diff(obj, before):
    out = []
    for f in tracked():
        old, new = before.get(f.attname), getattr(obj, f.attname, None)
        if old == new or (old in (None, "") and new in (None, "")): continue
        o, n = show(obj, f, old), show(obj, f, new)
        if o == n: continue
        if f.name == "notes" and o and n.startswith(o):  # notes are usually appended: keep only the new part
            o, n = "（之前內容不變）", "＋ " + n[len(o):].strip()
        out.append([str(f.verbose_name), o, n])
    return out


def remember(sender, instance, **kw):
    instance._fvg_before = snapshot(instance) if instance.pk else None


def saved(sender, instance, created, raw=False, **kw):
    if raw: return
    for author, text in getattr(instance, "_fvg_pending_notes", []):  # leads.note() on a record not saved yet
        FollowUp.objects.create(referral=instance, author=author, text=text)
    instance._fvg_pending_notes = []
    before = getattr(instance, "_fvg_before", None)
    user, actor = who()
    if created or before is None:
        ch = [[str(f.verbose_name), "", show(instance, f, getattr(instance, f.attname))] for f in tracked()
              if getattr(instance, f.attname) not in (None, "") and f.name != "currency"]
        action = "create"
    else:
        ch, action = diff(instance, before), "change"
        if not ch: return
    ReferralLog.objects.create(referral=instance, referral_pk=instance.pk, label=str(instance)[:250],
                               user=user, actor=actor, action=action, changes=ch)
    instance._fvg_before = snapshot(instance)


def deleted(sender, instance, **kw):
    user, actor = who()
    ch = [[str(f.verbose_name), show(instance, f, getattr(instance, f.attname)), ""] for f in tracked()
          if getattr(instance, f.attname) not in (None, "") and f.name != "currency"]
    ch += [["成交紀錄", d, ""] for d in getattr(instance, "_fvg_deals", [])]
    ch += [["跟進紀錄", n, ""] for n in getattr(instance, "_fvg_notes", [])]
    ReferralLog.objects.create(referral=None, referral_pk=instance.pk, label=str(instance)[:250],
                               user=user, actor=actor, action="delete", changes=ch)
    _deleting.pks = getattr(_deleting, "pks", set()) - {instance.pk}


# ---------------------------------------------------------------- deals (成交紀錄): logged on the client's own history
DEAL_SKIP = {"id", "referral", "created_at"}
_deleting = threading.local()  # pks of clients being deleted right now: their deals are listed in the client's own delete entry


def deal_fields():
    return [f for f in Deal._meta.concrete_fields if f.name not in DEAL_SKIP]


def deal_snapshot(obj):
    return {f.attname: getattr(obj, f.attname, None) for f in deal_fields()}


def deal_log(deal, action, changes):
    r = Referral._base_manager.filter(pk=deal.referral_id).first()
    if r is None: return
    user, actor = who()
    ReferralLog.objects.create(referral=r, referral_pk=r.pk, label=str(r)[:250], user=user, actor=actor, action=action, changes=changes)


def deal_remember(sender, instance, **kw):
    instance._fvg_before = deal_snapshot(instance) if instance.pk else None


def deal_saved(sender, instance, created, raw=False, **kw):
    if raw: return
    before = getattr(instance, "_fvg_before", None)
    if created or before is None:
        deal_log(instance, "change", [["成交紀錄（新增）", "", str(instance)]])
    else:
        old = Deal(**{k: v for k, v in before.items()}, referral_id=instance.referral_id)
        ch = []
        for f in deal_fields():
            o, n = show(instance, f, before.get(f.attname)), show(instance, f, getattr(instance, f.attname, None))
            if o != n: ch.append([f"成交紀錄（{old}）：{f.verbose_name}", o, n])
        if ch: deal_log(instance, "change", ch)
    instance._fvg_before = deal_snapshot(instance)


def deal_deleted(sender, instance, **kw):
    if instance.referral_id in getattr(_deleting, "pks", set()): return
    deal_log(instance, "change", [["成交紀錄（刪除）", str(instance), ""]])


def referral_deleting(sender, instance, **kw):
    _deleting.pks = getattr(_deleting, "pks", set()) | {instance.pk}
    instance._fvg_deals = [str(d) for d in instance.deals.all()]
    instance._fvg_notes = [str(f) for f in instance.followups.all()]


# ---------------------------------------------------------------- follow-up notes (跟進紀錄)
def followup_saved(sender, instance, created, raw=False, **kw):
    """Entries typed by a person are logged; system entries (assignment etc.) already show up in the change itself."""
    if raw or not created or not instance.user_id: return
    deal_log(instance, "change", [["跟進紀錄（新增）", "", instance.text]])


def followup_deleted(sender, instance, **kw):
    if instance.referral_id in getattr(_deleting, "pks", set()): return
    deal_log(instance, "change", [["跟進紀錄（刪除）", str(instance), ""]])


def connect():
    post_init.connect(remember, sender=Referral, dispatch_uid="fvg-referral-log-init")
    post_save.connect(saved, sender=Referral, dispatch_uid="fvg-referral-log-save")
    post_delete.connect(deleted, sender=Referral, dispatch_uid="fvg-referral-log-delete")
    pre_delete.connect(referral_deleting, sender=Referral, dispatch_uid="fvg-referral-log-deleting")
    post_init.connect(deal_remember, sender=Deal, dispatch_uid="fvg-deal-log-init")
    post_save.connect(deal_saved, sender=Deal, dispatch_uid="fvg-deal-log-save")
    post_delete.connect(deal_deleted, sender=Deal, dispatch_uid="fvg-deal-log-delete")
    post_save.connect(followup_saved, sender=FollowUp, dispatch_uid="fvg-followup-log-save")
    post_delete.connect(followup_deleted, sender=FollowUp, dispatch_uid="fvg-followup-log-delete")

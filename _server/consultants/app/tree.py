"""关系图 (company only): a network graph of every consultant and their clients. A client who became a 推荐渠道
links on to that person's own clients and recruits. Click a name to open the client / consultant."""
from collections import defaultdict

from django.urls import reverse

from .models import Application, Consultant, Referral



def build_graph():
    """Nodes and links for the network 关系图: company in the middle, consultants around it, their clients around them.
    A client who became a 推荐渠道 is linked to the consultant record they became; consultants they recruited hang off them."""
    people = {c.pk: c for c in Consultant.objects.all().order_by("code")}
    leads = Referral.objects.exclude(status="released").order_by("-created_at")
    became = {}                          # consultant pk -> client pk they came from
    for a in Application.objects.filter(status="approved", referral__isnull=False, consultant__isnull=False):
        became[a.consultant_id] = a.referral_id
    nodes, links = [{"id": "co", "kind": "company", "name": "Summit Brilliance", "sub": f"顾问 {len(people)} 位"}], []
    n_lead, n_signed = defaultdict(int), defaultdict(int)
    lead_ids = set()
    for r in leads:
        lead_ids.add(r.pk)
        n_lead[r.consultant_id] += 1
        if r.status == "signed": n_signed[r.consultant_id] += 1
        sub = r.get_status_display() + (" · 问卷" if r.source == "survey" else "")
        if r.status == "signed" and r.amount: sub += f" · {r.currency} {r.amount:,.0f}"
        nodes.append({"id": f"r{r.pk}", "kind": "client", "status": r.status,
                      "name": r.student_name or r.parent_name or "客户", "sub": sub,
                      "search": " ".join(x for x in (r.student_name, r.parent_name, r.phone) if x),
                      "img": r.avatar.url if r.avatar else "",
                      "url": reverse("admin:consultants_referral_change", args=[r.pk])})
        links.append({"s": f"c{r.consultant_id}" if r.consultant_id in people else "none", "t": f"r{r.pk}"})
    n_none = sum(1 for l in links if l["s"] == "none")
    if n_none:
        nodes.append({"id": "none", "kind": "none", "name": "未分派客户", "sub": f"客户 {n_none}"})
        links.append({"s": "co", "t": "none"})
    for c in people.values():
        nodes.append({"id": f"c{c.pk}", "kind": c.kind if c.kind in ("staff", "channel") else "staff", "name": c.name_zh, "code": c.code,
                      "off": not c.active, "sub": f"{c.get_kind_display()} · 客户 {n_lead[c.pk]} · 已签约 {n_signed[c.pk]}",
                      "search": f"{c.name_zh} {c.code} {c.phone}",
                      "img": c.photo.url if c.photo else "",
                      "url": reverse("admin:consultants_consultant_change", args=[c.pk])})
        src = became.get(c.pk)
        if src in lead_ids:              # this consultant used to be that client
            links.append({"s": f"r{src}", "t": f"c{c.pk}", "kind": "became"})
        elif c.parent_id in people and c.parent_id != c.pk:
            links.append({"s": f"c{c.parent_id}", "t": f"c{c.pk}"})
        else:
            links.append({"s": "co", "t": f"c{c.pk}"})
    nodes[0]["sub"] = f"顾问 {len(people)} 位 · 客户 {len(lead_ids)} 位"
    totals = {"people": len(people), "channel": sum(1 for c in people.values() if c.kind == "channel"),
              "leads": len(lead_ids), "signed": sum(n_signed.values())}
    return {"nodes": nodes, "links": links}, totals

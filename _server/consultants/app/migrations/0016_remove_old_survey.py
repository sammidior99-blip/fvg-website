"""Owner's request (2026-12-25): the website's own 升学问卷 is replaced by 问卷星. Permanently delete its answers (Survey) and the
升学时间表 PDFs (Reward, files included). 客户报备 records that came from questionnaires are kept."""
from django.db import migrations


def delete_files(apps, schema_editor):
    Reward = apps.get_model("consultants", "Reward")
    for r in Reward.objects.all():
        try:
            if r.pdf: r.pdf.storage.delete(r.pdf.name)
        except Exception:
            pass


class Migration(migrations.Migration):
    dependencies = [("consultants", "0015_survey_met_label")]
    operations = [
        migrations.RunPython(delete_files, migrations.RunPython.noop),
        migrations.DeleteModel(name="Survey"),
        migrations.DeleteModel(name="Reward"),
    ]

#!/bin/bash
# Install (or update) the sales-consultant add-on in the Django app on this server.
# Backs everything up first; if any step fails it puts the backup back and restarts, so the site stays as it was.
# Run:  sudo bash /opt/fvg-site/_server/consultants/install.sh
set -u
M=/home/ec2-user/mysite
SRC=/opt/fvg-site/_server/consultants
PY=$M/venv/bin/python
BK=/home/ec2-user/backup-consultants-$(date +%Y%m%d-%H%M%S)
OWNER=$(stat -c %U "$M/db.sqlite3")
SVC=$(systemctl show -p User --value gunicorn.service); SVC=${SVC:-root}
CHECK="curl -sk --resolve summitbrilliance.com:443:127.0.0.1"

restore() {
  echo "!! FAILED at: $1"
  echo "!! putting the backup back..."
  cp -a "$BK/settings.py" "$M/mysite/settings.py"; cp -a "$BK/urls.py" "$M/mysite/urls.py"; cp -a "$BK/db.sqlite3" "$M/db.sqlite3"
  rm -rf "$M/consultants"; [ -d "$BK/consultants" ] && cp -a "$BK/consultants" "$M/consultants"
  [ -f "$M/consultants/management/commands/lead_reminders.py" ] || rm -f /etc/cron.d/fvg-leads
  systemctl restart gunicorn
  echo "!! RESTORED - the website is as it was before. Send a screenshot of this screen to Claude."
  exit 1
}

echo "1/7 backup to $BK"
mkdir -p "$BK" && cp -a "$M/db.sqlite3" "$M/mysite/settings.py" "$M/mysite/urls.py" "$BK/" || { echo "backup failed - nothing was changed"; exit 1; }
[ -d "$M/consultants" ] && cp -a "$M/consultants" "$BK/"

echo "2/7 libraries (QR codes, Excel export)"
"$M/venv/bin/pip" install -q --disable-pip-version-check segno openpyxl || restore "pip install segno openpyxl"
"$M/venv/bin/pip" install -q --disable-pip-version-check opencc-python-reimplemented || echo "   (opencc not installed: website-app labels in the admin stay Traditional; everything else is Simplified)"

echo "3/7 add-on code"
rm -rf "$M/consultants" && cp -r "$SRC/app" "$M/consultants" && chown -R "$OWNER": "$M/consultants" || restore "copy code"

echo "4/7 settings + urls"
python3 "$SRC/patch.py" "$M" && chown "$OWNER": "$M/mysite/settings.py" "$M/mysite/urls.py" || restore "patch settings"

echo "5/7 photo folder /var/www/consultant-media + guide folder /var/www/consultant-private"
mkdir -p /var/www/consultant-media/photos /var/www/consultant-media/wechat && chown -R "$SVC": /var/www/consultant-media && chmod -R a+rX /var/www/consultant-media || restore "media folder"
# 升学时间表 PDF (问卷奖励): private (not served by nginx), only downloadable after the questionnaire
mkdir -p /var/www/consultant-private/guide && chown -R "$SVC": /var/www/consultant-private && chmod 750 /var/www/consultant-private || restore "private folder"

echo "6/7 database"
cd "$M" && sudo -u "$OWNER" "$PY" manage.py migrate consultants --noinput || restore "migrate"
sudo -u "$OWNER" "$PY" manage.py sync_leads || restore "register existing enquiries"
sudo -u "$OWNER" "$PY" manage.py check 2>&1 | tail -1

echo "6b/7 daily follow-up reminders (09:00 Hong Kong time) + mail settings file"
cat > /etc/cron.d/fvg-leads <<CRON
CRON_TZ=Asia/Hong_Kong
0 9 * * * $OWNER cd $M && $PY manage.py lead_reminders >> /var/log/fvg-leads.log 2>&1
CRON
chmod 644 /etc/cron.d/fvg-leads; touch /var/log/fvg-leads.log; chown "$OWNER": /var/log/fvg-leads.log
bash "$SRC/setup-mail.sh" --permissions-only
[ -s /etc/fvg-mail.env ] || echo "   (no mail account yet: run  sudo bash $SRC/setup-mail.sh  to turn the e-mail alerts on)"

echo "7/7 restart + nginx"
systemctl restart gunicorn || restore "restart gunicorn"
sleep 4
API=$(curl -s -o /dev/null -w '%{http_code}' -H 'Host: summitbrilliance.com' http://127.0.0.1:8000/api/consultant.json)
[ "$API" = "200" ] || restore "app check ($API)"
bash /opt/fvg-site/_server/fix-nginx.sh > /tmp/fvg-nginx.log 2>&1; grep -E "FIXED|RESTORED" /tmp/fvg-nginx.log

echo "== check"
echo "consultant api: $($CHECK https://summitbrilliance.com/api/consultant.json)   (should be {})"
echo "test link:      $($CHECK -o /dev/null -w '%{http_code}' https://summitbrilliance.com/s/nobody)   (should be 302)"
echo "home page:      $($CHECK -o /dev/null -w '%{http_code}' https://summitbrilliance.com/zh/)   (should be 200)"
echo "contact form:   $($CHECK -o /dev/null -w '%{http_code}' https://summitbrilliance.com/zh/contact.html)   (should be 200)"
echo "admin:          $($CHECK -o /dev/null -w '%{http_code}' https://summitbrilliance.com/admin/)   (should be 302)"
echo "2fa page:       $($CHECK -o /dev/null -w '%{http_code}' https://summitbrilliance.com/admin/2fa/)   (should be 302)"
echo "ALL DONE - backup kept in $BK"

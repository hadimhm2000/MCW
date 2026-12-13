# راهنمای نصب کارگاه‌یار روی سرور مجازی ویندوزی (گام‌به‌گام)

این راهنما برای نصب **بدون Docker** روی یک VPS ویندوزی است. همه دستورها در **PowerShell با دسترسی Administrator** اجرا می‌شوند (روی PowerShell راست‌کلیک ← Run as administrator).

در این راهنما این مقادیر نمونه را با مقادیر خودتان عوض کنید:

| نمونه | معنی |
| --- | --- |
| `kargah.example.ir` | دامنه‌ای که به IP سرور اشاره می‌کند |
| `C:\karghahyar` | پوشه برنامه |
| `D:\karghahyar-data` | پوشه داده‌ها (فایل‌ها، لاگ‌ها، پشتیبان). اگر درایو D ندارید، `C:\karghahyar-data` |
| `OWNER_PASS` و `APP_PASS` | دو رمز قوی و متفاوت برای پایگاه داده |

---

## گام ۰: پیش‌نیازهای سرور

- Windows Server 2019 یا 2022 (یا Windows 10/11)، حداقل ۴ گیگابایت رم و ۲ هسته، ۴۰ گیگابایت فضای خالی.
- یک دامنه یا زیر‌دامنه (مثلاً `kargah.example.ir`) که رکورد A آن به IP سرور اشاره کند. برای HTTPS لازم است.
- ساعت و منطقه زمانی سرور درست باشد:

```powershell
Set-TimeZone -Id "Iran Standard Time"
w32tm /resync
```

- پوشه‌ها را بسازید:

```powershell
New-Item -ItemType Directory -Force C:\tools, D:\karghahyar-data\media, D:\karghahyar-data\logs, D:\karghahyar-data\backups
```

---

## گام ۱: نصب نرم‌افزارها

> اگر دانلود مستقیم روی سرور کند یا مسدود است، فایل‌ها را روی کامپیوتر خود بگیرید و با Remote Desktop کپی کنید.

```powershell
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"
cd $env:TEMP
```

### ۱-۱. Python 3.12 (۶۴ بیتی)

```powershell
Invoke-WebRequest https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe -OutFile python312.exe
.\python312.exe /quiet InstallAllUsers=1 PrependPath=1 Include_launcher=1
```

PowerShell را ببندید و دوباره (Administrator) باز کنید، سپس بررسی کنید:

```powershell
py -3.12 --version
```

### ۱-۲. Git

از https://git-scm.com/download/win نسخه 64-bit را بگیرید و با تنظیمات پیش‌فرض نصب کنید. بررسی:

```powershell
git --version
```

### ۱-۳. PostgreSQL 16

نصب‌کننده نسخه **16** را از https://www.enterprisedb.com/downloads/postgres-postgresql-downloads بگیرید (نام فایل مثل `postgresql-16.x-x-windows-x64.exe`). سپس:

```powershell
.\postgresql-16*-windows-x64.exe --mode unattended --unattendedmodeui none --superpassword "POSTGRES_PASS" --serverport 5432 --enable-components server,commandlinetools
```

`POSTGRES_PASS` رمز کاربر مدیر `postgres` است؛ جایی امن یادداشت کنید.

پایگاه داده فقط روی خود سرور گوش بدهد (از اینترنت در دسترس نباشد):

```powershell
$conf = "C:\Program Files\PostgreSQL\16\data\postgresql.conf"
(Get-Content $conf) -replace "^#?listen_addresses\s*=.*", "listen_addresses = 'localhost'" | Set-Content $conf -Encoding UTF8
Restart-Service postgresql-x64-16
[Environment]::SetEnvironmentVariable("Path", $env:Path + ";C:\Program Files\PostgreSQL\16\bin", "Machine")
```

### ۱-۴. Memurai (Redis برای ویندوز)

از https://www.memurai.com/get-memurai نصب‌کننده را بگیرید و با تنظیمات پیش‌فرض نصب کنید (سرویس روی پورت 6379 و فقط روی 127.0.0.1). بررسی:

```powershell
memurai-cli ping     # باید PONG بدهد
```

> نسخه رایگان Developer برای توسعه و آزمایش است. پیش از استفاده دائمی، شرایط مجوز را در سایت Memurai بخوانید و در صورت نیاز نسخه Enterprise بگیرید.

### ۱-۵. ffmpeg (بررسی صدا و ویدیو در پیام‌رسان)

```powershell
Invoke-WebRequest https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip -OutFile ffmpeg.zip
Expand-Archive ffmpeg.zip C:\tools\ffmpeg-tmp -Force
Move-Item (Get-ChildItem C:\tools\ffmpeg-tmp -Directory | Select-Object -First 1).FullName C:\tools\ffmpeg
Remove-Item C:\tools\ffmpeg-tmp -Recurse
[Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path","Machine") + ";C:\tools\ffmpeg\bin", "Machine")
```

### ۱-۶. Tesseract با زبان فارسی (اختیاری؛ برای خواندن فرم کاغذیِ اسکن‌شده)

نصب‌کننده را از https://github.com/UB-Mannheim/tesseract/wiki بگیرید. هنگام نصب در بخش **Additional language data** گزینه **Persian** را تیک بزنید. سپس:

```powershell
[Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path","Machine") + ";C:\Program Files\Tesseract-OCR", "Machine")
```

بدون Tesseract هم سامانه کار می‌کند؛ فقط از عکسِ فرم، پیش‌نویس خالی ساخته می‌شود.

### ۱-۷. NSSM (اجرای برنامه به‌شکل سرویس ویندوز)

از https://nssm.cc/download فایل zip را بگیرید و `win64\nssm.exe` را در `C:\tools\nssm\nssm.exe` بگذارید.

### ۱-۸. Caddy (HTTPS خودکار و درگاه بیرونی)

از https://caddyserver.com/download نسخه Windows amd64 را بگیرید و در `C:\tools\caddy\caddy.exe` بگذارید.

**پس از این گام، PowerShell را ببندید و دوباره به‌صورت Administrator باز کنید** تا PATH تازه شود. بررسی:

```powershell
ffmpeg -version | Select-Object -First 1
pg_dump --version
```

---

## گام ۲: ساخت پایگاه داده

```powershell
$env:PGPASSWORD = "POSTGRES_PASS"
psql -U postgres -h localhost -c "CREATE ROLE karghahyar LOGIN PASSWORD 'OWNER_PASS' CREATEDB CREATEROLE;"
psql -U postgres -h localhost -c "CREATE DATABASE karghahyar OWNER karghahyar;"
Remove-Item Env:\PGPASSWORD
```

- `karghahyar` صاحب جدول‌هاست و فقط برای migrate و پشتیبان‌گیری به کار می‌رود.
- `CREATEDB` برای «آزمون بازیابی» لازم است (یک پایگاه موقت می‌سازد و پاک می‌کند).
- برنامه با نقش جداگانه `karghahyar_app` وصل می‌شود که اولین migrate می‌سازد؛ این نقش صاحب جدول‌ها نیست و قواعد RLS را نمی‌تواند دور بزند.

---

## گام ۳: گرفتن کد و نصب بسته‌ها

```powershell
git clone https://github.com/hadimhm2000/MCW.git C:\karghahyar
cd C:\karghahyar
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements\base.txt

# مرورگر Chromium برای ساخت PDF چاپ رسمی، در پوشه‌ای که سرویس‌ها هم ببینند
$env:PLAYWRIGHT_BROWSERS_PATH = "C:\karghahyar\ms-playwright"
.\.venv\Scripts\python.exe -m playwright install chromium
```

---

## گام ۴: ساخت کلیدها و فایل `.env`

سه مقدار تصادفی بسازید (هر کدام را جدا یادداشت کنید):

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

- اولی: `DJANGO_SECRET_KEY`
- دومی: `FIELD_ENCRYPTION_KEY` (کد ملی و رمزهای دومرحله‌ای با آن رمز می‌شوند)
- سومی: `BACKUP_ENCRYPTION_KEY` (پشتیبان‌ها با آن رمز می‌شوند)

> **مهم:** از `FIELD_ENCRYPTION_KEY` و `BACKUP_ENCRYPTION_KEY` یک نسخه **بیرون از سرور** (مثلاً در گاوصندوق رمز یا کاغذ در جای امن) نگه دارید. بدون آن‌ها پشتیبان‌ها و کد ملی‌ها قابل خواندن نیستند.

فایل `C:\karghahyar\.env` را با Notepad بسازید و این را در آن بگذارید (مقادیر را عوض کنید):

```ini
DJANGO_SETTINGS_MODULE=karghahyar.settings.prod
DJANGO_SECRET_KEY=اولین-مقدار
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=kargah.example.ir
DJANGO_CSRF_TRUSTED_ORIGINS=https://kargah.example.ir
SITE_URL=https://kargah.example.ir
TIME_ZONE=Asia/Tehran

DB_APP_ROLE=karghahyar_app
DB_APP_PASSWORD=APP_PASS
DATABASE_URL=postgres://karghahyar_app:APP_PASS@localhost:5432/karghahyar
DATABASE_OWNER_URL=postgres://karghahyar:OWNER_PASS@localhost:5432/karghahyar

FIELD_ENCRYPTION_KEY=دومین-مقدار
BACKUP_ENCRYPTION_KEY=سومین-مقدار
BACKUP_DIR=D:\karghahyar-data\backups
PG_BIN_DIR=C:\Program Files\PostgreSQL\16\bin

REDIS_URL=redis://localhost:6379/0
FILE_STORAGE=local
MEDIA_ROOT=D:\karghahyar-data\media
PLAYWRIGHT_BROWSERS_PATH=C:\karghahyar\ms-playwright
PLAYWRIGHT_CHROMIUM=

USE_X_FORWARDED_FOR=true
SMS_PROVIDER=identity.sms.MockSmsProvider
VAPID_PUBLIC_KEY=
VAPID_PRIVATE_KEY=
VAPID_SUBJECT=mailto:admin@kargah.example.ir
EMAIL_HOST=
```

نکته‌ها:
- اگر رمزها حرف خاص مثل `@` یا `:` دارند، در `DATABASE_URL` باید کدگذاری شوند؛ ساده‌تر است رمز فقط حرف و عدد باشد.
- `SMS_PROVIDER` تا وقتی درگاه پیامک واقعی وصل نشده Mock می‌ماند (پیامک واقعاً ارسال نمی‌شود).
- اعلان روی گوشی (Push): کلیدهای VAPID را با `.\.venv\Scripts\vapid.exe --gen` بسازید و در `VAPID_PUBLIC_KEY` و `VAPID_PRIVATE_KEY` بگذارید (اختیاری).

تنظیمات را برای کل سرور ثابت کنید:

```powershell
[Environment]::SetEnvironmentVariable("DJANGO_SETTINGS_MODULE", "karghahyar.settings.prod", "Machine")
$env:DJANGO_SETTINGS_MODULE = "karghahyar.settings.prod"
```

---

## گام ۵: ساخت جدول‌ها، فایل‌های ثابت و بررسی

```powershell
cd C:\karghahyar
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py check --deploy
.\.venv\Scripts\python.exe manage.py rls_audit
```

`rls_audit` باید با «RLS audit passed» تمام شود.

بسته نمونه (اختیاری). برای کاشی‌سازی نمونه داده آماده است؛ برای کارخانه خالی از ویزارد گام ۹ استفاده کنید:

```powershell
.\.venv\Scripts\python.exe manage.py load_starter_pack --list
.\.venv\Scripts\python.exe manage.py load_starter_pack tile_factory            # فقط پیش‌نمایش
.\.venv\Scripts\python.exe manage.py load_starter_pack tile_factory --apply    # اعمال
```

---

## گام ۶: ساخت سرویس‌های ویندوز (وب، کارگر، زمان‌بند)

```powershell
$nssm = "C:\tools\nssm\nssm.exe"
$py   = "C:\karghahyar\.venv\Scripts\python.exe"
$logs = "D:\karghahyar-data\logs"

# ۱) وب (Daphne) فقط روی 127.0.0.1؛ از بیرون فقط از راه Caddy
& $nssm install karghahyar-web $py "-m daphne --proxy-headers -b 127.0.0.1 -p 8000 karghahyar.asgi:application"

# ۲) کارگر Celery (روی ویندوز فقط با pool=solo)
& $nssm install karghahyar-worker $py "-m celery -A karghahyar worker --pool=solo --loglevel=info"

# ۳) زمان‌بند Celery beat (پشتیبان شبانه، پیگیری‌ها، بررسی ممیزی، گزارش‌های زمان‌بندی‌شده)
& $nssm install karghahyar-beat $py "-m celery -A karghahyar beat --loglevel=info --schedule D:\karghahyar-data\celerybeat-schedule"

foreach ($s in "karghahyar-web", "karghahyar-worker", "karghahyar-beat") {
    & $nssm set $s AppDirectory C:\karghahyar
    & $nssm set $s AppEnvironmentExtra "DJANGO_SETTINGS_MODULE=karghahyar.settings.prod" "PLAYWRIGHT_BROWSERS_PATH=C:\karghahyar\ms-playwright"
    & $nssm set $s AppStdout "$logs\$s.log"
    & $nssm set $s AppStderr "$logs\$s.log"
    & $nssm set $s AppRotateFiles 1
    & $nssm set $s AppRotateBytes 10485760
    & $nssm set $s Start SERVICE_AUTO_START
    & $nssm set $s DependOnService postgresql-x64-16 Memurai
    & $nssm start $s
}
Get-Service karghahyar-*
```

هر سه باید `Running` باشند. اگر نام سرویس Memurai در سرور شما فرق دارد، با `Get-Service *memurai*` ببینید و در خط `DependOnService` درست کنید.

بررسی محلی:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health -Headers @{Host="kargah.example.ir"; "X-Forwarded-Proto"="https"}
```

باید `status` برابر `ok` یا `degraded` باشد (تا اولین پشتیبان گرفته نشده، `backup` می‌گوید `missing`؛ عادی است).

---

## گام ۷: HTTPS با Caddy

فایل `C:\tools\caddy\Caddyfile` را با Notepad بسازید:

```text
kargah.example.ir {
    encode gzip
    handle_path /static/* {
        root * C:/karghahyar/staticfiles
        file_server
    }
    handle {
        reverse_proxy 127.0.0.1:8000
    }
}
```

Caddy گواهی HTTPS را خودکار از Let's Encrypt می‌گیرد (پورت 80 و 443 باید از اینترنت باز باشد). WebSocket پیام‌رسان هم خودکار عبور می‌کند.

```powershell
& C:\tools\caddy\caddy.exe validate --config C:\tools\caddy\Caddyfile
& $nssm install karghahyar-caddy C:\tools\caddy\caddy.exe "run --config C:\tools\caddy\Caddyfile"
& $nssm set karghahyar-caddy AppDirectory C:\tools\caddy
& $nssm set karghahyar-caddy AppStdout "$logs\caddy.log"
& $nssm set karghahyar-caddy AppStderr "$logs\caddy.log"
& $nssm set karghahyar-caddy DependOnService karghahyar-web
& $nssm start karghahyar-caddy
```

---

## گام ۸: دیوار آتش (Firewall)

تا پایان ویزارد راه‌اندازی، سایت را **فقط برای IP خودتان** باز کنید (صفحه راه‌اندازی تا ساخت اولین ادمین عمومی است):

```powershell
New-NetFirewallRule -DisplayName "Karghahyar HTTP/HTTPS" -Direction Inbound -Protocol TCP -LocalPort 80,443 -Action Allow -RemoteAddress "IP-شما"
```

مطمئن شوید پورت‌های داخلی از بیرون بسته‌اند (این دستور نباید قاعده Allow برای 5432، 6379 یا 8000 نشان دهد):

```powershell
Get-NetFirewallRule -Direction Inbound -Action Allow -Enabled True | Get-NetFirewallPortFilter | Where-Object { $_.LocalPort -in "5432","6379","8000" }
```

اگر چیزی نشان داد، آن قاعده را غیرفعال کنید. Remote Desktop را هم فقط برای IP مدیر باز بگذارید.

---

## گام ۹: راه‌اندازی اولیه در مرورگر

1. در مرورگر بروید به `https://kargah.example.ir/setup/`.
2. نام کارخانه و لوگو، بسته شروع (`empty` یا `tile_factory`) و **ادمین اول** را بسازید.
3. بعد از ورود ادمین، دسترسی را برای همه باز کنید:

```powershell
Set-NetFirewallRule -DisplayName "Karghahyar HTTP/HTTPS" -RemoteAddress Any
```

4. بررسی نهایی: `https://kargah.example.ir/health` باید `"database": "ok"` نشان دهد.

---

## گام ۱۰: پشتیبان‌گیری و آزمون بازیابی

پشتیبان رمزنگاری‌شده هر شب ساعت ۱:۳۰ خودکار گرفته می‌شود و ۳۰ نسخه آخر نگه داشته می‌شود (در «تنظیمات کارخانه» ← «پشتیبان و پایش» قابل تغییر است). آزمون بازیابی واقعی اول هر ماه خودکار اجرا می‌شود و اگر خطا داشت به ادمین اعلان فوری می‌رسد.

همین حالا یک بار دستی امتحان کنید:

```powershell
cd C:\karghahyar
.\.venv\Scripts\python.exe manage.py backup_now
.\.venv\Scripts\python.exe manage.py restore_test
```

خروجی دومی باید «Restore test passed» باشد.

**نسخه بیرون از سرور:** پوشه `D:\karghahyar-data\backups` را هر شب به جای دیگری کپی کنید (مثلاً یک دیسک شبکه):

```powershell
$action  = New-ScheduledTaskAction -Execute "robocopy.exe" -Argument 'D:\karghahyar-data\backups \\NAS\karghahyar-backups /MIR /R:2 /W:30'
$trigger = New-ScheduledTaskTrigger -Daily -At 3:00am
Register-ScheduledTask -TaskName "Karghahyar offsite backup" -Action $action -Trigger $trigger -User "SYSTEM" -RunLevel Highest
```

### بازگرداندن پشتیبان (فقط در صورت خرابی واقعی)

```powershell
cd C:\karghahyar
Stop-Service karghahyar-caddy, karghahyar-web, karghahyar-worker, karghahyar-beat
.\.venv\Scripts\python.exe manage.py decrypt_backup D:\karghahyar-data\backups\karghahyar_YYYYMMDD-HHMMSS.kbak D:\restore-tmp
$env:PGPASSWORD = "POSTGRES_PASS"
psql -U postgres -h localhost -c "ALTER DATABASE karghahyar RENAME TO karghahyar_broken;"
psql -U postgres -h localhost -c "CREATE DATABASE karghahyar OWNER karghahyar;"
Remove-Item Env:\PGPASSWORD
$env:PGPASSWORD = "OWNER_PASS"
pg_restore -U karghahyar -h localhost -d karghahyar --no-owner D:\restore-tmp\db.dump
Remove-Item Env:\PGPASSWORD
robocopy D:\restore-tmp\media D:\karghahyar-data\media /E
.\.venv\Scripts\python.exe manage.py migrate
Start-Service karghahyar-web, karghahyar-worker, karghahyar-beat, karghahyar-caddy
```

پایگاه قبلی با نام `karghahyar_broken` می‌ماند تا مطمئن شوید؛ بعداً خودتان تصمیم بگیرید. پوشه `D:\restore-tmp` را پس از کار پاک کنید (داده حساس دارد).

---

## گام ۱۱: پایش روزانه

- وضعیت: `https://kargah.example.ir/health` (فقط واژه‌های ok/مشکل، بدون داده).
- سامانه هر ۱۵ دقیقه خودش بررسی می‌کند و اگر پایگاه داده، Redis، کارگر، پشتیبان یا فضای دیسک مشکل داشته باشد به ادمین اعلان می‌دهد.
- هر شب زنجیره ممیزی بررسی می‌شود و در صورت ناسازگاری اعلان فوری می‌رسد.
- لاگ‌ها: `D:\karghahyar-data\logs`.

---

## گام ۱۲: به‌روزرسانی نسخه

```powershell
cd C:\karghahyar
Stop-Service karghahyar-caddy, karghahyar-web, karghahyar-worker, karghahyar-beat
.\.venv\Scripts\python.exe manage.py backup_now
git pull
.\.venv\Scripts\pip.exe install -r requirements\base.txt
$env:PLAYWRIGHT_BROWSERS_PATH = "C:\karghahyar\ms-playwright"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py collectstatic --noinput
.\.venv\Scripts\python.exe manage.py rls_audit
Start-Service karghahyar-web, karghahyar-worker, karghahyar-beat, karghahyar-caddy
```

---

## رفع اشکال

| نشانه | راه‌حل |
| --- | --- |
| سرویس `karghahyar-web` بالا نمی‌آید | `Get-Content D:\karghahyar-data\logs\karghahyar-web.log -Tail 50` را ببینید. اغلب رمز اشتباه در `.env` یا اجرا نشدن PostgreSQL است. |
| `DisallowedHost` در لاگ | دامنه را در `DJANGO_ALLOWED_HOSTS` بنویسید و سرویس وب را ری‌استارت کنید. |
| خطای CSRF هنگام ورود | `DJANGO_CSRF_TRUSTED_ORIGINS` باید دقیقاً `https://دامنه` باشد. |
| Caddy گواهی نمی‌گیرد | رکورد DNS دامنه و باز بودن پورت 80 و 443 را بررسی کنید: `Get-Content D:\karghahyar-data\logs\caddy.log -Tail 50` |
| چاپ رسمی PDF نمی‌سازد | گام ۳ (نصب chromium با `PLAYWRIGHT_BROWSERS_PATH`) را دوباره اجرا و `karghahyar-worker` را ری‌استارت کنید. |
| ویدیو یا صدا در پیام‌رسان رد می‌شود | `ffmpeg -version` را در PowerShell تازه اجرا کنید؛ اگر پیدا نشد گام ۱-۵ را تکرار و سرویس‌ها را ری‌استارت کنید. |
| `restore_test` می‌گوید pg_dump پیدا نشد | `PG_BIN_DIR` در `.env` را با پوشه bin نسخه 16 PostgreSQL یکی کنید. |
| تغییر PATH اثر نکرد | سرویس‌ها را ری‌استارت کنید: `Restart-Service karghahyar-*` (یا یک بار سرور را ری‌استارت کنید). |

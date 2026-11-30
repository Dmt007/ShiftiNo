# Shiftino Operations Panel

پنل داخلی برای دریافت، نگهداری و گزارش‌گیری داده‌های شیفت شیفتینو.

## هدف

پروژه باید برای هر شیفت ظرفیت، رزرو، ظرفیت باز، وضعیت فعال و حضور را نشان دهد و برای هر فرد تعداد رزرو، لغو، حضور و غیبت را محاسبه کند.

## جریان داده

سه جریان ورودی وجود دارد

1. صفحات `admin/shifts?page=N` برای رکوردهای شیفت
2. فایل Excel خروجی صفحهٔ شیفت برای جزئیات فرد، رزرو و حضور
3. `admin/user-groups` برای افراد و عضویت گروه‌ها

جزئیات قرارداد در [docs/shiftino-data-platform.md](docs/shiftino-data-platform.md) و عملیات روزمره در [docs/shiftino-operations.md](docs/shiftino-operations.md) ثبت شده است.

## اجرای پنل

وابستگی‌های Python را نصب کنید و پنل را اجرا کنید. برای دریافت زنده، Chrome و نشست ورود شیفتینو هم لازم است.

```powershell
python -m pip install -r requirements.txt
python start_shiftino_panel.py
```

پنل در `http://127.0.0.1:8790` اجرا می‌شود.

تست‌های محلی با `python -m unittest discover -s tests -v` اجرا می‌شوند. برای ساخت نسخهٔ ویندوز از `python -m PyInstaller --noconfirm ShiftinoPanel.spec` با PyInstaller نصب‌شده استفاده کنید. فایل اجرایی در `dist/` ساخته می‌شود.

## به‌روزرسانی بازهٔ شیفت

در صفحهٔ `/sync` بازه و منابع را انتخاب کنید و **Start update** را بزنید. پنل برای به‌روزرسانی زنده در صورت نیاز Chrome را با پروفایل اختصاصی `chrome-cdp-profile` باز می‌کند، ظرفیت و رزروها را می‌خواند و فایل حضور و غیاب شیفتینو را دریافت می‌کند. اگر ورود لازم باشد، پنل تا پنج دقیقه منتظر می‌ماند و پس از ورود ادامه می‌دهد. می‌توانید فایل `.xlsx` را هم خودتان انتخاب کنید. با برداشتن انتخاب منابع زنده، ورود فایل مستقل از Chrome اجرا می‌شود.

بخش **Update status** نتیجهٔ هر منبع، تعداد ردیف‌های ثبت‌شده و خطاها را نشان می‌دهد. وضعیت آخرین اجرا پس از تازه‌کردن صفحه هم قابل مشاهده است.

برای اجرای مستقیم importer

```powershell
python tools/import_shift_export.py C:\path\to\shifts.xlsx --db data\shiftino.db
```

برای ساخت bulk SMS از دیکشنری گروه‌ها

```powershell
python -m shiftino_platform bulk-sms --output outputs\bulk-sms.xlsx --bonus 3.6 --period-start ۸ --period-end ۱۴ --min-shifts 4
```

## ساختار کد

- `shiftino_platform/` هستهٔ SQLite، jobها، پنل HTTP و CLI
- `tools/crawl_shiftino.py` crawler صفحات شیفت
- `tools/crawl_active_user_group_members.py` crawler گروه‌ها
- `tools/import_shift_export.py` importer فایل فرد-شیفت
- `tools/fill_bulk_sms_from_active_groups.mjs` سازندهٔ template و bulk SMS
- `docs/decisions/` تصمیم‌های معماری

## کنترل‌های مهم

- زمان‌های Excel جلالی به تاریخ میلادی تبدیل می‌شوند.
- شیفت با وظیفه، عنوان، شروع و پایان تطبیق می‌شود.
- فرد با کد پرسنلی و سپس موبایل تطبیق می‌شود.
- وضعیت‌های حضور `present_full`, `present_partial`, `in_progress`, `absent` و `pending` از هم جدا هستند.
- ردیف‌های بدون تطبیق در `data_quality_issues` ثبت می‌شوند.

## وضعیت فعلی

- **Current State:** SQLite، پنل import بازه، crawler گروه‌ها و importer Excel فعال هستند.
- **Dependency:** نشست لاگین‌شدهٔ Chrome برای crawl زنده لازم است.
- **TODO:** crawl کامل بازه‌های تاریخی قدیمی و حذف fallbackهای Excel با remap به شناسهٔ اصلی شیفت.
- **UNKNOWN:** سیاست نهایی احراز هویت production و retention داده‌های شخصی.

## گزارش‌های اصلی

- `/` نمای کلی ظرفیت، رزرو، ظرفیت باز، حضور، غیبت، نرخ حضور نسبت به پلن و خطاهای کیفیت را نشان می‌دهد.
- `/hr-analytics` شکاف تأمین نیرو، الگوی هفتگی غیبت و لغو رزرو را با فیلترهای مشترک و خروجی اکسل ارائه می‌کند. زمان لغو فقط از زمان ثبت‌شده در منبع محاسبه می‌شود.
- `/shift-performance` عملکرد شیفت‌ها را به تفکیک تاریخ، وظیفه، مکان و نوبت نشان می‌دهد. تعداد شیفت‌ها، ظرفیت، رزرو، لغو، حضور و غیبت برای هر گروه جمع می‌شوند و خروجی اکسل از فیلترهای گزارش پیروی می‌کند.
- `/performance` عملکرد هر فرد را با رزرو، لغو، حضور و غیبت نشان می‌دهد.
- `/attendance-warnings` فهرست هشدار، خروجی پیامک و پیگیری از زمان ثبت ارسال را نمایش می‌دهد. [راهنمای عملیاتی هشدارها](docs/shiftino-operations.md#هشدار-حضور-و-غیاب)

برای ورود پلن اکسل از `python -m shiftino_platform load-plan "path/to/plan.xlsx"` استفاده کنید. ستون «پلن ظرفیت» و ستون «حضور» جداگانه ثبت می‌شوند. در گزارش شیفت، مجموع ظرفیت شیفت‌های فعال با پلن ظرفیت مقایسه می‌شود و نرخ حضور از تقسیم تعداد حاضرها بر پلن حضور به دست می‌آید.

در صفحهٔ **Users** می‌توانید گروه را فیلتر کنید و با **Download Excel** تمام کاربرانِ نتیجه را همراه با مشخصات و عضویت‌هایشان دانلود کنید.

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

```powershell
python start_shiftino_panel.py
```

پنل در `http://127.0.0.1:8787` اجرا می‌شود. برای دریافت زنده، یک تب لاگین‌شدهٔ Shiftino باید در Chrome متصل به CDP روی پورت `55946` باز باشد.

## به‌روزرسانی بازهٔ شیفت

از صفحهٔ `/sync` تاریخ شروع، پایان و مسیر فایل Excel را وارد کنید. پنل همهٔ صفحه‌های بازه را crawl می‌کند و در صورت وجود مسیر Excel، importer را اجرا می‌کند.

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

- `/` نمای کلی ظرفیت، رزرو، ظرفیت باز، حضور، غیبت، داده‌های در انتظار و خطاهای کیفیت را نشان می‌دهد.
- `/shift-performance` عملکرد هر شیفت را با ظرفیت، رزرو، لغو، ظرفیت باز، حاضر، غایب و درصد حضور نشان می‌دهد.
- `/performance` عملکرد هر فرد را با رزرو، لغو، حضور و غیبت نشان می‌دهد.

شاخص‌های تکمیلی داشبورد شامل نرخ حضور تعیین‌تکلیف‌شده، تعداد وضعیت‌های در انتظار و شیفت‌های بیشتر از ظرفیت است.

# راهنمای گزارش‌گیری و مدیریت شیفت شیفتینو

قرارداد معماری ذخیره‌سازی چهار منبع و برنامهٔ jobها در [سند پلتفرم دادهٔ شیفتینو](shiftino-data-platform.md) قرار دارد. این فایل روی عملیات گزارش‌گیری فعلی و قواعد محاسبه تمرکز می‌کند.

## هدف

این سند روش تکرارشوندهٔ خواندن پنل شیفتینو، محاسبهٔ Plan / Actual / Available، بررسی گروه‌های کاربری، ساخت فایل ورود و فعال‌سازی شیفت‌ها را ثبت می‌کند.

## وضعیت فعلی

- پنل در Chrome با Chrome DevTools Protocol روی `http://127.0.0.1:55946` قابل دسترسی است.
- URL اصلی پنل `https://shiftino.snappshop.ir/admin/shifts` است.
- بازهٔ کاری این پروژه ۱ تا ۷ آذر ۱۴۰۵، معادل ۲۲ تا ۲۸ نوامبر ۲۰۲۶ است.
- برای خواندن پنل باید نشست Chrome لاگین باشد.
- شناسهٔ وظایف
  - Dispatch: `yzM5wLGJA36`
  - Fulfillment Center (FC): `KXeLgdlgoY9`
  - HUB: `AmaZJMaJ9dE`
  - RTS: `lQMBJ4jgP85`

## تعریف شاخص‌ها

هر خانهٔ گزارش با قالب `Plan / Actual / Available / تحقق` نمایش داده می‌شود.

- Plan از جمع ستون ظرفیت پلن در تصاویر روزانه به‌دست می‌آید.
- Actual مجموع رزروهای همهٔ شیفت‌های فعال و غیرفعال همان تاریخ، وظیفه، لوکیشن و نوبت است.
- Available فقط ظرفیت خالی شیفت‌های فعال است و برای هر رکورد برابر است با `ظرفیت کل - رزروشده`.
- درصد تحقق برابر است با `Actual / Plan`.
- رزروها بر اساس شناسهٔ شیفت یکتا جمع می‌شوند. خروجی export که برای هر رزرو یک ردیف دارد نباید مستقیماً جمع شود.

## ظرفیت پلن

- FC صبح: ۸۸ نفر در روزهای ۱، ۲، ۳، ۴، ۶ و ۷ آذر. در ۵ آذر ۹۱ نفر.
- FC شب: ۸۲ نفر.
- دیسپچ مهرآباد صبح: ۲۳ نفر.
- دیسپچ مهرآباد شب: ۲۶ نفر.
- دیسپچ زرند صبح و شب: ۳۵ نفر.
- HUB: ۹ نفر.

پلن بازهٔ ۸ تا ۱۴ آذر ۱۴۰۵ از تصاویر جدید در [outputs/plan-1405-09-08-to-14.json](../outputs/plan-1405-09-08-to-14.json) و [outputs/shift-opening-plan-1405-09-08-to-14.xlsx](../outputs/shift-opening-plan-1405-09-08-to-14.xlsx) ذخیره شده است. در این بازه FC صبح ۸۸، FC شب ۸۲، دیسپچ مهرآباد صبح و شب ۲۳، دیسپچ زرند صبح و شب ۳۴، HUB صبح ۹ و AS صبح ۴ نفر است.

این مقادیر از تصاویر پلن ثبت شده‌اند. اگر تصویر پلن عوض شد، همین بخش باید به‌روزرسانی شود.

## روش خواندن پنل

1. تب Chrome لاگین را از CDP روی پورت 55946 پیدا کن.
2. برای هر تاریخ و هر وظیفه، درخواست `/admin/shifts` را با `date_from`، `date_to`، `task_id` و `status=` بفرست.
3. همهٔ صفحه‌های pagination را بخوان. پاسخ صفحهٔ اول به‌تنهایی کافی نیست.
4. از `props.shifts.data` رکوردهای زیر را نگه دار
   - `id`
   - `task_name`
   - `title`
   - `start_date` و `end_date`
   - `total_capacity`
   - `booked_count`
   - `is_active`
   - `canceled_at`
5. قبل از جمع، رکوردها را با `id` یکتا کن.
6. وضعیت را از `is_active` بخوان. به رنگ یا متن cache شدهٔ صفحه تکیه نکن.
7. برای محدودیت `429` بین درخواست‌ها حداقل ۱ تا ۲ ثانیه فاصله بگذار و retry با فاصلهٔ بیشتر انجام بده.

## دسته‌بندی لوکیشن و نوبت

- اگر عنوان شامل «زرند» باشد، لوکیشن زرند است. در غیر این صورت دیسپچ مهرآباد است.
- ساعت شروع ۰۷:۰۰ نوبت صبح و ساعت شروع ۱۹:۰۰ نوبت شب است.
- HUB با ساعت ۰۸:۰۰ تا ۲۰:۰۰ جدا نگه داشته می‌شود.
- RTS در تصاویر پلن جدول جداگانه ندارد و نباید در مقایسهٔ Plan وارد شود مگر اینکه پلن آن تأمین شود.

## گروه‌های کاربری

- FC
  - `FCHighPerformer`
  - `FCLowPerformer`
  - `FCNewJoiner`
  - `NewJoiner`
- Dispatch
  - `DispatchHighPerformer`
  - `DispatchLowPerformer`
  - `DispatchNewJoiner`
  - `NewJoiner`
- گروه `محمدحسین` فقط وقتی اضافه شود که کاربر صریحاً درخواست کند.
- عنوان‌های H، L و N به‌تنهایی نام گروه قطعی نیستند. برای نام دقیق گروه، صفحهٔ جزئیات همان شیفت و `user_groups` را بخوان.

## فعال‌سازی و غیرفعال‌سازی

- endpoint فعال‌سازی یا غیرفعال‌سازی `POST /admin/shifts/{id}/toggle-active` است.
- قبل از تغییر، جزئیات شیفت را با شناسه بخوان.
- بعد از تغییر، همان endpoint جزئیات را دوباره بخوان و `is_active` را کنترل کن.
- رزرو، ظرفیت و `canceled_at` نباید در عملیات toggle تغییر کنند.
- تغییر وضعیت با تغییر ظرفیت فرق دارد.
- شیفت غیرفعال می‌تواند ظرفیت خالی داشته باشد، اما در Available فعال وارد نمی‌شود.
- رکورد موجود حتی اگر غیرفعال باشد، برای importer تکراری محسوب می‌شود. قبل از ساخت فایل جدید، ترکیب وظیفه، عنوان و زمان شروع را در پنل بررسی کن.

## ساخت فایل ورود

- فایل پایهٔ اصلی `C:\ShiftiNo\shifts-template (3).xlsx` است.
- ستون‌ها
  - وظیفه
  - عنوان
  - جنسیت
  - تاریخ و زمان شروع
  - تاریخ و زمان پایان
  - مکان
  - آدرس مکان
  - ظرفیت کل
  - قیمت پایه
  - مبلغ پیش‌پرداخت
  - توضیحات
  - گروه‌های کاربری
- پیش‌پرداخت این پروژه ۵۰٬۰۰۰ تومان است.
- قیمت پایهٔ صبح ۱٬۳۶۸٬۰۰۰ تومان و شب ۱٬۶۴۱٬۶۰۰ تومان است.
- شیفت شب باید تاریخ پایان روز بعد داشته باشد.
- در صورت duplicate، ردیف موجود را دوباره وارد نکن. وضعیت همان رکورد را بررسی یا همان رکورد را ویرایش کن.
- برای Excel فارسی، از XLSX واقعی یا TSV با UTF-16 استفاده کن. CSV UTF-8 ممکن است در Excel به `????` تبدیل شود.

## اسکریپت تکرارشونده

اسکریپت اصلی در [tools/refresh_shift_report.py](../tools/refresh_shift_report.py) قرار دارد.

```powershell
python C:\ShiftiNo\tools\refresh_shift_report.py
```

خروجی‌ها

- `C:\ShiftiNo\outputs\latest-shift-report.md`
- `C:\ShiftiNo\outputs\latest-shift-report.json`

برای خواندن هر بازه و ساخت مستقیم اکسل از اسکریپت قابل‌استفادهٔ مجدد زیر استفاده کن

[tools/crawl_shiftino.py](../tools/crawl_shiftino.py)

```powershell
python C:\ShiftiNo\tools\crawl_shiftino.py `
  --date-from 1405/09/01 `
  --date-to 1405/09/07 `
  --output C:\ShiftiNo\outputs\shiftino-dashboard-1405-09-01-to-07.xlsx
```

تاریخ میلادی با قالب `2026-11-22` هم پذیرفته می‌شود. این دستور همهٔ صفحه‌های pagination را برای هر تاریخ و هر وظیفه می‌خواند و در اکسل داشبورد می‌سازد. در داشبورد، سلول‌های تاریخ شروع و پایان قابل ویرایش هستند و کارت‌های جمع کل با تغییر آن‌ها محاسبه می‌شوند.

- `Dashboard` برای ورودی تاریخ، کارت‌های جمع کل، گزارش جزئیات و نمودار
- `Panel Raw` برای تمام رکوردهای خام پنل با لینک مستقیم هر شیفت
- `Plan vs Actual` برای رزرو، ظرفیت باز فعال و تحقق
- `Shift Links` برای لینک‌های قابل کلیک تمام شیفت‌ها

همین دستور یک پنل HTML با همان داده‌ها هم می‌سازد. فایل HTML کنار فایل اکسل و با همان نام تولید می‌شود.

برای ساخت و به‌روزرسانی دیکشنری اعضای گروه‌های فعال، از این دستور استفاده کن

```powershell
python C:\ShiftiNo\tools\crawl_active_user_group_members.py
```

این دستور اعضای گروه‌های فعال را با نام، موبایل، کد پرسنلی، جنسیت و نام گروه ذخیره می‌کند. خروجی JSON دیکشنری و فایل Excel سه شیتی تولید می‌شود.

اگر خروجی سادهٔ قبلی لازم بود، گزینهٔ `--plain-report` را اضافه کن.

برای بازه‌ای که پلن آن با الگوی پیش‌فرض فرق دارد، فایل JSON پلن بده. قالب هر ردیف این است

```json
[
  {"date":"2026-11-22","department":"FC","location":"Mehrabad","shift":"AM","plan":88}
]
```

```powershell
python C:\ShiftiNo\tools\crawl_shiftino.py `
  --date-from 2026-11-22 `
  --date-to 2026-11-28 `
  --plan-file C:\ShiftiNo\plans.json
```

پلن پیش‌فرض فعلی برای هفتهٔ ۱ تا ۷ آذر ۱۴۰۵ در کد ثبت شده است. برای بازه‌های دیگر، `--plan-file` استفاده کن تا درصد تحقق از پلن واقعی همان بازه محاسبه شود.

## کنترل نهایی

قبل از گزارش نهایی این موارد را کنترل کن

- تعداد رکوردها و شناسه‌های یکتا
- همهٔ صفحه‌های pagination
- Actual از فعال و غیرفعال
- Available فقط از فعال
- ظرفیت و رزرو هر رکورد
- `booked_count <= total_capacity`
- وضعیت `is_active` در صفحهٔ جزئیات
- نبود `canceled_at` برای شیفت‌های فعال
- تطبیق Plan با تصویر مربوط به همان روز
- نبود duplicate در فایل ورود
- مبلغ پیش‌پرداخت ۵۰٬۰۰۰ تومان

## فایل‌های مهم

- `C:\ShiftiNo\shifts-template (3).xlsx`
- `C:\ShiftiNo\tools\refresh_shift_report.py`
- `C:\ShiftiNo\shift-action-plan-1405-09-02.md`
- `C:\ShiftiNo\outputs\live-panel-rows-final2.json`

## نکتهٔ ادامهٔ کار

آخرین گزارش‌های عددی snapshot هستند. برای گزارش جدید، پنل را دوباره بخوان و فایل‌های snapshot قبلی را به‌عنوان وضعیت زنده استفاده نکن.

## ????? ???? ???????

??? ?? ????? ????? ???? ????????? ???? ?????.

- **???? ??? ???? ?? ???? ????????** ???? ????? `booked_count` ???? ???????? ???? ????????? ????? ? ????? ?? ???? ???? ???? ?? ???????.
- **????? ??? ???? ?? ???? ????????** ???? ????? ????? ???? ???? ?????????? ?? ???????? ???? ???? ????????? ????? ? ????. ???? ?? ???? ????? ????? ???? ???? ????? ??? ?? `total_capacity - booked_count`. ???? ??????? ?? ??? ???? ???? ???????.
- **Plan ???? ?? ???? ????????** ?????? ??? ?? ????? ???? ?? ????? ????? ????? ??????. ??? ????? ?? ??? ??? ??? ??????? ? ???? ?? ????? ????????? ???? ????? ??? ???.

?? ????????? ???? ???? ?? ??? ????? ??? ?? `???? ??? / Plan`. ??????? ????? ??? ?? Plan ??????? ????? ??????.


## Official metric definitions

These definitions are the source of truth for future reports.

- **Reserved for a department shift** is the sum of `booked_count` for every shift with the same department, date, location, and time window, whether the shift is active or inactive.
- **Open capacity for a department shift** is the sum of remaining bookable seats in active shifts with the same department, date, location, and time window. For each active shift, remaining bookable seats equal `total_capacity - booked_count`. Inactive shifts are excluded.
- **Plan for a department shift** is the target value supplied by the user for each time range. It must come from user-provided plan data and must not be inferred from the panel.

Fulfillment against plan is `Reserved / Plan`. Open capacity is reported separately.

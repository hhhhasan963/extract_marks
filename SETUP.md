# التشغيل المجاني: Render (مراقبة) + GitHub Actions (استخراج)

قناة ← listener/watch.py على Render ← GitHub Actions (cloud/run.py) ← التقرير على تلغرامك

تحتاج اللابتوب مرة واحدة للإعداد. لا تشغّل bot.py.

## 1) مفاتيح تلغرام
1. افتح https://my.telegram.org ثم API development tools، وأنشئ تطبيقاً. احفظ api_id و api_hash.
2. تأكد أن حسابك مشترك في قنوات الكليات.
3. على اللابتوب، داخل مجلد المشروع:
   ```
   pip install telethon
   python cloud/make_session.py
   ```
4. شغّل الأمر الأخير **مرتين**: المفتاح الأول لـ GitHub والثاني لـ Render. انسخ أيضاً معرّفات القنوات (تبدأ بـ -100).
5. اكتب سطر القنوات بهذا الشكل (الكلية: adab أو elec أو civil):
   ```
   -1001111111111:adab,-1002222222222:elec,-1003333333333:civil
   ```

المفتاح يمنح دخولاً كاملاً لحسابك. لا تضعه في أي ملف داخل المشروع.

## 2) الإشعارات (مستحسن)
بدونها تصل النتائج إلى "الرسائل المحفوظة" دون إشعار.
1. من @BotFather خذ توكن البوت، ثم افتح البوت واضغط Start.
2. من @userinfobot خذ رقم حسابك (CHAT_ID).

## 3) المستودع على GitHub
1. أنشئ مستودعاً **Private** فارغاً.
2. داخل مجلد المشروع:
   ```
   git init -b main
   git add .
   git status            # تأكد أن .env و data/ غير موجودين في القائمة
   git commit -m first
   git remote add origin https://github.com/USER/REPO.git
   git push -u origin main
   ```
3. من Settings ← Secrets and variables ← Actions ← New repository secret، أضف:

   | الاسم | القيمة |
   |---|---|
   | API_ID | من الخطوة 1 |
   | API_HASH | من الخطوة 1 |
   | TG_SESSION | المفتاح **الأول** |
   | CHANNELS | سطر القنوات |
   | BOT_TOKEN | اختياري |
   | CHAT_ID | اختياري |

### اختياري: نقل قاعدة بياناتك الحالية (قبل أول تشغيل)
أغلق التطبيق المحلي، ثم من مجلد المشروع:
```
mkdir ../seed
cp data/marks.db data/unverified.db ../seed/
cd ../seed
git init -b data
git add -f *.db
git commit -m seed
git push https://github.com/USER/REPO.git data
```

## 4) أول تجربة
1. تبويب Actions ← extract-marks ← Run workflow، واترك backfill = 0. هذا يسجّل آخر رسالة في كل قناة دون معالجة القديم.
2. شغّله مرة ثانية مع backfill = 5. يعالج ملفات آخر 5 رسائل من كل قناة، ويجب أن يصلك التقرير.
3. قارن النتائج بنتائج تطبيقك المحلي لنفس الملفات.

## 5) توكن GitHub للمستمع
Settings (حسابك) ← Developer settings ← Fine-grained tokens ← Generate:
- Repository access: هذا المستودع فقط.
- Permissions: Actions = Read and write.
- سجّل تاريخ انتهائه لتجدده قبل أن ينتهي.

## 6) Render
1. أنشئ حساباً على render.com واربطه بـ GitHub.
2. New ← Web Service ← اختر المستودع.
3. الإعدادات:
   - Root Directory: `listener`
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `python watch.py`
   - Instance Type: Free
   - Auto-Deploy: Off
4. Environment Variables:

   | الاسم | القيمة |
   |---|---|
   | API_ID / API_HASH | نفسها |
   | TG_SESSION | المفتاح **الثاني** |
   | CHANNELS | نفس السطر |
   | REPO | USER/REPO |
   | GH_TOKEN | من الخطوة 5 |
   | PYTHON_VERSION | 3.12.8 |
   | STATUS_KEY | كلمة سر طويلة من اختيارك (لصفحة الحالة) |

5. في السجل يجب أن ترى `triggered GitHub` و`listening to 3 channels`.

## 7) منع النوم
على cron-job.org أنشئ مهمة تزور رابط خدمتك (https://xxx.onrender.com/) كل 10 دقائق.

### صفحة الحالة
افتح `https://xxx.onrender.com/status?key=STATUS_KEY` واحفظها في المتصفح. تتحدث كل دقيقة.
لا تضع هذا الرابط في cron-job.org، ابقِ الزيارة على `/`.

## 8) اختبار كامل
أنشئ قناة خاصة للتجربة، وأضف `معرّفها:elec` إلى CHANNELS في GitHub و Render. شغّل الـworkflow مرة يدوياً، ثم انشر ملف كهرباء في القناة. بعد نجاح التجربة احذف القناة من السطرين.

## عند المشاكل
| المشكلة | الحل |
|---|---|
| AuthKeyDuplicated أو Unauthorized | أنشئ مفتاحاً جديداً للمكان الذي ظهر فيه الخطأ |
| trigger failed 401 أو 403 | التوكن منتهٍ أو صلاحيته ناقصة |
| فشل التشغيل في GitHub | لا يضيع شيء: لا تُحفظ البيانات إلا بعد النجاح، ويُعاد في المرة التالية |
| ملف وصل بنتيجة خاطئة أو فشل | أصلح القارئ وادفع التعديل، احذف الملف من القاعدة إن كان قد حُفظ، ثم شغّل مع backfill |

## حدود معروفة
- إذا **عدّلت** الكلية رسالة قديمة واستبدلت الملف، فلن يُلتقط. شغّل مع backfill يغطي تلك الرسالة.
- ملفات zip و rar والصور المرسلة كملف تصلك كتنبيه فقط. الصور العادية تُتجاهل دون تنبيه.
- الملف الذي تفشل قراءته لا يُعاد تلقائياً.
- جدولة GitHub الاحتياطية قد تتأخر.

## البيانات
- محفوظة في فرع `data` داخل المستودع (نسخة أخيرة فقط).
- تصلك نسخة `databases.zip` مع كل دفعة. فكّها داخل `data/` لتتصفحها بالتطبيق المحلي.
- التعديلات على نسختك المحلية لا تعود إلى السحابة تلقائياً.

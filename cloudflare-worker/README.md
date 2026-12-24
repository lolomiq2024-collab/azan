# Azan HTTP + Cloudflare Browser Run Extractor

مستخرج يبدأ بطلبات HTTP السريعة، ثم يستخدم متصفحاً سحابياً اختيارياً لتنفيذ JavaScript عند الحاجة. يتطلب تفعيل Cloudflare Browser Run وربط `BROWSER` في إعدادات Wrangler.

## لماذا لا يوجد أي تعارض مع GitHub Actions؟

| الطبقة | الدور | أين تكتب؟ | متى تعمل؟ |
|---|---|---|---|
| **1. GitHub Actions (`tools/batch_extract.py` + `tools/http_extractor.py`)** | تجهيز روابط البلاطات مسبقاً بسرعة HTTP فقط (مع Chromium احتياطي عند الحاجة) | `channels/links/*.json` و`links.json` و`links_fast.json` على `final` | مجدولاً في الخلفية |
| **2. Cloudflare Worker** | HTTP أولاً، ثم Browser Run للصفحات التي تحتاج JavaScript | لا يكتب في GitHub | عند طلب التطبيق |
| **3. مستخرج التطبيق الداخلي (`LinkExtractor`)** | شبكة أمان أخيرة داخل WebView | محلياً داخل الجهاز | فقط إذا فشل الكاش والـ Worker |

---

## النشر على Cloudflare Workers (مجاني بلا بطاقة)

### الطريقة الأسهل (من المتصفح):
1. ادخل إلى لوحة **Cloudflare** → **Workers & Pages** → **Create** → **Create Worker**.
2. اختر اسماً مثل `azan-http-extractor` واضغط **Deploy**.
3. اضغط **Edit code**، والصق محتوى الملف [`worker.js`](worker.js) كاملاً بدلاً من الكود الافتراضي، ثم اضغط **Deploy**.

### أو عبر Wrangler CLI:
```bash
cd cloudflare-worker
npx wrangler login
npx wrangler deploy
```

### (اختياري) حماية العامل برمز سري:
```bash
npx wrangler secret put WORKER_TOKEN
```
عند تفعيل `WORKER_TOKEN`، مرّر الرمز عبر الهيدر `Authorization: Bearer <token>` أو عبر `?token=<token>`.

---


## متصفح JavaScript السحابي (اختياري)

- يعتمد العامل على Cloudflare Browser Run عبر binding باسم `BROWSER` ونسخة `@cloudflare/puppeteer`.
- طلبات HTTP الحالية تبقى المسار الأول؛ لا يُفتح المتصفح إلا إذا لم يُعثر على بث.
- لا يحتاج تطبيق Android إلى WebView أو أي تعديل لهذا المسار.
- بعد دمج الفرع، يتطلب النشر أن يكون Browser Run متاحاً في حساب Cloudflare وأن يتم نشر العامل عبر Wrangler مع إعداد `cloudflare-worker/wrangler.toml`.
- المتصفح ينفذ JavaScript ويقرأ عناصر الفيديو وموارد الشبكة وإطارات المشغل. لا يحل CAPTCHA ولا يتجاوز سياسات الوصول؛ Cloudflare يوضح أن جلسات Browser Run تُعرّف كحركة آلية، لذلك قد يظل موقع يستخدم حماية آلية يمنع الوصول.
- إذا بقيت الصفحة محجوبة، يعيد العامل تشخيصاً محدوداً يوضح عنوان الصفحة وحالة الاستجابة وسبب الفشل، دون تخزين الكوكيز أو بيانات الجلسة.

## الاستخدام

- **فحص الحالة:**
  ```
  GET https://<your-worker>.workers.dev/health
  ```
- **استخراج رابط مباشر:**
  ```
  GET https://<your-worker>.workers.dev/extract?url=<ENCODED_PAGE_URL>
  ```
- **تجاوز الكاش واستخراج رابط جديد فوراً:**
  ```
  GET https://<your-worker>.workers.dev/extract?refresh=1&url=<ENCODED_PAGE_URL>
  ```

### شكل الاستجابة (متوافق مع التطبيق):
```json
{
  "ok": true,
  "page_url": "https://laroza-tv.bond/video.php?vid=8bbb82190",
  "url": "https://cdn1.okprimeone.site/hls2/.../master.m3u8?...",
  "direct_url": "https://cdn1.okprimeone.site/hls2/.../master.m3u8?...",
  "format": "m3u8",
  "referer": "https://mp5.okhd.site/",
  "expires_at": 1797982852,
  "ttl_seconds": 7200,
  "extractor": "http-worker",
  "cached": false
}
```
> ملاحظة: تذكّر تمرير هيدر `Referer` القادم في الاستجابة عند تشغيل روابط `okprimeone.site` / `artrk.online` / `brqz.online`.

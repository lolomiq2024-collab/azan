# Azan user accounts API

عامل مستقل تمامًا عن عامل استخراج الروابط. يخزن حسابات المستخدمين وكلمات المرور المشتقة وجلسات الدخول وإعدادات المستخدم وسجل المشاهدة في D1.

## نشره
من جذر المستودع:
```bash
npx wrangler@4 d1 migrations apply azan-users --remote --config users-worker/wrangler.toml
npx wrangler@4 deploy --config users-worker/wrangler.toml
```

الـ Worker المتوقع: `https://azan-users-api.salati-little.workers.dev`

## API
- `POST /register` { username, password, email? }
- `POST /login` { username, password }
- `GET /me` Bearer token
- `GET /sync` Bearer token
- `PUT /sync` Bearer token، body { data: { settings, watched } }
- `POST /logout` Bearer token

كلمات المرور لا تُخزن كنص صريح؛ تُشتق باستخدام PBKDF2-SHA-256 مع salt مستقل لكل حساب. الجلسات رموز عشوائية ويُخزن تجزؤها فقط، وتنتهي بعد 30 يومًا. لا تُرسل كلمة المرور إلى التطبيق بعد تسجيل الدخول ولا تُحفظ فيه.

قاعدة D1 المرتبطة بهذا العامل هي `azan-users`، ومعرّفها مضبوط في `wrangler.toml`. عند تحديث هذا المجلد، يطبّق GitHub Actions ترحيلات D1 ثم ينشر عامل الحسابات ويتحقق من `/health`.

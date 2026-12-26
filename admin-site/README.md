# لوحة إدارة محتوى أذان

هذه اللوحة مستقلة في فرع `admin-panel`، وتكتب بيانات المحتوى إلى ملفات JSON الأصلية في فرع `cloudflare-preview` فقط.

## النشر
1. أنشئ مشروع Cloudflare Pages من مستودع `lolomiq2024-collab/azan`.
2. اختر فرع الإنتاج `admin-panel`.
3. عيّن Root directory إلى `admin-site`.
4. اترك Build command فارغاً، واجعل Build output directory هو `public`.
5. في إعدادات Pages > Settings > Variables and Secrets أضف:
   - `ADMIN_PASSWORD`: كلمة مرور قوية وفريدة للوحة.
   - `GITHUB_TOKEN`: رمز GitHub بصلاحية Contents: Read and write لهذا المستودع فقط.
6. أعد النشر بعد إضافة الأسرار.

## ما تفعله اللوحة
- تقرأ ملفات القائمة والبيانات والأقسام من `cloudflare-preview`.
- تضيف الأفلام إلى `extract_list.json` و`vod_meta.json` و`vod_sections.json`.
- تضيف المسلسلات إلى `series_list.json` و`series_meta.json` و`series_sections.json`.
- تتحقق من رقم TMDB المكرر ومن الحقول الأساسية وصيغة الحلقات.
- تنشئ commit واحداً ذرياً لكل إضافة باستخدام Git Data API.
- لا تضع رمز GitHub في المتصفح.

## تنبيه مزامنة الحلقات
تخزن اللوحة اختيار `sync_episodes` داخل سجل المسلسل. يجب أن يقرأ سكربت `scripts/sync_episodes.py` هذا الحقل قبل اعتبار الخيار تحكماً فعلياً في المزامنة المجدولة. لا تنشر إعدادات المزامنة قبل اختبار التعديل المقابل على فرع التطبيق.
